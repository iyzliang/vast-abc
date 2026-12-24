from datetime import date, datetime
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    SmallInteger,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


def owned_reference(column: str, table: str) -> ForeignKeyConstraint:
    return ForeignKeyConstraint(
        ["user_id", column], [f"{table}.user_id", f"{table}.id"], ondelete="CASCADE"
    )


class PrivateRecord:
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class MutableRecord(PrivateRecord):
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class PlanItem(MutableRecord, Base):
    __tablename__ = "plan_items"
    __table_args__ = (
        UniqueConstraint("user_id", "id"),
        UniqueConstraint("user_id", "plan_on", "word_id"),
        owned_reference("word_id", "words"),
        CheckConstraint("kind IN ('review', 'new', 'pending')"),
        CheckConstraint("state IN ('queued', 'active', 'done', 'void')"),
        Index("ix_plan_queue", "user_id", "plan_on", "state", "rank"),
        Index("ix_plan_word", "user_id", "word_id"),
    )

    plan_on: Mapped[date]
    word_id: Mapped[int] = mapped_column(BigInteger)
    epoch: Mapped[int]
    kind: Mapped[str]
    rank: Mapped[int]
    is_extra: Mapped[bool] = mapped_column(default=False)
    state: Mapped[str] = mapped_column(default="queued")
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deferred_version: Mapped[int | None]
    new_order: Mapped[str | None]


class PracticeSession(MutableRecord, Base):
    __tablename__ = "practice_sessions"
    __table_args__ = (
        UniqueConstraint("user_id", "id"),
        CheckConstraint("mode IN ('plan','study','quiz','mistakes','retry')"),
        CheckConstraint("scope IN ('all','new','review','selected')"),
        CheckConstraint("phase IN ('study','question','feedback','summary')"),
        CheckConstraint("state IN ('active','paused','completed','ended')"),
        Index(
            "uq_practice_unfinished",
            "user_id",
            unique=True,
            postgresql_where=text("state IN ('active','paused')"),
        ),
    )

    mode: Mapped[str]
    scope: Mapped[str]
    kind: Mapped[str]
    phase: Mapped[str]
    state: Mapped[str] = mapped_column(default="active")
    group_no: Mapped[int] = mapped_column(default=1)
    cursor_item_id: Mapped[int | None] = mapped_column(BigInteger)
    settings: Mapped[dict] = mapped_column(JSONB)
    revision: Mapped[int] = mapped_column(default=1)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PracticeItem(MutableRecord, Base):
    __tablename__ = "practice_items"
    __table_args__ = (
        UniqueConstraint("user_id", "id"),
        UniqueConstraint("session_id", "group_no", "word_id", "round_no"),
        owned_reference("session_id", "practice_sessions"),
        owned_reference("word_id", "words"),
        owned_reference("plan_item_id", "plan_items"),
        CheckConstraint("round_no BETWEEN 0 AND 2"),
        CheckConstraint("source IN ('plan', 'free')"),
        CheckConstraint("state IN ('queued','shown','answered','void')"),
        Index("ix_practice_word", "user_id", "word_id"),
        Index("ix_practice_plan", "user_id", "plan_item_id"),
    )

    session_id: Mapped[int] = mapped_column(BigInteger)
    word_id: Mapped[int] = mapped_column(BigInteger)
    plan_item_id: Mapped[int | None] = mapped_column(BigInteger)
    epoch: Mapped[int]
    word_version: Mapped[int]
    group_no: Mapped[int]
    position: Mapped[int]
    round_no: Mapped[int] = mapped_column(SmallInteger, default=0)
    source: Mapped[str]
    snapshot: Mapped[dict] = mapped_column(JSONB)
    hint_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    viewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    state: Mapped[str] = mapped_column(default="queued")


class StudyEvent(PrivateRecord, Base):
    __tablename__ = "study_events"
    __table_args__ = (
        UniqueConstraint("user_id", "event_id"),
        owned_reference("session_id", "practice_sessions"),
        owned_reference("word_id", "words"),
        owned_reference("item_id", "practice_items"),
        CheckConstraint("kind IN ('view','reveal','active')"),
        CheckConstraint("kind <> 'active' OR (ended_at IS NOT NULL AND ended_at >= started_at)"),
        Index("ix_events_day", "user_id", "business_on"),
        Index("ix_events_session", "user_id", "session_id"),
        Index("ix_events_item", "user_id", "item_id"),
        Index("ix_events_word", "user_id", "word_id"),
    )

    session_id: Mapped[int] = mapped_column(BigInteger)
    item_id: Mapped[int] = mapped_column(BigInteger)
    word_id: Mapped[int] = mapped_column(BigInteger)
    epoch: Mapped[int]
    event_id: Mapped[UUID]
    kind: Mapped[str]
    business_on: Mapped[date]
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    first_contact: Mapped[bool] = mapped_column(default=False)


class Attempt(PrivateRecord, Base):
    __tablename__ = "attempts"
    __table_args__ = (
        UniqueConstraint("item_id"),
        owned_reference("session_id", "practice_sessions"),
        owned_reference("word_id", "words"),
        owned_reference("item_id", "practice_items"),
        CheckConstraint("round_no BETWEEN 0 AND 2"),
        CheckConstraint("result IN ('correct','assisted','wrong','unknown')"),
        CheckConstraint("source IN ('plan', 'free')"),
        CheckConstraint("(result = 'unknown') = (answer IS NULL)"),
        Index(
            "uq_attempt_adjusted",
            "user_id",
            "word_id",
            "epoch",
            "business_on",
            unique=True,
            postgresql_where=text("adjusted"),
        ),
        Index("ix_attempt_day", "user_id", "business_on", "submitted_at", "id"),
        Index("ix_attempt_word", "user_id", "word_id", "submitted_at"),
        Index("ix_attempt_session", "user_id", "session_id"),
    )

    item_id: Mapped[int] = mapped_column(BigInteger)
    session_id: Mapped[int] = mapped_column(BigInteger)
    word_id: Mapped[int] = mapped_column(BigInteger)
    epoch: Mapped[int]
    submitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    business_on: Mapped[date]
    answer: Mapped[str | None]
    result: Mapped[str]
    used_hint: Mapped[bool]
    source: Mapped[str]
    round_no: Mapped[int] = mapped_column(SmallInteger)
    adjusted: Mapped[bool]
    before_state: Mapped[dict] = mapped_column(JSONB)
    after_state: Mapped[dict] = mapped_column(JSONB)
    algorithm_version: Mapped[str]
