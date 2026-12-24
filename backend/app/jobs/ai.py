"""以单词为结算单位，外部调用前后分属两个事务。"""

from datetime import timedelta
from decimal import Decimal

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.common import now, today
from app.models import Word

from .models import AIAccess, AICache, AICall, AIDaily, AIMonth, Job, JobItem
from .provider import Provider
from .queue import finish, needs_ai, record, release

PRICE_UNIT = Decimal("0.00000001")


def target(db: Session, item: JobItem) -> Word | None:
    if item.word_id is None:
        return None
    word = db.scalar(
        select(Word)
        .where(
            Word.user_id == item.user_id,
            Word.id == item.word_id,
            Word.deleted_at.is_(None),
            Word.spelling == item.input["spelling"],
        )
        .with_for_update(of=Word)
    )
    if word and word.progress.epoch == item.input["epoch"]:
        return word
    return None


def fill(word: Word, result: dict) -> bool:
    """回写时只合并仍空缺的字段，绝不把新译文配给用户的旧例句。"""
    updates = {}
    if not word.ipa and result["ipa"]:
        updates["ipa"] = result["ipa"]
    if not word.example_en and not word.example_zh and result["example_en"]:
        updates["example_en"] = result["example_en"]
        updates["example_zh"] = result["example_zh"]
    senses = result["senses"]
    if not word.senses:
        updates["senses"] = senses
    elif [s["zh"] for s in word.senses] == [s["zh"] for s in senses]:
        merged = [
            {**old, "pos": old.get("pos") or new.get("pos")}
            for old, new in zip(word.senses, senses, strict=True)
        ]
        if merged != word.senses:
            updates["senses"] = merged
    if not updates:
        return False
    for name, value in updates.items():
        setattr(word, name, value)
    word.ai_fields = sorted(set(word.ai_fields).union(updates))
    word.version += 1
    return True


def deliver(job: Job, item: JobItem, word: Word | None, payload: dict, hit: bool) -> None:
    if item.word_id is None:
        result = {**payload, "spelling": item.input["spelling"]}
        record(job, item, "completed", candidate=result, cache_hit=hit)
    elif not word:
        record(job, item, "skipped", "ITEM_STALE")
    elif fill(word, payload):
        record(job, item, "completed", cache_hit=hit)
    else:
        record(job, item, "skipped", "NO_MISSING")


def reserve(db: Session, item: JobItem, limit: int) -> bool:
    if item.quota_state == "reserved":
        return True
    usage_on = today()
    day = db.get(AIDaily, (item.user_id, usage_on), with_for_update=True)
    if day is None:
        day = AIDaily(user_id=item.user_id, usage_on=usage_on, used=0, reserved=0)
        db.add(day)
    if day.used + day.reserved >= limit:
        return False
    day.reserved += 1
    item.usage_on, item.quota_state = usage_on, "reserved"
    return True


def settle(db: Session, item: JobItem, charge: bool = False) -> None:
    if item.quota_state == "reserved":
        day = db.get(AIDaily, (item.user_id, item.usage_on), with_for_update=True)
        day.reserved -= 1
        day.used += int(charge)
        item.quota_state = "used" if charge else "released"


def abandon(db: Session, item: JobItem, provider: Provider) -> None:
    """只撤回本项自己的生成租约，其他等待者可立即接手。"""
    owner = (item.output or {}).get("owner")
    if owner:
        db.execute(
            delete(AICache).where(
                AICache.cache_key == provider.key,
                AICache.lease_owner == owner,
                AICache.generated_at.is_(None),
            )
        )
    settle(db, item)


def defer_or_finish(db: Session, job: Job, delay: int = 0) -> None:
    # 每次只领取一个词，批量任务间允许优先处理手动预览。
    job.tries = 0
    queued = db.scalar(
        select(JobItem.id)
        .where(JobItem.user_id == job.user_id, JobItem.job_id == job.id, JobItem.state == "queued")
        .limit(1)
    )
    if queued:
        release(job, "queued", delay=delay)
    else:
        finish(job)


def last_call(db: Session, item: JobItem) -> AICall:
    return db.scalar(
        select(AICall).where(
            AICall.user_id == item.user_id,
            AICall.job_item_id == item.id,
            AICall.attempt_no == item.tries,
        )
    )


def prepare(db: Session, job: Job, item: JobItem, provider: Provider) -> int:
    """返回正数为已预占准备调用，0 为已处理，负数为等待同词。"""
    access = db.get(AIAccess, job.user_id)
    if item.state == "running":
        # 中断时无法确认供应商是否收费，保留待核对费用，不自动再次请求。
        call = last_call(db, item)
        call.state, call.error_code = "unknown", "AI_TIMEOUT"
        abandon(db, item, provider)
        record(job, item, "failed", "AI_TIMEOUT")
        return 0
    if not access or not access.enabled:
        abandon(db, item, provider)
        record(job, item, "skipped", "AI_NOT_ALLOWED")
        return 0
    word = target(db, item)
    if item.word_id is not None and not word:
        abandon(db, item, provider)
        record(job, item, "skipped", "ITEM_STALE")
        return 0
    if word and not needs_ai(
        {
            "ipa": word.ipa,
            "senses": word.senses,
            "example_en": word.example_en,
            "example_zh": word.example_zh,
        }
    ):
        abandon(db, item, provider)
        record(job, item, "skipped", "NO_MISSING")
        return 0

    db.execute(
        insert(AICache)
        .values(
            cache_key=provider.key,
            model=provider.model,
            prompt_version=provider.prompt_version,
            schema_version=provider.schema_version,
        )
        .on_conflict_do_nothing()
    )
    cache = db.get(AICache, provider.key, with_for_update=True)
    if cache is None:  # 上个生成者恰好撤回了占位行。
        return -1
    if cache.payload:
        settle(db, item)
        deliver(job, item, word, cache.payload, True)
        return 0
    if (
        cache.lease_until
        and cache.lease_until > now()
        and cache.lease_owner != (item.output or {}).get("owner")
    ):
        return -1
    error = None
    billing_day = today()
    if not provider.enabled():
        error = "AI_UNAVAILABLE"
    else:
        month = billing_day.replace(day=1)
        db.execute(insert(AIMonth).values(month=month).on_conflict_do_nothing())
        costs = db.get(AIMonth, month, with_for_update=True)
        estimate = provider.estimate().quantize(PRICE_UNIT)
        if costs.cost + estimate > provider.rates.budget or costs.cost >= provider.rates.budget:
            error = "AI_BUDGET_LIMIT"
        elif not reserve(db, item, access.daily_limit):
            error = "AI_QUOTA_EXHAUSTED"
    if error:
        settle(db, item)
        db.delete(cache)
        record(job, item, "failed", error)
        return 0

    costs.cost += estimate
    costs.pending += 1
    item.tries += 1
    item.state = "running"
    item.output = {**(item.output or {}), "owner": job.lease_owner}
    job.lease_until = max(job.lease_until, now() + timedelta(seconds=2 * provider.timeout + 10))
    cache.lease_owner, cache.lease_until = job.lease_owner, job.lease_until
    db.add(
        AICall(
            user_id=job.user_id,
            job_item_id=item.id,
            attempt_no=item.tries,
            usage_on=billing_day,
            model=provider.model,
            state="pending",
        )
    )
    return item.id


def bill(
    db: Session, item: JobItem, provider: Provider, usage: tuple | None, error: str | None
) -> None:
    call = last_call(db, item)
    call.state, call.error_code = ("failed" if error else "succeeded"), error
    if usage:
        call.input_tokens, call.output_tokens, call.cache_hit_tokens = usage
        call.estimated_cost = provider.rates.price(usage).quantize(PRICE_UNIT)
        costs = db.get(AIMonth, call.usage_on.replace(day=1), with_for_update=True)
        costs.pending -= 1
        costs.cost += call.estimated_cost - provider.estimate().quantize(PRICE_UNIT)


def complete(lease) -> None:
    with lease.hold() as (db, job):
        item = db.scalar(
            select(JobItem)
            .where(
                JobItem.user_id == job.user_id,
                JobItem.job_id == job.id,
                JobItem.state.in_(("queued", "running")),
            )
            .order_by(JobItem.ordinal)
            .limit(1)
        )
        if item is None:
            return finish(job)
        provider = Provider(item.input["spelling"])
        item_id = prepare(db, job, item, provider)
        if item_id <= 0:
            return defer_or_finish(db, job, int(item_id < 0))

    payload, usage, error = provider.generate()

    with lease.hold() as (db, job):
        item = db.scalar(
            select(JobItem).where(
                JobItem.user_id == job.user_id, JobItem.job_id == job.id, JobItem.id == item_id
            )
        )
        access = db.get(AIAccess, job.user_id)
        if not access or not access.enabled:
            bill(db, item, provider, usage, error)
            abandon(db, item, provider)
            record(job, item, "skipped", "AI_NOT_ALLOWED")
            return defer_or_finish(db, job)

        word = target(db, item)
        cache = db.get(AICache, provider.key, with_for_update=True)
        bill(db, item, provider, usage, error)
        if not cache or cache.lease_owner != lease.owner:
            settle(db, item)
            record(job, item, "failed", "AI_TIMEOUT")
            return defer_or_finish(db, job)

        attempt = item.tries - item.output.get("retry_start", 0)
        retry_invalid = error == "AI_INVALID_RESULT" and not item.output.get("invalid")
        if attempt < 3 and (error == "AI_TRANSIENT" or retry_invalid):
            if retry_invalid:
                item.output = {**item.output, "invalid": True}
            item.state = "queued"
            return defer_or_finish(db, job, delay=2**attempt)

        cache.lease_owner = cache.lease_until = None
        settle(db, item, charge=payload is not None)
        if payload:
            cache.payload, cache.generated_at = payload, now()
            deliver(job, item, word, payload, False)
        else:
            db.delete(cache)
            record(job, item, "failed", "AI_UNAVAILABLE" if error == "AI_TRANSIENT" else error)
        defer_or_finish(db, job)
