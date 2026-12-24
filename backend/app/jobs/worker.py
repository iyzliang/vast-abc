"""运行 python -m app.jobs.worker。Excel 和 AI 各有独立领取循环。"""

import logging
import signal
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta
from threading import Event, Thread
from time import monotonic
from uuid import uuid4

from sqlalchemy import and_, case, delete, or_, select, update

from app.common import now
from app.db import SessionLocal
from app.models import AuthSession, Operation, User

from .ai import complete
from .excel import InvalidWorkbook
from .files import remove_files
from .models import AICache, Job, JobItem
from .queue import release
from .transfer import transfer

logger = logging.getLogger(__name__)
LEASE_TIME = timedelta(minutes=2)


class LeaseLost(Exception):
    """账号已清理或本任务已被其他 Worker 接管。"""


@dataclass(frozen=True)
class Lease:
    job_id: int
    user_id: int
    kind: str
    owner: str

    @contextmanager
    def hold(self):
        # 和 API 采用相同的用户、任务、词条加锁顺序，仅在短事务内持锁。
        with SessionLocal.begin() as db:
            user = db.get(User, self.user_id, with_for_update=True)
            if not user or user.state != ("clearing" if self.kind == "clear" else "active"):
                raise LeaseLost
            job = db.scalar(
                select(Job)
                .where(
                    Job.id == self.job_id,
                    Job.user_id == self.user_id,
                    Job.lease_owner == self.owner,
                    Job.state == "running",
                    Job.lease_until > now(),
                )
                .with_for_update()
            )
            if job is None:
                raise LeaseLost
            job.lease_until = now() + LEASE_TIME
            yield db, job


def claim(ai_only: bool | None = None) -> Lease | None:
    moment = now()
    query = select(Job).where(
        or_(
            and_(Job.state == "queued", Job.run_after <= moment),
            and_(Job.state == "running", Job.lease_until <= moment),
        )
    )
    if ai_only is not None:
        query = query.where(Job.kind == "ai" if ai_only else Job.kind != "ai")
    priority = case((Job.kind == "clear", 0), (Job.options["manual"].as_boolean(), 1), else_=2)
    with SessionLocal.begin() as db:
        job = db.scalar(
            query.order_by(priority, Job.run_after, Job.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if job is None:
            return None
        job.state, job.lease_owner, job.lease_until = "running", uuid4().hex, moment + LEASE_TIME
        job.tries += 1
        return Lease(job.id, job.user_id, job.kind, job.lease_owner)


def cleanup() -> None:
    with SessionLocal.begin() as db:
        moment = now()
        expired = db.scalars(
            select(Job)
            .where(Job.file_ref.is_not(None), Job.expires_at <= moment)
            .with_for_update(skip_locked=True)
        )
        for job in expired:
            remove_files(job.user_id, job.file_ref)
            # 到期清文件不能顺延七天的行快照保留期。
            db.execute(
                update(Job).where(Job.id == job.id).values(file_ref=None, updated_at=Job.updated_at)
            )
        inactive = select(Job.id).where(
            Job.state.not_in(("queued", "running")), Job.updated_at < moment - timedelta(days=7)
        )
        db.execute(delete(JobItem).where(JobItem.job_id.in_(inactive)))
        db.execute(
            delete(AICache).where(AICache.generated_at.is_(None), AICache.lease_until <= moment)
        )
        db.execute(delete(Operation).where(Operation.expires_at <= moment))
        db.execute(delete(AuthSession).where(AuthSession.expires_at <= moment))


def run_once(ai_only: bool | None = None) -> bool:
    lease = claim(ai_only)
    if lease is None:
        return False
    try:
        if lease.kind == "clear":
            from app.accounts import clear_learning

            with lease.hold() as (db, job):
                clear_learning(db, job.user_id)
                release(job, "succeeded")
        elif lease.kind == "ai":
            complete(lease)
        else:
            transfer(lease)
    except LeaseLost:
        pass
    except InvalidWorkbook as exc:
        with lease.hold() as (_, job):
            release(job, "failed", str(exc))
    except Exception as exc:  # noqa: BLE001
        # 不把表格、响应或密钥带入后台日志。
        logger.error("job=%s error=%s", lease.job_id, type(exc).__name__)
        with lease.hold() as (_, job):
            if job.tries >= 3 and job.kind != "clear":
                release(job, "failed", "WORKER_ERROR")
            else:
                release(job, "queued", delay=min(job.tries * 5, 60))
    return True


def loop(stop: Event, ai_only: bool) -> None:
    maintenance = 0
    while not stop.is_set():
        try:
            if not ai_only and monotonic() >= maintenance:
                maintenance = monotonic() + 60
                cleanup()
            if not run_once(ai_only):
                stop.wait(0.5)
        except Exception as exc:  # noqa: BLE001
            logger.error("Worker error=%s", type(exc).__name__)
            stop.wait(3)


def main() -> None:
    stop = Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    ai = Thread(target=loop, args=(stop, True))
    ai.start()
    loop(stop, False)
    ai.join()


if __name__ == "__main__":
    main()
