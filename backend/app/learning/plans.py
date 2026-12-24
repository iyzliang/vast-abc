"""每日名额按完成日入账，分组顺序与计划首考分开保存。"""

from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from random import shuffle

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.common import today
from app.models import User, Word

from .algorithm import FAILURES, question_masks
from .models import Attempt, PlanItem, PracticeItem, PracticeSession


def unfinished(db: Session, user_id: int) -> PracticeSession | None:
    return db.scalar(
        select(PracticeSession).where(
            PracticeSession.user_id == user_id, PracticeSession.state.in_(("active", "paused"))
        )
    )


def library(db: Session, user_id: int) -> list[Word]:
    return list(
        db.scalars(
            select(Word)
            .options(joinedload(Word.progress))
            .where(Word.user_id == user_id, Word.deleted_at.is_(None))
            .order_by(Word.created_at, Word.id)
        )
    )


@dataclass
class DailyPlan:
    queues: dict[str, list[Word]]
    slots: dict[int, PlanItem]
    masks: dict[int, str | None]
    status: dict

    def next_kind(self, scope: str) -> str | None:
        if scope == "review":
            return next((k for k in ("review", "overflow") if self.queues[k]), None)
        kinds = ("new",) if scope == "new" else ("review", "pending", "new")
        return next((k for k in kinds if self.queues[k]), None)


def _candidate_kind(word: Word, day: date) -> str | None:
    progress = word.progress
    if not progress.first_seen_at:
        return "new"
    if not progress.first_answered_at:
        return "pending"
    if progress.due_on <= day:
        return "review"
    return None


def daily_plan(db: Session, user: User) -> DailyPlan:
    # 请求中间件已对计划和练习的读写统一加用户锁，防止并发首次打开重复分配名额。
    day = today()
    prefs = user.preferences
    active = unfinished(db, user.id)
    words = library(db, user.id)
    eligible = [word for word in words if word.senses]
    masks = question_masks(eligible)
    slots = {
        slot.word_id: slot
        for slot in db.scalars(
            select(PlanItem).where(PlanItem.user_id == user.id, PlanItem.plan_on == day)
        )
    }
    done = Counter(s.kind for s in slots.values() if s.state == "done" and not s.is_extra)
    queues = {"review": [], "pending": [], "new": []}
    deferred = []
    for word in eligible:
        kind = _candidate_kind(word, day)
        if not kind:
            continue
        slot = slots.get(word.id)
        # 当天重置不抹去已经完成的名额。已学新词可在退出后再次进入待首考。
        if (
            slot
            and slot.state == "done"
            and (slot.epoch != word.progress.epoch or kind != "pending")
        ):
            continue
        if not masks[word.id]:
            deferred.append(str(word.id))
            if not slot:
                slot = slots[word.id] = PlanItem(
                    user_id=user.id,
                    plan_on=day,
                    word_id=word.id,
                    epoch=word.progress.epoch,
                    kind=kind,
                    rank=0,
                    state="void",
                )
                db.add(slot)
            slot.deferred_version = word.version
            continue
        queues[kind].append(word)

    failures = {
        (word_id, epoch): n
        for word_id, epoch, n in db.execute(
            select(Attempt.word_id, Attempt.epoch, func.count())
            .where(
                Attempt.user_id == user.id,
                Attempt.business_on >= day - timedelta(days=29),
                Attempt.round_no == 0,
                Attempt.result.in_(FAILURES),
            )
            .group_by(Attempt.word_id, Attempt.epoch)
        )
    }
    queues["review"].sort(
        key=lambda w: (
            not w.progress.is_mistake,
            w.progress.due_on,
            -failures.get((w.id, w.progress.epoch), 0),
            w.progress.level,
            w.id,
        )
    )
    queues["pending"].sort(key=lambda w: (w.progress.first_seen_at, w.id))
    if prefs.new_order == "newest":
        queues["new"].reverse()
    elif prefs.new_order == "random":
        # 保留未完成随机顺序，仅打乱新加入的候选，排序稳定性使洗牌结果得以保留。
        shuffle(queues["new"])
        queues["new"].sort(
            key=lambda w: (
                slots[w.id].rank
                if w.id in slots
                and slots[w.id].new_order == "random"
                and slots[w.id].state in ("queued", "active")
                else float("inf")
            )
        )

    count = (
        len(queues["review"])
        if prefs.review_limit is None
        else max(0, prefs.review_limit - done["review"])
    )
    queues["overflow"] = queues["review"][count:]
    queues["review"] = queues["review"][:count]
    queues["new"] = queues["new"][: max(0, prefs.daily_new - done["new"])]

    selected = set()
    for kind in ("review", "pending", "new"):
        for rank, word in enumerate(queues[kind], 1):
            selected.add(word.id)
            slot = slots.get(word.id)
            if slot and slot.state in ("active", "done"):
                continue
            if not slot:
                slot = slots[word.id] = PlanItem(user_id=user.id, plan_on=day, word_id=word.id)
                db.add(slot)
            slot.kind = kind
            slot.state = "queued"
            slot.epoch = word.progress.epoch
            slot.rank = rank
            slot.is_extra = False
            slot.deferred_version = None
            slot.new_order = prefs.new_order if kind == "new" else None
    for slot in slots.values():
        if slot.state == "queued" and slot.word_id not in selected:
            slot.state = "void"
    db.flush()

    plan = DailyPlan(queues, slots, masks, {})
    first = plan.next_kind("all")
    next_kind = "resume" if active else first or ("overflow" if queues["overflow"] else None)
    plan.status = {
        "business_on": day,
        **{
            kind: {"done": done[kind], "target": done[kind] + len(queues[kind])}
            for kind in ("review", "new")
        },
        "pending_count": len(queues["pending"]),
        "overflow_count": len(queues["overflow"]),
        "deferred_word_ids": deferred,
        "active_session_id": str(active.id) if active else None,
        "active_session_mode": active.mode if active else None,
        "next_kind": next_kind,
        "next_count": min(prefs.group_size, len(queues.get(next_kind, []))),
        "completed": not first and (not active or active.mode != "plan"),
        "word_count": len(words),
        "eligible_count": len(eligible),
        "mistake_count": sum(w.progress.is_mistake for w in eligible),
    }
    return plan


def claim_slot(db: Session, plan: DailyPlan, word: Word, kind: str, rank: int) -> PlanItem:
    slot = plan.slots.get(word.id)
    if kind == "overflow":
        if not slot:
            slot = PlanItem(
                user_id=word.user_id, plan_on=plan.status["business_on"], word_id=word.id
            )
            db.add(slot)
        slot.rank = rank
        slot.kind = "review"
        slot.epoch = word.progress.epoch
        slot.is_extra = True
        slot.deferred_version = None
    if slot.state != "done":
        slot.state = "active"
    return slot


def complete_slot(db: Session, item: PracticeItem, day: date, timestamp: datetime) -> None:
    if not item.plan_item_id or item.round_no:
        return
    slot = db.get(PlanItem, item.plan_item_id)
    if slot.state == "done":
        return
    if slot.plan_on != day:
        # 跨日未完成项归入实际发生日，原日保留作废记录。
        old = slot
        old.state = "void"
        slot = db.scalar(
            select(PlanItem).where(
                PlanItem.user_id == item.user_id,
                PlanItem.plan_on == day,
                PlanItem.word_id == item.word_id,
            )
        )
        if not slot:
            slot = PlanItem(
                user_id=item.user_id,
                plan_on=day,
                word_id=item.word_id,
                rank=old.rank,
                kind=old.kind,
                epoch=item.epoch,
            )
            db.add(slot)
            db.flush()
        item.plan_item_id = slot.id
        if slot.state == "done":
            return
        slot.kind = old.kind
        slot.epoch = item.epoch
        slot.is_extra = False
    slot.state = "done"
    slot.done_at = timestamp
