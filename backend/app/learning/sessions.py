"""练习组的创建、位置、恢复与题面。始终使用发题时的快照生成反馈。"""

from random import shuffle

from sqlalchemy import select
from sqlalchemy.orm import Session, contains_eager

from app.common import ApiError, normalize, now
from app.models import User, Word, WordProgress

from .algorithm import question_masks, spelling_diff
from .models import Attempt, PlanItem, PracticeItem, PracticeSession
from .plans import claim_slot, daily_plan, library, unfinished
from .requests import Start
from .statistics import session_summary


def get_session(
    db: Session, user_id: int, session_id: int, revision: int | None = None
) -> PracticeSession:
    practice = db.scalar(
        select(PracticeSession)
        .where(PracticeSession.user_id == user_id, PracticeSession.id == session_id)
        .with_for_update()
    )
    if not practice:
        raise ApiError(404, "NOT_FOUND", "未找到这次练习。")
    if revision is not None and revision != practice.revision:
        raise ApiError(
            409,
            "VERSION_CONFLICT",
            "练习进度已更新，请刷新。",
            {"current_version": practice.revision},
        )
    return practice


def group_items(db: Session, practice: PracticeSession) -> list[PracticeItem]:
    return list(
        db.scalars(
            select(PracticeItem)
            .where(
                PracticeItem.user_id == practice.user_id,
                PracticeItem.session_id == practice.id,
                PracticeItem.group_no == practice.group_no,
                PracticeItem.state != "void",
            )
            .order_by(PracticeItem.id)
            .with_for_update()
        )
    )


def check_current(practice: PracticeSession, item_id: int, *phases: str) -> None:
    if (
        practice.state != "active"
        or practice.phase not in phases
        or practice.cursor_item_id != item_id
    ):
        raise ApiError(409, "ITEM_STALE", "练习位置已变，请刷新当前练习。")


def current_word(db: Session, item: PracticeItem) -> Word:
    word = db.scalar(
        select(Word)
        .join(Word.progress)
        .options(contains_eager(Word.progress))
        .where(
            Word.user_id == item.user_id,
            Word.id == item.word_id,
            Word.deleted_at.is_(None),
            Word.version == item.word_version,
            WordProgress.epoch == item.epoch,
        )
        .with_for_update()
    )
    if not word or not word.senses:
        raise ApiError(409, "ITEM_STALE", "词条已更改，请刷新练习。")
    return word


def _free_group(db: Session, user: User, body: Start | PracticeSession):
    words = [w for w in library(db, user.id) if w.senses]
    masks = question_masks(words) if body.mode != "study" else {}
    by_id = {
        w.id: w
        for w in words
        if (body.mode == "study" or masks[w.id])
        and (body.mode != "mistakes" or w.progress.is_mistake)
    }
    if isinstance(body, PracticeSession):
        selected = [i for i in body.settings["remaining"] if i in by_id]
    else:
        if body.from_session_id:
            prior = get_session(db, user.id, body.from_session_id)
            weak = session_summary(db, prior)["weak_word_ids"]
            selected = [int(i) for i in weak if int(i) in by_id]
        elif body.word_ids is not None:
            selected = [i for i in dict.fromkeys(body.word_ids) if i in by_id]
        else:
            selected = list(by_id)
            shuffle(selected)
        if body.count:
            selected = selected[: body.count]
    size = user.preferences.group_size
    return [by_id[i] for i in selected[:size]], masks, selected[size:]


def start_group(db: Session, user: User, body: Start | PracticeSession) -> PracticeSession:
    active = unfinished(db, user.id)
    if active:
        raise ApiError(
            409, "SESSION_ACTIVE", "已有未结束的练习。", {"active_session_id": str(active.id)}
        )

    prefs = user.preferences
    plan = None
    remaining = []
    if body.mode == "plan":
        plan = daily_plan(db, user)
        kind = plan.next_kind(body.scope)
        words = plan.queues[kind][: prefs.group_size] if kind else []
        masks = plan.masks
    else:
        kind = "free"
        words, masks, remaining = _free_group(db, user, body)
    if not words:
        raise ApiError(409, "NO_ELIGIBLE_WORDS", "没有可练习的词条，请检查所选范围和释义。")

    if isinstance(body, Start):
        practice = PracticeSession(
            user_id=user.id, mode=body.mode, scope=body.scope, started_at=now()
        )
        db.add(practice)
    else:
        practice = body
        practice.group_no += 1
        practice.revision += 1
    practice.kind = "review" if kind == "overflow" else kind
    practice.state = "active"
    practice.phase = "study" if body.mode == "study" or kind == "new" else "question"
    practice.settings = {
        "group_size": prefs.group_size,
        "reinforce": prefs.reinforce,
        "show_note": prefs.show_note,
        "show_example": prefs.show_example,
        "remaining": remaining,
    }
    practice.finished_at = None
    slots = {w.id: claim_slot(db, plan, w, kind, n) for n, w in enumerate(words, 1)} if plan else {}
    db.flush()

    order = list(range(1, len(words) + 1))
    shuffle(order)
    items = []
    for rank, word in enumerate(words, 1):
        target = {
            k: getattr(word, k)
            for k in ("spelling", "ipa", "senses", "note", "example_en", "example_zh")
        }
        item = PracticeItem(
            user_id=user.id,
            session_id=practice.id,
            word_id=word.id,
            word_version=word.version,
            plan_item_id=slots[word.id].id if plan else None,
            epoch=word.progress.epoch,
            group_no=practice.group_no,
            position=order[rank - 1],
            source="plan" if plan else "free",
            snapshot={
                "target": target,
                "mask": masks.get(word.id),
                "is_new": word.progress.first_seen_at is None,
                "study_position": rank,
            },
        )
        items.append(item)
        db.add(item)
    db.flush()
    if practice.phase == "study":
        practice.cursor_item_id = items[0].id
        items[0].state = "shown"
    else:
        next_question(db, practice, items)
    return practice


def finish(db: Session, practice: PracticeSession, ended: bool = False) -> None:
    practice.state = "ended" if ended else "completed"
    practice.phase = "summary"
    practice.cursor_item_id = None
    practice.finished_at = now()
    for item in group_items(db, practice):
        if item.state != "answered" and item.plan_item_id:
            slot = db.get(PlanItem, item.plan_item_id)
            if slot.state == "active":
                slot.state = "queued"


def next_question(db: Session, practice: PracticeSession, items: list[PracticeItem]) -> None:
    """原题按乱序名次，强化题按已间隔题数到点插入，尾部按出错顺序轮转。"""
    submitted = sum(i.state == "answered" for i in items)
    remaining = [i for i in items if i.state in ("queued", "shown")]
    if not remaining:
        finish(db, practice)
        return
    repeats = [i for i in remaining if i.round_no]
    primaries = [i for i in remaining if not i.round_no]
    ready = [i for i in repeats if i.position <= submitted]
    if ready:
        item = min(ready, key=lambda i: i.id)
    elif primaries:
        item = min(primaries, key=lambda i: i.position)
    else:
        item = min(repeats, key=lambda i: i.id)
    practice.cursor_item_id = item.id
    practice.phase = "question"
    item.state = "shown"


def refresh_items(
    db: Session, practice: PracticeSession, items: list[PracticeItem]
) -> list[PracticeItem]:
    """已提交题保留原反馈，未提交的旧版题作废，用户重新开组可选取最新版。"""
    if practice.phase == "summary":
        return items
    versions = {
        wid: (version, epoch)
        for wid, version, epoch in db.execute(
            select(Word.id, Word.version, WordProgress.epoch)
            .join(Word.progress)
            .where(
                Word.user_id == practice.user_id,
                Word.id.in_([i.word_id for i in items]),
                Word.deleted_at.is_(None),
            )
        )
    }
    valid = []
    for item in items:
        if item.state == "answered" or versions.get(item.word_id) == (
            item.word_version,
            item.epoch,
        ):
            valid.append(item)
        else:
            item.state = "void"
            if item.plan_item_id:
                slot = db.get(PlanItem, item.plan_item_id)
                if slot.state == "active":
                    slot.state = "void"
    if len(valid) != len(items) and not any(i.id == practice.cursor_item_id for i in valid):
        if practice.phase == "study" and valid:
            practice.cursor_item_id = next((i.id for i in valid if not i.viewed_at), valid[-1].id)
        else:
            next_question(db, practice, valid)
    return valid


def hint_position(item: PracticeItem) -> int | None:
    spelling = normalize(item.snapshot["target"]["spelling"])
    return next((i for i, c in enumerate(spelling) if c.isalpha()), None)


def question(item: PracticeItem) -> dict:
    target = item.snapshot["target"]
    mask = list(item.snapshot["mask"])
    pos = hint_position(item)
    available = pos is not None and mask[pos] == "_" and not item.hint_at
    letter = None
    if item.hint_at:
        letter = normalize(target["spelling"])[pos]
        mask[pos] = letter
    return {
        "item_id": str(item.id),
        "round_no": item.round_no,
        "senses": target["senses"],
        "letter_count": sum(c.isalnum() for c in target["spelling"]),
        "mask": "".join(mask),
        "hint_used": bool(item.hint_at),
        "hint_available": available,
        "letter": letter,
    }


def feedback(db: Session, item: PracticeItem) -> dict:
    attempt = db.scalar(
        select(Attempt).where(Attempt.user_id == item.user_id, Attempt.item_id == item.id)
    )
    target = item.snapshot["target"]
    diff = (
        spelling_diff(normalize(target["spelling"]), normalize(attempt.answer))
        if attempt.result == "wrong"
        else []
    )
    return {
        "attempt_id": str(attempt.id),
        "item_id": str(item.id),
        "word_id": str(item.word_id),
        "round_no": attempt.round_no,
        "result": attempt.result,
        "answer": attempt.answer,
        "used_hint": attempt.used_hint,
        "target": target,
        "diff": diff,
        "schedule": {
            "adjusted": attempt.adjusted,
            "level_before": attempt.before_state["level"],
            "level_after": attempt.after_state["level"],
            "due_on": attempt.after_state["due_on"],
        },
        "reinforcement_queued": item.snapshot.get("reinforcement_queued", False),
        "is_mistake": attempt.after_state["is_mistake"],
    }


def render(db: Session, user: User, practice: PracticeSession, *, restoring: bool = False) -> dict:
    db.flush()
    saved = group_items(db, practice)
    items = refresh_items(db, practice, saved)
    # 浏览事件与作答在客户端按版本逐个排队，一次写请求只能推进一次版本。
    if restoring and len(items) != len(saved):
        practice.revision += 1
    current = next((i for i in items if i.id == practice.cursor_item_id), None)
    result = {
        "id": str(practice.id),
        "revision": practice.revision,
        "mode": practice.mode,
        "scope": practice.scope,
        "kind": practice.kind,
        "phase": practice.phase,
        "state": practice.state,
        "group_no": practice.group_no,
        "cursor_item_id": str(current.id) if current else None,
        "primary_done": sum(i.state == "answered" and not i.round_no for i in items),
        "primary_total": sum(i.round_no == 0 for i in items),
        "has_next_group": False,
        "show_note": practice.settings["show_note"],
        "show_example": practice.settings["show_example"],
    }
    if practice.phase == "study":
        result["cards"] = [
            {
                **i.snapshot["target"],
                "item_id": str(i.id),
                "word_id": str(i.word_id),
                "viewed": bool(i.viewed_at),
                "is_new": i.snapshot["is_new"],
            }
            for i in items
        ]
    elif practice.phase == "question":
        result["question"] = question(current)
    elif practice.phase == "feedback":
        result["feedback"] = feedback(db, current)
    else:
        db.flush()
        result["summary"] = session_summary(db, practice)
        if practice.state == "completed":
            result["has_next_group"] = (
                bool(daily_plan(db, user).next_kind(practice.scope))
                if practice.mode == "plan"
                else bool(practice.settings["remaining"])
            )
    return result
