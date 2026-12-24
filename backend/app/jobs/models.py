from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Numeric,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.common import now
from app.db import Base


class Owned:
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Job(Owned, Base):
    __tablename__ = "jobs"
    __table_args__ = (
        UniqueConstraint("user_id", "id"),
        ForeignKeyConstraint(
            ["user_id", "parent_id"], ["jobs.user_id", "jobs.id"], ondelete="CASCADE"
        ),
        UniqueConstraint("parent_id", "kind"),
        CheckConstraint("kind IN ('preview','import','export','ai','clear','deactivate')"),
        CheckConstraint("state IN ('queued','running','succeeded','partial','failed','cancelled')"),
        Index("ix_jobs_claim", "state", "run_after", "lease_until"),
        Index("ix_jobs_history", "user_id", "created_at"),
    )
    kind: Mapped[str] = mapped_column(Text)
    parent_id: Mapped[int | None] = mapped_column(BigInteger)
    state: Mapped[str] = mapped_column(Text, default="queued")
    options: Mapped[dict] = mapped_column(JSONB, default=dict)
    counts: Mapped[dict] = mapped_column(JSONB, default=dict)
    file_ref: Mapped[str | None] = mapped_column(Text)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_code: Mapped[str | None] = mapped_column(Text)
    run_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_owner: Mapped[str | None] = mapped_column(Text)
    tries: Mapped[int] = mapped_column(default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class JobItem(Owned, Base):
    __tablename__ = "job_items"
    __table_args__ = (
        UniqueConstraint("user_id", "id"),
        UniqueConstraint("job_id", "ordinal"),
        ForeignKeyConstraint(
            ["user_id", "job_id"], ["jobs.user_id", "jobs.id"], ondelete="CASCADE"
        ),
        ForeignKeyConstraint(
            ["user_id", "word_id"], ["words.user_id", "words.id"], ondelete="CASCADE"
        ),
        CheckConstraint("state IN ('queued','running','succeeded','skipped','failed')"),
        CheckConstraint("quota_state IN ('none','reserved','used','released')"),
        Index("ix_job_items_queue", "job_id", "state", "ordinal"),
        Index("ix_job_items_word", "user_id", "word_id"),
    )
    job_id: Mapped[int] = mapped_column(BigInteger)
    ordinal: Mapped[int]
    word_id: Mapped[int | None] = mapped_column(BigInteger)
    expected_version: Mapped[int | None]
    category: Mapped[str | None] = mapped_column(Text)
    input: Mapped[dict | None] = mapped_column(JSONB)
    output: Mapped[dict | None] = mapped_column(JSONB)
    state: Mapped[str] = mapped_column(Text, default="queued")
    error_code: Mapped[str | None] = mapped_column(Text)
    tries: Mapped[int] = mapped_column(default=0)
    quota_state: Mapped[str] = mapped_column(Text, default="none")
    usage_on: Mapped[date | None]


class AIAccess(Base):
    __tablename__ = "ai_access"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    enabled: Mapped[bool] = mapped_column(default=False)
    daily_limit: Mapped[int] = mapped_column(CheckConstraint("daily_limit >= 0"), default=0)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class AIAccessChange(Owned, Base):
    __tablename__ = "ai_access_changes"

    operator: Mapped[str] = mapped_column(Text)
    before: Mapped[dict] = mapped_column(JSONB)
    after: Mapped[dict] = mapped_column(JSONB)


class AIDaily(Base):
    __tablename__ = "ai_daily"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    usage_on: Mapped[date] = mapped_column(primary_key=True)
    reserved: Mapped[int] = mapped_column(CheckConstraint("reserved >= 0"), default=0)
    used: Mapped[int] = mapped_column(CheckConstraint("used >= 0"), default=0)


class AICache(Base):
    __tablename__ = "ai_cache"

    cache_key: Mapped[str] = mapped_column(Text, primary_key=True)
    model: Mapped[str] = mapped_column(Text)
    prompt_version: Mapped[str] = mapped_column(Text)
    schema_version: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict | None] = mapped_column(JSONB)
    lease_owner: Mapped[str | None] = mapped_column(Text)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    generated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AICall(Owned, Base):
    __tablename__ = "ai_calls"
    __table_args__ = (
        UniqueConstraint("job_item_id", "attempt_no"),
        ForeignKeyConstraint(
            ["user_id", "job_item_id"], ["job_items.user_id", "job_items.id"], ondelete="CASCADE"
        ),
    )
    job_item_id: Mapped[int] = mapped_column(BigInteger)
    attempt_no: Mapped[int]
    usage_on: Mapped[date]
    model: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(Text)
    input_tokens: Mapped[int | None]
    output_tokens: Mapped[int | None]
    cache_hit_tokens: Mapped[int | None]
    estimated_cost: Mapped[Decimal | None] = mapped_column(Numeric(16, 8))
    error_code: Mapped[str | None] = mapped_column(Text)


class AIMonth(Base):
    """个人任务到期或账号清空后仍保留匿名费用汇总。"""

    __tablename__ = "ai_months"

    month: Mapped[date] = mapped_column(primary_key=True)
    cost: Mapped[Decimal] = mapped_column(Numeric(16, 8), default=0)
    pending: Mapped[int] = mapped_column(CheckConstraint("pending >= 0"), default=0)
