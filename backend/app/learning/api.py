from datetime import timedelta
from random import randint

from fastapi import APIRouter
from sqlalchemy import select

from app.auth import CurrentUser
from app.common import ApiError, normalize, now, today
from app.db import Db

from .algorithm import ALGORITHM_VERSION, FAILURES, progress_snapshot, schedule
from .models import Attempt, PracticeItem, StudyEvent
from .plans import complete_slot, daily_plan
from .requests import Answer, Events, ItemAction, ResourceId, Start, StateChange
from .sessions import (
    check_current,
    current_word,
    finish,
    get_session,
    group_items,
    next_question,
    question,
    render,
    start_group,
)
from .statistics import session_summary

router = APIRouter(tags=["学习与考试"])


@router.get("/plans/today")
def plan_today(user: CurrentUser, db: Db):
    return daily_plan(db, user).status


@router.post("/sessions", status_code=201)
def create(body: Start, user: CurrentUser, db: Db):
    return render(db, user, start_group(db, user, body))


@router.get("/sessions/{session_id}")
def restore(session_id: ResourceId, user: CurrentUser, db: Db):
    return render(db, user, get_session(db, user.id, session_id), restoring=True)


@router.post("/sessions/{session_id}/events")
def events(session_id: ResourceId, body: Events, user: CurrentUser, db: Db):
    practice = get_session(db, user.id, session_id, body.revision)
    if practice.state != "active":
        raise ApiError(409, "ITEM_STALE", "请先恢复练习。")
    items = {i.id: i for i in group_items(db, practice)}
    known = {
        e.event_id: e
        for e in db.scalars(
            select(StudyEvent).where(
                StudyEvent.user_id == user.id,
                StudyEvent.event_id.in_([e.event_id for e in body.events]),
            )
        )
    }
    timestamp, day = now(), today()
    accepted = []
    for event in body.events:
        item = items.get(event.item_id)
        if not item or (event.kind != "active" and practice.phase != "study"):
            raise ApiError(409, "ITEM_STALE", "卡片已失效，请刷新练习。")
        accepted.append(str(event.event_id))
        end = event.ended_at
        # 计时只承认前台传来的活跃片段，连续无交互超过一分钟的部分不累计。
        if event.kind == "active" and end - event.started_at > timedelta(seconds=60):
            end = event.started_at + timedelta(seconds=60)
        previous = known.get(event.event_id)
        if previous:
            if (
                previous.item_id != item.id
                or previous.kind != event.kind
                or previous.started_at != event.started_at
                or previous.ended_at != end
            ):
                raise ApiError(409, "IDEMPOTENCY_CONFLICT", "请勿更改已同步的事件。")
            continue
        first = False
        if event.kind != "active":
            word = current_word(db, item)
            if event.kind == "view":
                first = word.progress.first_seen_at is None
                if first:
                    word.progress.first_seen_at = timestamp
                item.viewed_at = item.viewed_at or timestamp
                practice.cursor_item_id = item.id
                item.state = "shown"
                complete_slot(db, item, day, timestamp)
            elif not item.viewed_at:
                raise ApiError(409, "ITEM_STALE", "请先查看卡片。")
        record = StudyEvent(
            user_id=user.id,
            session_id=practice.id,
            item_id=item.id,
            word_id=item.word_id,
            epoch=item.epoch,
            event_id=event.event_id,
            kind=event.kind,
            business_on=day,
            started_at=event.started_at,
            ended_at=end,
            first_contact=first,
        )
        db.add(record)
        known[event.event_id] = record
    practice.revision += 1
    return {**render(db, user, practice), "accepted_event_ids": accepted}


@router.post("/sessions/{session_id}/hint")
def hint(session_id: ResourceId, body: ItemAction, user: CurrentUser, db: Db):
    practice = get_session(db, user.id, session_id, body.revision)
    check_current(practice, body.item_id, "question")
    item = next(i for i in group_items(db, practice) if i.id == body.item_id)
    current_word(db, item)
    if not item.hint_at and not question(item)["hint_available"]:
        raise ApiError(409, "HINT_UNAVAILABLE", "本题无需首字母提示。")
    item.hint_at = item.hint_at or now()
    practice.revision += 1
    result = render(db, user, practice)
    return {**result, "letter": result["question"]["letter"]}


@router.post("/sessions/{session_id}/answers")
def submit(session_id: ResourceId, body: Answer, user: CurrentUser, db: Db):
    practice = get_session(db, user.id, session_id, body.revision)
    items = group_items(db, practice)
    item = next((i for i in items if i.id == body.item_id), None)
    if item and item.state == "answered":
        raise ApiError(409, "ALREADY_ANSWERED", "该题已经提交，请查看最新进度。")
    check_current(practice, body.item_id, "question")
    progress = current_word(db, item).progress
    timestamp, day = now(), today()
    if body.action == "unknown":
        result = "unknown"
    elif normalize(body.answer) != normalize(item.snapshot["target"]["spelling"]):
        result = "wrong"
    else:
        result = "assisted" if item.hint_at else "correct"

    before = progress_snapshot(progress)
    adjusted = schedule(progress, item.source, item.round_no, result, timestamp, day)
    attempt = Attempt(
        user_id=user.id,
        session_id=practice.id,
        item_id=item.id,
        word_id=item.word_id,
        epoch=item.epoch,
        submitted_at=timestamp,
        business_on=day,
        answer=body.answer,
        result=result,
        used_hint=bool(item.hint_at),
        source=item.source,
        round_no=item.round_no,
        adjusted=adjusted,
        before_state=before,
        after_state=progress_snapshot(progress),
        algorithm_version=ALGORITHM_VERSION,
    )
    db.add(attempt)
    item.state = "answered"
    complete_slot(db, item, day, timestamp)
    if result in FAILURES and practice.settings["reinforce"] and item.round_no < 2:
        db.add(
            PracticeItem(
                user_id=user.id,
                session_id=practice.id,
                word_id=item.word_id,
                epoch=item.epoch,
                word_version=item.word_version,
                group_no=practice.group_no,
                source=item.source,
                round_no=item.round_no + 1,
                snapshot=item.snapshot,
                position=sum(i.state == "answered" for i in items) + randint(3, 5),
            )
        )
        item.snapshot = {**item.snapshot, "reinforcement_queued": True}
    practice.phase = "feedback"
    practice.revision += 1
    response = render(db, user, practice)
    return {**response, **response["feedback"]}


@router.post("/sessions/{session_id}/advance")
def advance(session_id: ResourceId, body: ItemAction, user: CurrentUser, db: Db):
    practice = get_session(db, user.id, session_id, body.revision)
    check_current(practice, body.item_id, "study", "feedback")
    items = group_items(db, practice)
    if practice.phase == "study":
        if any(not i.viewed_at for i in items) or body.item_id != items[-1].id:
            raise ApiError(409, "ITEM_STALE", "请先浏览本组全部卡片。")
        for item in items:
            item.state = "queued"
    if practice.mode == "study":
        finish(db, practice)
    else:
        next_question(db, practice, items)
    practice.revision += 1
    return render(db, user, practice)


@router.post("/sessions/{session_id}/state")
def change_state(session_id: ResourceId, body: StateChange, user: CurrentUser, db: Db):
    practice = get_session(db, user.id, session_id, body.revision)
    if body.action == "next_group" and practice.state == "completed":
        return render(db, user, start_group(db, user, practice))
    if body.action == "pause" and practice.state == "active":
        practice.state = "paused"
    elif body.action == "resume" and practice.state == "paused":
        practice.state = "active"
    elif body.action == "end" and practice.state in ("active", "paused"):
        finish(db, practice, ended=True)
    else:
        raise ApiError(409, "VERSION_CONFLICT", "当前练习状态不支持该操作，请刷新。")
    practice.revision += 1
    return render(db, user, practice)


@router.get("/sessions/{session_id}/summary")
def summary(session_id: ResourceId, user: CurrentUser, db: Db):
    return session_summary(db, get_session(db, user.id, session_id))
