from datetime import timedelta
from hashlib import sha256
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import insert, literal, select
from sqlalchemy.orm import selectinload

from app.auth import CurrentUser
from app.common import ApiError, now
from app.db import Db
from app.models import Word

from .access import require_ai
from .excel import workbook
from .files import MAX_BYTES, MAX_ROWS, MIME, directory, save_files
from .models import AIAccess, Job, JobItem
from .queue import MESSAGES, RETRYABLE, ai_item, enqueue, release, summary

router = APIRouter(tags=["Excel 与任务"])
Identifier = Annotated[int, Field(gt=0, lt=2**63)]
PageSize = Annotated[int, Query(ge=1, le=100)]


class RequestBody(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class RestoreRow(RequestBody):
    row: Annotated[int, Field(ge=2, le=MAX_ROWS + 1)]
    progress_action: Literal["keep", "reset"]


class Confirm(RequestBody):
    preview_id: Identifier
    duplicate_policy: Literal["skip", "update_nonempty"] = "skip"
    restore_rows: list[RestoreRow] = Field(default_factory=list, max_length=MAX_ROWS)
    ai_fill: bool = False


class PreviewAI(RequestBody):
    spelling: str = Field(min_length=1, max_length=200, pattern=r"^[^\x00-\x1f\ufffe\uffff]+$")


class BatchAI(RequestBody):
    word_ids: list[Identifier] = Field(min_length=1, max_length=MAX_ROWS)


class Retry(RequestBody):
    ordinals: list[Identifier] | None = Field(default=None, min_length=1, max_length=MAX_ROWS)


def owned_job(db: Db, user_id: int, job_id: int, *, lock: bool = False) -> Job:
    query = select(Job).where(Job.id == job_id, Job.user_id == user_id)
    job = db.scalar(query.with_for_update() if lock else query)
    if job is None:
        raise ApiError(404, "NOT_FOUND", "任务不存在。")
    return job


def check_expiry(job: Job) -> None:
    if not job.expires_at or job.expires_at <= now():
        raise ApiError(410, "FILE_EXPIRED", MESSAGES["FILE_EXPIRED"])


def download(data: bytes, filename: str) -> Response:
    return Response(
        data,
        media_type=MIME,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "private, no-store",
        },
    )


@router.get("/imports/template")
def template(user: CurrentUser):
    return download(workbook([]), "Vast-ABC-template.xlsx")


@router.post("/imports/preview", status_code=202)
def preview(file: UploadFile, user: CurrentUser, db: Db):
    raw = file.file.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ApiError(413, "FILE_TOO_LARGE", MESSAGES["FILE_TOO_LARGE"])
    # 微信临时文件名可能没有后缀，实际工作簿格式由 Worker 校验。
    if Path(file.filename or "").suffix.lower() not in {"", ".xlsx"} or not raw.startswith(b"PK"):
        raise ApiError(422, "INVALID_TEMPLATE", MESSAGES["INVALID_TEMPLATE"])
    return summary(
        enqueue(
            db,
            user.id,
            "preview",
            file_ref=save_files(user.id, [raw]),
            options={"digest": sha256(raw).hexdigest()},
            expires_at=now() + timedelta(days=1),
        )
    )


@router.post("/imports/confirm", status_code=202)
def confirm(body: Confirm, user: CurrentUser, db: Db):
    source = owned_job(db, user.id, body.preview_id, lock=True)
    if source.kind != "preview" or source.state != "succeeded":
        raise ApiError(409, "INVALID_TEMPLATE", "需要先完成有效预览。")
    check_expiry(source)
    options = body.model_dump()
    child = db.scalar(select(Job).where(Job.user_id == user.id, Job.parent_id == source.id))
    if child:
        if all(child.options.get(k) == value for k, value in options.items()):
            return summary(child)
        raise ApiError(409, "IDEMPOTENCY_CONFLICT", "此预览已确认，请勿更改导入策略。")

    if body.restore_rows:
        selected = {choice.row: choice.progress_action for choice in body.restore_rows}
        available = set(
            db.scalars(
                select(JobItem.ordinal).where(
                    JobItem.user_id == user.id,
                    JobItem.job_id == source.id,
                    JobItem.category == "deleted",
                )
            )
        )
        if len(selected) != len(body.restore_rows) or not selected.keys() <= available:
            raise ApiError(422, "INVALID_INPUT", "请选择预览中已删除的行，每行只能选择一次。")
    access = db.get(AIAccess, user.id)
    if body.ai_fill and not (access and access.enabled):
        options["ai_skipped_reason"] = "AI_NOT_ALLOWED"
    job = enqueue(db, user.id, "import", parent_id=source.id, options=options)
    db.execute(
        insert(JobItem).from_select(
            [
                "job_id",
                "user_id",
                "ordinal",
                "word_id",
                "expected_version",
                "category",
                "input",
                "error_code",
            ],
            select(
                literal(job.id),
                JobItem.user_id,
                JobItem.ordinal,
                JobItem.word_id,
                JobItem.expected_version,
                JobItem.category,
                JobItem.input,
                JobItem.error_code,
            ).where(JobItem.user_id == user.id, JobItem.job_id == source.id),
        )
    )
    return {**summary(job), "ai_skipped_reason": options.get("ai_skipped_reason")}


@router.post("/exports", status_code=202)
def export(user: CurrentUser, db: Db):
    return summary(enqueue(db, user.id, "export"))


@router.post("/ai/previews", status_code=202)
def preview_ai(body: PreviewAI, user: CurrentUser, db: Db):
    require_ai(db, user.id)
    job = enqueue(db, user.id, "ai", options={"manual": True})
    db.add(
        JobItem(
            job_id=job.id,
            user_id=user.id,
            ordinal=1,
            input={"spelling": " ".join(body.spelling.split())},
        )
    )
    return summary(job)


@router.post("/ai/batches", status_code=202)
def batch_ai(body: BatchAI, user: CurrentUser, db: Db):
    require_ai(db, user.id)
    ids = list(dict.fromkeys(body.word_ids))
    words = {
        w.id: w
        for w in db.scalars(
            select(Word)
            .options(selectinload(Word.progress))
            .where(Word.user_id == user.id, Word.deleted_at.is_(None), Word.id.in_(ids))
        )
    }
    if len(words) != len(ids):
        raise ApiError(404, "NOT_FOUND", "词条不存在。")
    job = enqueue(db, user.id, "ai")
    db.add_all(ai_item(job, ordinal, words[key]) for ordinal, key in enumerate(ids, 1))
    return summary(job)


@router.get("/jobs")
def jobs(
    db: Db,
    user: CurrentUser,
    kind: str | None = None,
    state: str | None = None,
    cursor: Identifier | None = None,
    limit: PageSize = 20,
):
    query = select(Job).where(Job.user_id == user.id)
    if kind:
        query = query.where(Job.kind == kind)
    if state:
        query = query.where(Job.state == state)
    if cursor:
        query = query.where(Job.id < cursor)
    page = db.scalars(query.order_by(Job.id.desc()).limit(limit + 1)).all()
    return {
        "items": [{**summary(j), "created_at": j.created_at} for j in page[:limit]],
        "next_cursor": str(page[limit - 1].id) if len(page) > limit else None,
    }


@router.get("/jobs/{job_id}")
def get_job(job_id: Identifier, db: Db, user: CurrentUser):
    job = owned_job(db, user.id, job_id)
    if user.state != "active" and job.kind != "clear":
        raise ApiError(409, "ACCOUNT_BUSY", "清理期间仅可查看清理进度。")
    children = db.scalars(select(Job).where(Job.user_id == user.id, Job.parent_id == job.id))
    return {
        **summary(job),
        "created_at": job.created_at,
        "expires_at": job.expires_at,
        "estimated_ai_words": job.options.get("estimated_ai_words", 0),
        "estimated_ai_updates": job.options.get("estimated_ai_updates", 0),
        "ai_skipped_reason": job.options.get("ai_skipped_reason"),
        "error_code": job.error_code,
        "message": MESSAGES.get(job.error_code),
        "children": [summary(child) for child in children],
        "files": job.options.get("files", []) if job.expires_at and job.expires_at > now() else [],
    }


@router.get("/jobs/{job_id}/items")
def list_items(
    job_id: Identifier,
    user: CurrentUser,
    db: Db,
    category: str | None = None,
    state: str | None = None,
    cursor: Identifier | None = None,
    limit: PageSize = 20,
):
    job = owned_job(db, user.id, job_id)
    if job.kind == "ai":
        require_ai(db, user.id)
    query = select(JobItem).where(JobItem.user_id == user.id, JobItem.job_id == job.id)
    if category:
        query = query.where(JobItem.category == category)
    if state:
        query = query.where(JobItem.state == state)
    if cursor:
        query = query.where(JobItem.ordinal > cursor)
    page = db.scalars(query.order_by(JobItem.ordinal).limit(limit + 1)).all()
    return {
        "items": [
            {
                "ordinal": row.ordinal,
                "row": row.ordinal,
                "state": row.state,
                "category": row.category,
                "spelling": row.input.get("spelling"),
                "error_code": row.error_code,
                "reason": MESSAGES.get(row.error_code),
                "word_id": str(row.word_id) if row.word_id else None,
                "retryable": row.state == "failed" and row.error_code in RETRYABLE,
                "candidate": (row.output or {}).get("candidate"),
                "cache_hit": (row.output or {}).get("cache_hit"),
                "needs_ai": (row.output or {}).get("needs_ai", False),
            }
            for row in page[:limit]
        ],
        "next_cursor": str(page[limit - 1].ordinal) if len(page) > limit else None,
    }


@router.get("/jobs/{job_id}/files/{ordinal}")
def job_file(job_id: Identifier, ordinal: Identifier, user: CurrentUser, db: Db):
    job = owned_job(db, user.id, job_id)
    if job.kind != "export" or ordinal > len(job.options.get("files", [])):
        raise ApiError(404, "NOT_FOUND", "文件不存在。")
    check_expiry(job)
    try:
        data = (directory(user.id, job.file_ref) / f"{ordinal}.xlsx").read_bytes()
    except FileNotFoundError as exc:
        raise ApiError(410, "FILE_EXPIRED", MESSAGES["FILE_EXPIRED"]) from exc
    return download(data, job.options["files"][ordinal - 1]["filename"])


@router.post("/jobs/{job_id}/retry", status_code=202)
def retry(job_id: Identifier, user: CurrentUser, db: Db, body: Retry | None = None):
    job = owned_job(db, user.id, job_id, lock=True)
    if job.kind == "ai":
        require_ai(db, user.id)
    if job.state not in {"partial", "failed"}:
        raise ApiError(409, "ITEM_STALE", "任务当前不可重试。")
    if job.kind == "preview":
        check_expiry(job)
    query = select(JobItem).where(
        JobItem.user_id == user.id,
        JobItem.job_id == job.id,
        JobItem.state == "failed",
        JobItem.error_code.in_(RETRYABLE),
    )
    if body and body.ordinals:
        query = query.where(JobItem.ordinal.in_(body.ordinals))
    items = db.scalars(query).all()
    if not items and job.error_code != "WORKER_ERROR":
        raise ApiError(409, "ITEM_STALE", "没有可重试的任务项。")
    counts = job.counts.copy()
    for item in items:
        counts["failed"] -= 1
        if item.error_code == "AI_QUOTA_EXHAUSTED":
            counts["quota_exhausted"] -= 1
        item.output = {"retry_start": item.tries}
        item.state, item.category, item.error_code = "queued", None, None
    job.counts, job.tries = counts, 0
    release(job, "queued")
    return summary(job)
