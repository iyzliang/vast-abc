"""统计只读历史事实。当前词库状态单独读取，词条改名或删除不会改写过去。"""

from calendar import monthrange
from collections import Counter, defaultdict
from datetime import date, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Query
from sqlalchemy import and_, func, literal, select, union_all
from sqlalchemy.orm import Session

from app.auth import CurrentUser
from app.common import ApiError, today
from app.db import Db
from app.models import Word, WordProgress

from .algorithm import FAILURES, LEVEL_DELTA
from .models import Attempt, PracticeItem, PracticeSession, StudyEvent
from .plans import library
from .requests import ResourceId

router = APIRouter(tags=["学习统计"])
PageSize = Annotated[int, Query(ge=1, le=100)]
Cursor = Annotated[int, Query(ge=0, le=2**31 - 1)]


def _page(rows: list, cursor: int, limit: int) -> dict:
    return {
        "items": rows[:limit],
        "next_cursor": str(cursor + limit) if len(rows) > limit else None,
    }


def _counts(results: Counter) -> dict:
    n = results.total()
    return {
        **{name: results[name] for name in LEVEL_DELTA},
        "primary_total": n,
        "independent_rate": results["correct"] / n if n else None,
        "assisted_rate": results["assisted"] / n if n else None,
    }


def _durations(db: Session, user_id: int, *criteria) -> dict[date, int]:
    """按起始时间依次合并重叠的前台活动区间，按日累加后取整。"""
    rows = db.execute(
        select(StudyEvent.business_on, StudyEvent.started_at, StudyEvent.ended_at)
        .where(StudyEvent.user_id == user_id, StudyEvent.kind == "active", *criteria)
        .order_by(StudyEvent.business_on, StudyEvent.started_at)
    )
    totals = defaultdict(float)
    covered = {}
    for day, start, end in rows:
        start = max(covered.get(day, start), start)
        if end > start:
            totals[day] += (end - start).total_seconds()
            covered[day] = end
    return {day: int(n) for day, n in totals.items()}


def session_summary(db: Session, practice: PracticeSession) -> dict:
    uid = practice.user_id
    viewed = db.scalar(
        select(func.count(func.distinct(StudyEvent.word_id))).where(
            StudyEvent.session_id == practice.id,
            StudyEvent.user_id == uid,
            StudyEvent.kind == "view",
        )
    )
    primaries = db.execute(
        select(Attempt.word_id, Attempt.result)
        .where(Attempt.user_id == uid, Attempt.session_id == practice.id, Attempt.round_no == 0)
        .order_by(Attempt.id)
    ).all()
    return {
        "session_id": str(practice.id),
        "viewed": viewed,
        **_counts(Counter(result for _, result in primaries)),
        "active_seconds": sum(_durations(db, uid, StudyEvent.session_id == practice.id).values()),
        "weak_word_ids": list(
            dict.fromkeys(str(wid) for wid, result in primaries if result != "correct")
        ),
    }


def _trend(db: Session, user_id: int, days: int) -> list[dict]:
    end = today()
    start = end - timedelta(days=days - 1)
    seconds = _durations(db, user_id, StudyEvent.business_on.between(start, end))
    new = defaultdict(set)
    review = defaultdict(set)
    counts = defaultdict(Counter)
    for day, word_id in db.execute(
        select(StudyEvent.business_on, StudyEvent.word_id).where(
            StudyEvent.user_id == user_id,
            StudyEvent.business_on.between(start, end),
            StudyEvent.first_contact,
        )
    ):
        new[day].add(word_id)

    # PostgreSQL DISTINCT ON 按词、轮次、业务日取最早一条原题。
    first = db.execute(
        select(Attempt.business_on, Attempt.word_id, Attempt.result, Attempt.before_state)
        .where(
            Attempt.user_id == user_id,
            Attempt.business_on.between(start, end),
            Attempt.round_no == 0,
        )
        .distinct(Attempt.business_on, Attempt.word_id, Attempt.epoch)
        .order_by(
            Attempt.business_on, Attempt.word_id, Attempt.epoch, Attempt.submitted_at, Attempt.id
        )
    )
    for day, word_id, result, before in first:
        counts[day][result] += 1
        if before["first_seen_at"] is None:
            new[day].add(word_id)
        if before["first_answered_at"] is not None:
            review[day].add(word_id)

    rows = []
    for i in range(days):
        day = start + timedelta(days=i)
        rows.append(
            {
                "date": day,
                "new": len(new[day]),
                "review": len(review[day] - new[day]),
                **_counts(counts[day]),
                "active_seconds": seconds.get(day, 0),
            }
        )
    return rows


def _studied(db: Session, user_id: int, start: date = date.min, end: date = date.max) -> set[date]:
    views = select(StudyEvent.business_on).where(
        StudyEvent.user_id == user_id,
        StudyEvent.kind == "view",
        StudyEvent.business_on.between(start, end),
    )
    answers = select(Attempt.business_on).where(
        Attempt.user_id == user_id, Attempt.business_on.between(start, end)
    )
    return set(db.scalars(views.union(answers)))


@router.get("/statistics/overview")
def overview(user: CurrentUser, db: Db):
    words = library(db, user.id)
    counts = Counter(w.status for w in words)
    day = _trend(db, user.id, 1)[0]
    studied = _studied(db, user.id)
    cursor = today()
    if cursor not in studied:
        cursor -= timedelta(days=1)
    streak = 0
    while cursor in studied:
        streak += 1
        cursor -= timedelta(days=1)
    return {
        "distribution": {
            k: counts[k] for k in ("incomplete", "unseen", "learned", "learning", "mastered")
        },
        "today_new": day["new"],
        "today_review": day["review"],
        "today_active_seconds": day["active_seconds"],
        "active_seconds": sum(_durations(db, user.id).values()),
        "mistake_count": sum(w.progress.is_mistake for w in words if w.senses),
        "streak_days": streak,
    }


@router.get("/statistics/trend")
def trend(user: CurrentUser, db: Db, days: int = 7):
    if days not in (7, 30):
        raise ApiError(422, "INVALID_INPUT", "请选择近 7 天或 30 天。")
    items = _trend(db, user.id, days)
    totals = Counter({k: sum(row[k] for row in items) for k in LEVEL_DELTA})
    return {"items": items, **_counts(totals)}


@router.get("/statistics/calendar")
def calendar(
    user: CurrentUser, db: Db, month: Annotated[str, Query(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")]
):
    try:
        first = date.fromisoformat(month + "-01")
    except ValueError as error:
        raise ApiError(422, "INVALID_INPUT", "月份无效。") from error
    last = first.replace(day=monthrange(first.year, first.month)[1])
    studied = _studied(db, user.id, first, last)
    return {
        "items": [
            {"date": day, "studied": day in studied}
            for day in (first.replace(day=i) for i in range(1, last.day + 1))
        ]
    }


@router.get("/statistics/day")
def details(
    user: CurrentUser,
    db: Db,
    day: Annotated[date, Query(alias="date")],
    cursor: Cursor = 0,
    limit: PageSize = 20,
):
    views = select(
        literal("view").label("kind"),
        StudyEvent.id.label("id"),
        StudyEvent.item_id.label("item_id"),
        StudyEvent.created_at.label("at"),
        literal(None).label("answer"),
        literal(None).label("result"),
        literal(None).label("round_no"),
    ).where(StudyEvent.user_id == user.id, StudyEvent.kind == "view", StudyEvent.business_on == day)
    answers = select(
        literal("answer"),
        Attempt.id,
        Attempt.item_id,
        Attempt.submitted_at,
        Attempt.answer,
        Attempt.result,
        Attempt.round_no,
    ).where(Attempt.user_id == user.id, Attempt.business_on == day)
    events = union_all(views, answers).subquery()
    rows = db.execute(
        select(events, PracticeItem.snapshot, Word.id.label("word_id"), Word.deleted_at)
        .join(PracticeItem, events.c.item_id == PracticeItem.id)
        .join(Word, PracticeItem.word_id == Word.id)
        .where(PracticeItem.user_id == user.id, Word.user_id == user.id)
        .order_by(events.c.at.desc(), events.c.kind, events.c.id.desc())
        .offset(cursor)
        .limit(limit + 1)
    )
    result = [
        {
            "kind": r.kind,
            "at": r.at,
            "word_id": str(r.word_id),
            "spelling": r.snapshot["target"]["spelling"],
            "deleted": bool(r.deleted_at),
            "answer": r.answer,
            "result": r.result,
            "round_no": r.round_no,
        }
        for r in rows
    ]
    seconds = _durations(db, user.id, StudyEvent.business_on == day)
    return {**_page(result, cursor, limit), "active_seconds": seconds.get(day, 0)}


def _wrong_spellings(db: Session, user_id: int, word_ids: list[int], current: bool = False) -> dict:
    query = (
        select(Attempt.word_id, Attempt.answer)
        .where(Attempt.user_id == user_id, Attempt.word_id.in_(word_ids), Attempt.result == "wrong")
        .order_by(Attempt.submitted_at.desc(), Attempt.id.desc())
    )
    if current:
        query = query.join(
            WordProgress,
            and_(
                WordProgress.word_id == Attempt.word_id,
                WordProgress.user_id == user_id,
                WordProgress.epoch == Attempt.epoch,
            ),
        )
    by_word = defaultdict(list)
    for word_id, answer in db.execute(query):
        if len(by_word[word_id]) < 10 and answer not in by_word[word_id]:
            by_word[word_id].append(answer)
    return by_word


def word_totals(db: Session, user_id: int, word_id: int) -> dict:
    count, wrong, unknown = db.execute(
        select(
            func.count(),
            func.count().filter(Attempt.result == "wrong"),
            func.count().filter(Attempt.result == "unknown"),
        ).where(Attempt.user_id == user_id, Attempt.word_id == word_id)
    ).one()
    return {
        "attempt_count": count,
        "wrong_count": wrong,
        "unknown_count": unknown,
        "wrong_spellings": _wrong_spellings(db, user_id, [word_id])[word_id],
    }


@router.get("/statistics/mistakes")
def mistakes(
    user: CurrentUser,
    db: Db,
    scope: Literal["current", "history"] = "current",
    cursor: Cursor = 0,
    limit: PageSize = 20,
):
    current = scope == "current"
    primary = func.count().filter(Attempt.round_no == 0)
    latest = func.max(Attempt.business_on)
    query = (
        select(
            Word.id,
            Word.spelling,
            Word.deleted_at,
            WordProgress.clean_days,
            func.count().filter(Attempt.result == "wrong").label("wrong"),
            func.count().filter(Attempt.result == "unknown").label("unknown"),
            primary.label("primary_failures"),
            latest.label("last_wrong_on"),
        )
        .join(WordProgress, WordProgress.word_id == Word.id)
        .join(Attempt, Attempt.word_id == Word.id)
        .where(
            Word.user_id == user.id,
            WordProgress.user_id == user.id,
            Attempt.user_id == user.id,
            Attempt.result.in_(FAILURES),
        )
        .group_by(Word.id, WordProgress.word_id)
        .order_by(primary.desc(), latest.desc(), Word.id)
        .offset(cursor)
        .limit(limit + 1)
    )
    if current:
        query = query.where(
            Word.deleted_at.is_(None),
            func.jsonb_array_length(Word.senses) > 0,
            WordProgress.is_mistake,
            WordProgress.epoch == Attempt.epoch,
        )
    rows = db.execute(query).all()
    spellings = _wrong_spellings(db, user.id, [r.id for r in rows], current)
    return _page(
        [
            {
                "word_id": str(r.id),
                "spelling": r.spelling,
                "deleted": bool(r.deleted_at),
                "wrong": r.wrong,
                "unknown": r.unknown,
                "primary_failures": r.primary_failures,
                "last_wrong_on": r.last_wrong_on,
                "clean_days": r.clean_days,
                "wrong_spellings": spellings[r.id],
            }
            for r in rows
        ],
        cursor,
        limit,
    )


@router.get("/words/{word_id}/attempts")
def attempts(
    word_id: ResourceId,
    user: CurrentUser,
    db: Db,
    start: date | None = None,
    end: date | None = None,
    cursor: Cursor = 0,
    limit: PageSize = 20,
):
    if not db.scalar(select(Word.id).where(Word.id == word_id, Word.user_id == user.id)):
        raise ApiError(404, "NOT_FOUND", "词条不存在。")
    query = (
        select(Attempt, PracticeItem.snapshot)
        .join(PracticeItem, Attempt.item_id == PracticeItem.id)
        .where(
            Attempt.word_id == word_id, Attempt.user_id == user.id, PracticeItem.user_id == user.id
        )
        .order_by(Attempt.submitted_at.desc(), Attempt.id.desc())
        .offset(cursor)
        .limit(limit + 1)
    )
    if start:
        query = query.where(Attempt.business_on >= start)
    if end:
        query = query.where(Attempt.business_on <= end)
    return _page(
        [
            {
                "id": str(a.id),
                "word_id": str(word_id),
                "spelling": snapshot["target"]["spelling"],
                "submitted_at": a.submitted_at,
                "business_on": a.business_on,
                "answer": a.answer,
                "result": a.result,
                "used_hint": a.used_hint,
                "source": a.source,
                "round_no": a.round_no,
                "level_before": a.before_state["level"],
                "level_after": a.after_state["level"],
                "due_on": a.after_state["due_on"],
            }
            for a, snapshot in db.execute(query)
        ],
        cursor,
        limit,
    )
