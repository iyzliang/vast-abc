from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.common import ApiError, now, today

from .models import AIAccess, AIDaily, Job, JobItem


def ai_info(db: Session, user_id: int) -> dict:
    access = db.get(AIAccess, user_id)
    day = db.get(AIDaily, (user_id, today()))
    enabled = bool(access and access.enabled)
    limit = access.daily_limit if enabled else 0
    used = day.used if day else 0
    reserved = day.reserved if day else 0
    return {
        "enabled": enabled,
        "daily_limit": limit,
        "used": used,
        "reserved": reserved,
        "remaining": max(0, limit - used - reserved),
    }


def require_ai(db: Session, user_id: int) -> None:
    access = db.get(AIAccess, user_id)
    if not access or not access.enabled:
        raise ApiError(403, "AI_NOT_ALLOWED", "当前账号未开启 AI 补全，请手动填写。")


def candidate(db: Session, user_id: int, job_id: int, spelling: str) -> dict:
    require_ai(db, user_id)
    item = db.scalar(
        select(JobItem)
        .join(Job, Job.id == JobItem.job_id)
        .where(
            Job.user_id == user_id,
            Job.kind == "ai",
            Job.id == int(job_id),
            JobItem.user_id == user_id,
            JobItem.state == "succeeded",
            JobItem.word_id.is_(None),
            JobItem.ordinal == 1,
            Job.updated_at > now() - timedelta(days=7),
        )
    )
    if not item or item.input["spelling"] != spelling:
        raise ApiError(409, "ITEM_STALE", "补全候选已过期或英文已修改，请刷新。")
    return item.output["candidate"]


def queue_clear(db: Session, user_id: int) -> dict:
    job = Job(user_id=user_id, kind="clear")
    db.add(job)
    db.flush()
    return {"id": str(job.id), "kind": job.kind, "state": job.state}
