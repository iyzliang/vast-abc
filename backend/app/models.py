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
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


class Timestamps:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class User(Timestamps, Base):
    __tablename__ = "users"
    __table_args__ = (CheckConstraint("state IN ('active', 'clearing', 'closing')"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    wx_openid: Mapped[str] = mapped_column(unique=True)
    public_no: Mapped[str] = mapped_column(unique=True)
    state: Mapped[str] = mapped_column(default="active")
    data_version: Mapped[int] = mapped_column(default=1)
    preferences: Mapped["Preferences"] = relationship(
        cascade="all, delete-orphan", passive_deletes=True
    )


class Preferences(Timestamps, Base):
    __tablename__ = "preferences"
    __table_args__ = (
        CheckConstraint("daily_new BETWEEN 0 AND 100"),
        CheckConstraint("group_size IN (5,10,15,20)"),
        CheckConstraint("review_limit IN (20,50,100)"),
        CheckConstraint("new_order IN ('random','oldest','newest')"),
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    daily_new: Mapped[int] = mapped_column(SmallInteger, default=20)
    group_size: Mapped[int] = mapped_column(SmallInteger, default=5)
    review_limit: Mapped[int | None] = mapped_column(SmallInteger, default=50)
    new_order: Mapped[str] = mapped_column(default="random")
    reinforce: Mapped[bool] = mapped_column(default=True)
    show_note: Mapped[bool] = mapped_column(default=True)
    show_example: Mapped[bool] = mapped_column(default=True)


class AuthSession(Base):
    __tablename__ = "auth_sessions"
    token_digest: Mapped[str] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Word(Timestamps, Base):
    __tablename__ = "words"
    __table_args__ = (
        UniqueConstraint("user_id", "norm"),
        UniqueConstraint("user_id", "id"),
        CheckConstraint("length(norm) > 0 AND jsonb_typeof(senses) = 'array'"),
        Index("ix_words_order", "user_id", "created_at", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    spelling: Mapped[str]
    norm: Mapped[str]
    ipa: Mapped[str | None]
    note: Mapped[str | None]
    example_en: Mapped[str | None]
    example_zh: Mapped[str | None]
    senses: Mapped[list[dict]] = mapped_column(JSONB, default=list)
    ai_fields: Mapped[list[str]] = mapped_column(JSONB, default=list)
    version: Mapped[int] = mapped_column(default=1)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    progress: Mapped["WordProgress"] = relationship(
        cascade="all, delete-orphan", passive_deletes=True
    )

    @property
    def status(self) -> str:
        if self.deleted_at:
            return "deleted"
        if not self.senses:
            return "incomplete"
        p = self.progress
        if not p.first_seen_at:
            return "unseen"
        if not p.first_answered_at:
            return "learned"
        return "mastered" if p.level >= 5 else "learning"


class WordProgress(Timestamps, Base):
    __tablename__ = "word_progress"
    __table_args__ = (
        ForeignKeyConstraint(
            ["user_id", "word_id"], ["words.user_id", "words.id"], ondelete="CASCADE"
        ),
        CheckConstraint("level BETWEEN 0 AND 7 AND epoch >= 1"),
        CheckConstraint("clean_days BETWEEN 0 AND 3"),
        CheckConstraint(
            "first_answered_at IS NULL OR (first_seen_at IS NOT NULL AND due_on IS NOT NULL)"
        ),
        Index("ix_progress_schedule", "user_id", "is_mistake", "due_on", "level", "word_id"),
    )
    word_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger)
    epoch: Mapped[int] = mapped_column(default=1)
    first_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    first_answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    level: Mapped[int] = mapped_column(SmallInteger, default=0)
    due_on: Mapped[date | None]
    last_plan_on: Mapped[date | None]
    is_mistake: Mapped[bool] = mapped_column(default=False)
    clean_days: Mapped[int] = mapped_column(SmallInteger, default=0)
    last_clean_on: Mapped[date | None]
    last_nonclean_on: Mapped[date | None]


class Operation(Base):
    __tablename__ = "operations"
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    key: Mapped[UUID] = mapped_column(primary_key=True)
    action: Mapped[str]
    body_digest: Mapped[str]
    response: Mapped[dict] = mapped_column(JSONB)
    status: Mapped[int] = mapped_column(SmallInteger)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
