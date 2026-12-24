"""Excel 导入先快照、再逐行提交。每行的词条和任务结果共用一个事务。"""

from datetime import timedelta
from hashlib import sha256

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.common import normalize, now
from app.models import Word, WordProgress

from .excel import InvalidWorkbook, export_files, read_rows
from .files import directory, save_files
from .models import AIAccess, Job, JobItem
from .queue import enqueue, finish, needs_ai, record, release

DATA_FIELDS = ("spelling", "ipa", "senses", "note", "example_en", "example_zh")


def preview_rows(db: Session, job: Job, rows: list) -> None:
    valid = {normalize(data["spelling"]) for _, data, error in rows if not error}
    current = {
        w.norm: w
        for w in db.scalars(select(Word).where(Word.user_id == job.user_id, Word.norm.in_(valid)))
    }
    seen = set()
    estimated = estimated_updates = 0
    counts = job.counts.copy()
    for number, data, error in rows:
        key = normalize(data["spelling"])
        word = current.get(key)
        item = JobItem(
            user_id=job.user_id, job_id=job.id, ordinal=number, input=data, state="succeeded"
        )
        if error:
            category = "invalid"
            item.state = "failed"
        elif key in seen:
            category, error = "duplicate", "DUPLICATE_ROW"
        elif word:
            category, error = (
                ("deleted", "WORD_DELETED") if word.deleted_at else ("duplicate", "WORD_EXISTS")
            )
            item.word_id, item.expected_version = word.id, word.version
            projected = {k: getattr(word, k) for k in DATA_FIELDS} | nonempty_fields(word, data)
            item.output = {"needs_ai": needs_ai(projected)}
            if category == "duplicate":
                estimated_updates += int(item.output["needs_ai"])
        else:
            category = "new"
            item.output = {"needs_ai": needs_ai(data)}
            estimated += int(item.output["needs_ai"])
        if category != "invalid":
            seen.add(key)
        counts[category] += 1
        item.category, item.error_code = category, error
        db.add(item)
    job.options = {
        **job.options,
        "estimated_ai_words": estimated,
        "estimated_ai_updates": estimated_updates,
    }
    job.counts = counts
    release(job, "succeeded")


def nonempty_fields(word: Word, data: dict) -> dict:
    patch = {k: v for k, v in data.items() if v}
    if patch.get("senses"):
        # 同一中文可对应不同词性，按同释义的原始出现次序保留未填写的词性。
        existing = {}
        for entry in reversed(word.senses):
            existing.setdefault(entry["zh"], []).append(entry.get("pos"))
        senses = []
        for entry in patch["senses"]:
            previous = existing.get(entry["zh"])
            old_pos = previous.pop() if previous else None
            senses.append({**entry, "pos": entry["pos"] or old_pos})
        patch["senses"] = senses
    return patch


def merge_fields(word: Word, data: dict) -> None:
    patch = nonempty_fields(word, data)
    changed = {k for k, value in patch.items() if getattr(word, k) != value}
    for key in changed:
        setattr(word, key, patch[key])
    word.ai_fields = [key for key in word.ai_fields if key not in changed]


def import_one(db: Session, job: Job, item: JobItem, restore: dict) -> None:
    from app.words import reset_progress

    if item.category == "invalid":
        return record(job, item, "failed", item.error_code)
    if (
        item.error_code == "DUPLICATE_ROW"
        or item.category == "duplicate"
        and job.options["duplicate_policy"] == "skip"
        or item.category == "deleted"
        and item.ordinal not in restore
    ):
        return record(job, item, "skipped", item.error_code)
    key = normalize(item.input["spelling"])
    word = db.scalar(
        select(Word).where(Word.user_id == job.user_id, Word.norm == key).with_for_update(of=Word)
    )
    if (
        (word.id if word else None) != item.word_id
        or word
        and word.version != item.expected_version
    ):
        return record(job, item, "failed", "VERSION_CONFLICT")
    if word is None:
        word = Word(
            user_id=job.user_id, norm=key, progress=WordProgress(user_id=job.user_id), **item.input
        )
        db.add(word)
        db.flush()
        item.word_id = word.id
        result = "created"
    else:
        result = "updated"
        if word.deleted_at:
            if item.ordinal not in restore:
                return record(job, item, "failed", "VERSION_CONFLICT")
            if restore[item.ordinal] == "reset":
                reset_progress(word)
            word.deleted_at, result = None, "restored"
        merge_fields(word, item.input)
        word.version += 1
    ai = None
    if job.options["ai_fill"] and needs_ai({k: getattr(word, k) for k in DATA_FIELDS}):
        ai = {"spelling": word.spelling, "epoch": word.progress.epoch}
        item.expected_version = word.version
    record(job, item, result, ai=ai)


def after_import(db: Session, job: Job) -> None:
    finish(job)
    if not job.options["ai_fill"] or job.options.get("ai_skipped_reason"):
        return
    access = db.get(AIAccess, job.user_id)
    if not access or not access.enabled:
        job.options = {**job.options, "ai_skipped_reason": "AI_NOT_ALLOWED"}
        return
    if db.scalar(select(Job.id).where(Job.user_id == job.user_id, Job.parent_id == job.id)):
        return
    sources = db.scalars(
        select(JobItem)
        .where(
            JobItem.user_id == job.user_id, JobItem.job_id == job.id, JobItem.state == "succeeded"
        )
        .order_by(JobItem.ordinal)
    )
    targets = [row for row in sources if row.output.get("ai")]
    if targets:
        child = enqueue(db, job.user_id, "ai", parent_id=job.id)
        for ordinal, row in enumerate(targets, 1):
            db.add(
                JobItem(
                    user_id=job.user_id,
                    job_id=child.id,
                    ordinal=ordinal,
                    word_id=row.word_id,
                    expected_version=row.expected_version,
                    input=row.output["ai"],
                )
            )


def transfer(lease) -> None:
    if lease.kind == "import":
        with lease.hold() as (_, job):
            restore = {row["row"]: row["progress_action"] for row in job.options["restore_rows"]}
        while True:
            with lease.hold() as (db, job):
                item = db.scalar(
                    select(JobItem)
                    .where(
                        JobItem.job_id == job.id,
                        JobItem.user_id == job.user_id,
                        JobItem.state == "queued",
                    )
                    .order_by(JobItem.ordinal)
                    .limit(1)
                )
                if item is None:
                    return after_import(db, job)
                import_one(db, job, item, restore)
                job.tries = 0
    elif lease.kind == "preview":
        with lease.hold() as (_, job):
            if job.expires_at <= now():
                raise InvalidWorkbook("FILE_EXPIRED")
            path = directory(job.user_id, job.file_ref) / "1.xlsx"
            digest = job.options["digest"]
        try:
            content = path.read_bytes()
        except FileNotFoundError as exc:
            raise InvalidWorkbook("FILE_EXPIRED") from exc
        if sha256(content).hexdigest() != digest:
            raise InvalidWorkbook("INVALID_TEMPLATE")
        rows = read_rows(content)
        with lease.hold() as (db, job):
            preview_rows(db, job, rows)
    else:
        with lease.hold() as (db, job):
            columns = [getattr(Word, k) for k in (*DATA_FIELDS, "ai_fields")]
            rows = (
                db.execute(
                    select(*columns)
                    .where(Word.user_id == job.user_id, Word.deleted_at.is_(None))
                    .order_by(Word.created_at, Word.id)
                )
                .mappings()
                .all()
            )
        files = export_files(rows)
        with lease.hold() as (_, job):
            job.file_ref = save_files(job.user_id, files)
            job.expires_at = now() + timedelta(days=1)
            job.options = {
                "files": [
                    {"ordinal": i, "filename": f"Vast-ABC-{i}.xlsx"}
                    for i in range(1, len(files) + 1)
                ]
            }
            job.counts = {"exported": len(rows)}
            release(job, "succeeded")
