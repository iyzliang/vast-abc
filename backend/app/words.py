import re
from typing import Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from sqlalchemy import and_, func, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import contains_eager

from app.auth import CurrentUser
from app.common import ApiError, normalize, now, today
from app.db import Db
from app.models import Word, WordProgress

router = APIRouter(prefix="/words", tags=["个人词库"])
Id = Annotated[int, Field(gt=0, le=2**63 - 1)]
Spelling = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=200, pattern=r"^[^\n\r]+$"),
]
ProgressAction = Literal["keep", "reset"]
AI_FIELDS = ("ipa", "senses", "example_en", "example_zh")


class CellFields(BaseModel):
    """手动输入和 Excel 导入采用相同的可往返字符范围。"""

    @field_validator("*", mode="before")
    @classmethod
    def valid_text(cls, value):
        if isinstance(value, str) and re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", value):
            raise ValueError("内容包含不受支持的控制字符")
        return value


class Sense(CellFields):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    pos: str | None = Field(None, max_length=40, pattern=r"^[^\n\r]*$")
    zh: str = Field(min_length=1, max_length=500, pattern=r"^[^\n\r]+$")


class WordCreate(CellFields):
    model_config = ConfigDict(extra="forbid")
    spelling: Spelling
    senses: list[Sense] = Field(default_factory=list, max_length=50)
    ipa: str | None = Field(None, max_length=300)
    note: str | None = Field(None, max_length=4000)
    example_en: str | None = Field(None, max_length=2000)
    example_zh: str | None = Field(None, max_length=2000)
    candidate_job_id: Id | None = None

    @field_validator("spelling")
    @classmethod
    def trim(cls, value: str | None):
        if value is None:
            raise ValueError("英文不能为空")
        return " ".join(value.split())


class WordEdit(WordCreate):
    spelling: Spelling | None = None
    version: int
    progress_action: ProgressAction | None = None


class WordVersion(BaseModel):
    id: Id
    version: int


class Remove(BaseModel):
    items: list[WordVersion] = Field(min_length=1, max_length=5000)
    confirmed: Literal[True]


class Restore(BaseModel):
    version: int
    progress_action: ProgressAction


def serialize_word(word: Word) -> dict:
    p = word.progress
    return {
        "id": str(word.id),
        "version": word.version,
        "status": word.status,
        "spelling": word.spelling,
        "senses": word.senses,
        "ipa": word.ipa,
        "note": word.note,
        "example_en": word.example_en,
        "example_zh": word.example_zh,
        "ai_fields": word.ai_fields,
        "level": p.level,
        "due_on": p.due_on,
        "first_seen_at": p.first_seen_at,
        "first_answered_at": p.first_answered_at,
        "is_mistake": p.is_mistake and bool(word.senses),
        "created_at": word.created_at,
    }


def reset_progress(word: Word) -> None:
    p = word.progress
    p.epoch += 1
    p.first_seen_at = p.first_answered_at = None
    p.due_on = p.last_plan_on = p.last_clean_on = p.last_nonclean_on = None
    p.level = p.clean_days = 0
    p.is_mistake = False


def check_version(word: Word, version: int):
    if word.version != version:
        raise ApiError(
            409, "VERSION_CONFLICT", "词条已更新，请刷新。", {"current_version": word.version}
        )


def find_word(db: Db, user_id: int, word_id: int, deleted: bool = False) -> Word:
    word = db.scalar(select(Word).where(Word.id == word_id, Word.user_id == user_id))
    if not word or bool(word.deleted_at) != deleted:
        raise ApiError(404, "NOT_FOUND", "词条不存在。")
    return word


def check_duplicate(db: Db, user_id: int, norm: str):
    existing = db.scalar(select(Word).where(Word.user_id == user_id, Word.norm == norm))
    if existing:
        deleted = bool(existing.deleted_at)
        raise ApiError(
            409,
            "WORD_DELETED" if deleted else "WORD_EXISTS",
            "词条已删除，可恢复。" if deleted else "词条已存在。",
            {"id": str(existing.id), "version": existing.version, "level": existing.progress.level},
        )


def apply_fields(db: Db, word: Word, body: WordCreate):
    fields = body.model_dump(
        include={"spelling", "ipa", "senses", "note", "example_en", "example_zh"},
        exclude_unset=True,
    )
    marked = set(word.ai_fields or [])
    for key, value in fields.items():
        if getattr(word, key) != value:
            marked.discard(key)
        setattr(word, key, value)
    if body.candidate_job_id:
        from app.jobs.access import candidate

        source = candidate(db, word.user_id, body.candidate_job_id, word.spelling)
        marked.update(k for k in AI_FIELDS if source.get(k) and getattr(word, k) == source[k])
    word.ai_fields = sorted(marked)


@router.get("")
def list_words(
    user: CurrentUser,
    db: Db,
    q: str = "",
    status: Literal["incomplete", "unseen", "learned", "learning", "mastered"] | None = None,
    due: bool = False,
    mistake: bool = False,
    order: Literal["oldest", "newest"] = "newest",
    cursor: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
):
    p = WordProgress
    query = (
        select(Word).join(Word.progress).where(Word.user_id == user.id, Word.deleted_at.is_(None))
    )
    complete = func.jsonb_array_length(Word.senses) > 0
    if q.strip():
        # 只搜索释义正文，避免输入 p 或 z 时误匹配 JSON 的 pos、zh 键。
        sense = func.jsonb_array_elements(Word.senses, type_=JSONB).column_valued("sense")
        matches = select(1).where(sense["zh"].astext.contains(q.strip(), autoescape=True))
        query = query.where(Word.norm.contains(normalize(q), autoescape=True) | matches.exists())
    if due:
        query = query.where(complete, p.due_on <= today())
    if mistake:
        query = query.where(complete, p.is_mistake)
    if status:
        flags = {
            "incomplete": ~complete,
            "unseen": and_(complete, p.first_seen_at.is_(None)),
            "learned": and_(complete, p.first_seen_at.is_not(None), p.first_answered_at.is_(None)),
            "learning": and_(complete, p.first_answered_at.is_not(None), p.level < 5),
            "mastered": and_(complete, p.first_answered_at.is_not(None), p.level >= 5),
        }
        query = query.where(flags[status])
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    query = query.order_by(Word.id.desc() if order == "newest" else Word.id.asc()).options(
        contains_eager(Word.progress)
    )
    words = db.scalars(query.limit(limit).offset(cursor))
    return {
        "items": [serialize_word(w) for w in words],
        "total": total,
        "next_cursor": str(cursor + limit) if cursor + limit < total else None,
    }


@router.post("", status_code=201)
def create_word(body: WordCreate, user: CurrentUser, db: Db):
    norm = normalize(body.spelling)
    check_duplicate(db, user.id, norm)
    word = Word(user_id=user.id, norm=norm, progress=WordProgress(user_id=user.id))
    apply_fields(db, word, body)
    db.add(word)
    db.flush()
    return serialize_word(word)


@router.get("/{word_id}")
def detail(word_id: Id, user: CurrentUser, db: Db):
    from app.learning.statistics import word_totals

    word = find_word(db, user.id, word_id)
    return {**serialize_word(word), **word_totals(db, user.id, word.id)}


@router.patch("/{word_id}")
@router.put("/{word_id}")
def edit(word_id: Id, body: WordEdit, user: CurrentUser, db: Db):
    word = find_word(db, user.id, word_id)
    check_version(word, body.version)
    if body.spelling and (norm := normalize(body.spelling)) != word.norm:
        check_duplicate(db, user.id, norm)
        if not body.progress_action:
            raise ApiError(409, "PROGRESS_CHOICE_REQUIRED", "拼写已变化，请选择保留或重置进度。")
        if body.progress_action == "reset":
            reset_progress(word)
        word.norm = norm
    apply_fields(db, word, body)
    word.version += 1
    db.flush()
    return serialize_word(word)


@router.post("/delete")
def remove(body: Remove, user: CurrentUser, db: Db):
    versions = {item.id: item.version for item in body.items}
    words = db.scalars(
        select(Word).where(
            Word.user_id == user.id, Word.id.in_(versions), Word.deleted_at.is_(None)
        )
    ).all()
    if len(words) != len(versions):
        raise ApiError(404, "NOT_FOUND", "选中的词条不存在，请刷新。")
    for word in words:
        check_version(word, versions[word.id])
        word.deleted_at = now()
        word.version += 1
    return {"deleted_count": len(words)}


@router.post("/{word_id}/restore")
def restore(word_id: Id, body: Restore, user: CurrentUser, db: Db):
    word = find_word(db, user.id, word_id, True)
    check_version(word, body.version)
    if body.progress_action == "reset":
        reset_progress(word)
    word.version += 1
    word.deleted_at = None
    return serialize_word(word)
