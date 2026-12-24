from datetime import timedelta

from sqlalchemy.orm import Session

from app.common import now
from app.models import Word

from .models import Job, JobItem

MESSAGES = {
    "INVALID_TEMPLATE": "工作簿或表头不正确，请使用七列 .xlsx 模板。",
    "UNSAFE_WORKBOOK": "请移除工作簿中的宏或外部链接后重新上传。",
    "FILE_TOO_LARGE": "文件超过 5 MiB、5000 行或解压后 50 MiB，请拆分。",
    "FILE_EXPIRED": "文件已过期，请重新上传或导出。",
    "FIELD_TOO_LONG": "有字段超出 Excel 单元格上限，请缩短后重试。",
    "MISSING_SPELLING": "缺少单词，请填写英文。",
    "FORMULA": "含公式，请粘贴为纯文本。",
    "SENSE_MISMATCH": "词性与释义未逐行对应，请检查换行。",
    "INVALID_WORD": "请检查字段长度、单元格错误或多余列。",
    "DUPLICATE_ROW": "文件内重复，只取第一条有效记录。",
    "WORD_EXISTS": "词库中已有此词。",
    "WORD_DELETED": "此词已删除，可选择恢复或重新学习。",
    "VERSION_CONFLICT": "预览后词条已变化，请重新预览。",
    "ITEM_STALE": "拼写、进度轮次或删除状态已变化，已跳过。",
    "NO_MISSING": "无需补全，或候选没有可安全填入的字段。",
    "AI_NOT_ALLOWED": "账号未开启 AI 补全，已保留原数据。",
    "AI_UNAVAILABLE": "模型服务暂不可用，可稍后重试或手填。",
    "AI_QUOTA_EXHAUSTED": "今日额度不足，可次日主动重试。",
    "AI_BUDGET_LIMIT": "本月模型费用已达保护线，可手动填写。",
    "AI_TIMEOUT": "未确认模型响应，已释放额度，请确认后重试。",
    "AI_INVALID_RESULT": "模型结果不完整或与原词不符，可重试或手填。",
    "AI_NO_DEFINITION": "模型未提供可靠释义，请手动补充。",
    "WORKER_ERROR": "处理暂时中断，请稍后重试。",
}
RETRYABLE = {
    "AI_UNAVAILABLE",
    "AI_QUOTA_EXHAUSTED",
    "AI_BUDGET_LIMIT",
    "AI_TIMEOUT",
    "AI_INVALID_RESULT",
    "WORKER_ERROR",
}
CATEGORIES = {
    "preview": ("new", "duplicate", "deleted", "invalid"),
    "import": ("created", "updated", "restored", "skipped", "failed"),
    "ai": ("completed", "cache_hits", "skipped", "failed", "quota_exhausted"),
}


def enqueue(db: Session, user_id: int, kind: str, **kwargs) -> Job:
    job = Job(
        user_id=user_id, kind=kind, counts=dict.fromkeys(CATEGORIES.get(kind, ()), 0), **kwargs
    )
    db.add(job)
    db.flush()
    return job


def summary(job: Job) -> dict:
    return {"id": str(job.id), "kind": job.kind, "state": job.state, "counts": job.counts}


def needs_ai(data: dict) -> bool:
    return (
        not data.get("ipa")
        or not data.get("senses")
        or any(not sense.get("pos") for sense in data["senses"])
        or not (data.get("example_en") or data.get("example_zh"))
    )


def ai_item(job: Job, ordinal: int, word: Word) -> JobItem:
    return JobItem(
        user_id=job.user_id,
        job_id=job.id,
        ordinal=ordinal,
        word_id=word.id,
        expected_version=word.version,
        input={"spelling": word.spelling, "epoch": word.progress.epoch},
    )


def record(job: Job, item: JobItem, category: str, error: str | None = None, **output) -> None:
    item.category, item.error_code, item.output = category, error, output
    item.state = category if category in {"failed", "skipped"} else "succeeded"
    counts = job.counts.copy()
    counts[category] += 1
    if output.get("cache_hit"):
        counts["cache_hits"] += 1
    if error == "AI_QUOTA_EXHAUSTED":
        counts["quota_exhausted"] += 1
    job.counts = counts


def release(job: Job, state: str, error: str | None = None, delay: int = 0) -> None:
    job.state, job.error_code = state, error
    job.lease_owner, job.lease_until = None, None
    job.run_after = now() + timedelta(seconds=delay)


def finish(job: Job) -> None:
    if job.counts.get("failed"):
        successes = sum(
            job.counts.get(k, 0) for k in ("created", "restored", "updated", "completed", "skipped")
        )
        release(job, "partial" if successes else "failed")
    else:
        release(job, "succeeded")
