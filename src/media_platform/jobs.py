import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from media_platform.audit import audit
from media_platform.config import Settings
from media_platform.db import Database
from media_platform.errors import AppError
from media_platform.models import Job, JobAttempt, Transfer, WorkerHeartbeat
from media_platform.schedule import allowed
from media_platform.schemas import JobCreate
from media_platform.sequences import ADMISSIBLE


@dataclass(frozen=True)
class Claim:
    id: uuid.UUID
    token: uuid.UUID
    kind: str
    payload: dict[str, Any]


class Queue:
    def __init__(self, db: Database, settings: Settings):
        self.db = db
        self.settings = settings

    async def enqueue(self, data: JobCreate, scope: str, key: str, actor: uuid.UUID | None) -> Job:
        fingerprint = hashlib.sha256(
            json.dumps(data.model_dump(), sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        async with self.db.sessions.begin() as session:
            result = await session.scalar(
                insert(Job)
                .values(
                    kind=data.kind,
                    payload=data.payload.model_dump(),
                    priority=data.priority,
                    max_attempts=data.max_attempts,
                    fingerprint=fingerprint,
                    scope=scope,
                    idempotency_key=key,
                    created_by=actor,
                )
                .on_conflict_do_nothing(constraint="uq_jobs_idempotency")
                .returning(Job.id)
            )
            job = await session.scalar(
                select(Job).where(Job.scope == scope, Job.idempotency_key == key)
            )
            assert job is not None
            if job.fingerprint != fingerprint:
                raise AppError(
                    409,
                    "idempotency_conflict",
                    "This idempotency key belongs to a different request.",
                )
            if result:
                audit(session, "job.queued", actor, job.id, kind=job.kind)
            return job

    async def _end_attempt(
        self, session: AsyncSession, job: Job, outcome: str, code: str | None
    ) -> None:
        await session.execute(
            update(JobAttempt)
            .where(
                JobAttempt.job_id == job.id,
                JobAttempt.lease_token == job.lease_token,
                JobAttempt.outcome == "running",
            )
            .values(outcome=outcome, error_code=code, finished_at=func.clock_timestamp())
        )

    async def _release(
        self, session: AsyncSession, job: Job, code: str, outcome: str, retryable: bool = True
    ) -> None:
        if job.kind in {"http.download", "torrent.download"}:
            # A committed import is authoritative even if its process died before
            # acknowledging the queue. Read without a transfer-row lock to preserve
            # the transfer -> job lock order used by active download transactions.
            completed = await session.scalar(
                select(Transfer.id).where(Transfer.job_id == job.id, Transfer.state == "completed")
            )
            if completed:
                await self._end_attempt(session, job, "succeeded", None)
                finished_at = await session.scalar(select(func.clock_timestamp()))
                job.state, job.error_code = "succeeded", None
                job.result = {"transfer_id": str(completed), "state": "completed"}
                job.finished_at = finished_at
                job.lease_token, job.lease_until, job.worker_id = None, None, None
                audit(session, "job.recovered_completion", target=job.id)
                return
        await self._end_attempt(session, job, outcome, code)
        now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
        job.state = "failed" if not retryable or job.attempts >= job.max_attempts else "queued"
        job.error_code = code
        job.run_after = now + timedelta(seconds=min(60, 2**job.attempts))
        job.finished_at = now if job.state == "failed" else None
        job.lease_token = None
        job.lease_until = None
        job.worker_id = None
        audit(session, f"job.{outcome}", target=job.id, state=job.state, error_code=code)

    async def claim(self, worker_id: uuid.UUID) -> Claim | None:
        async with self.db.sessions.begin() as session:
            # Serialize admission across worker processes, not their actual execution.
            await session.execute(text("SELECT pg_advisory_xact_lock(719001)"))
            # Each expired attempt is accounted for, including an exhausted final attempt.
            expired = (
                await session.scalars(
                    select(Job)
                    .where(Job.state == "running", Job.lease_until <= func.clock_timestamp())
                    .order_by(Job.lease_until)
                    .limit(100)
                    .with_for_update(skip_locked=True)
                )
            ).all()
            for expired_job in expired:
                await self._release(session, expired_job, "lease_expired", "expired")
            await session.flush()
            running = await session.scalar(
                select(func.count())
                .select_from(Job)
                .where(Job.state == "running", Job.kind.in_(["http.download", "torrent.download"]))
            )
            network_allowed = allowed(self.settings.download_operations)
            exclude_downloads = (running or 0) >= self.settings.download_operations.max_concurrent
            conditions = []
            preparing = await session.scalar(
                select(Job.id)
                .where(Job.kind == "playback.prepare", Job.state == "running")
                .limit(1)
            )
            if preparing:
                conditions.append(Job.kind != "playback.prepare")
            if exclude_downloads or not network_allowed:
                conditions.append(Job.kind.not_in(["http.download", "torrent.download"]))
            job = await session.scalar(
                select(Job)
                .where(
                    Job.state == "queued",
                    Job.run_after <= func.clock_timestamp(),
                    Job.attempts < Job.max_attempts,
                    ADMISSIBLE,
                    *conditions,
                )
                .order_by(Job.priority.desc(), Job.created_at, Job.id)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            if job is None:
                return None
            now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
            job.state = "running"
            job.attempts += 1
            job.lease_token = uuid.uuid4()
            job.lease_until = now + timedelta(seconds=self.settings.worker_lease_seconds)
            job.worker_id = worker_id
            job.error_code = None
            number = (
                await session.scalar(
                    select(func.max(JobAttempt.number)).where(JobAttempt.job_id == job.id)
                )
                or 0
            ) + 1
            session.add(JobAttempt(job_id=job.id, number=number, lease_token=job.lease_token))
            audit(session, "job.started", target=job.id, attempt=job.attempts)
            return Claim(job.id, job.lease_token, job.kind, job.payload)

    async def heartbeat(self, claim: Claim) -> bool:
        async with self.db.sessions.begin() as session:
            result = await session.scalar(
                update(Job)
                .where(
                    Job.id == claim.id,
                    Job.state == "running",
                    Job.lease_token == claim.token,
                    Job.lease_until > func.clock_timestamp(),
                )
                .values(
                    lease_until=func.clock_timestamp()
                    + timedelta(seconds=self.settings.worker_lease_seconds)
                )
                .returning(Job.id)
            )
            return result is not None

    async def finish(
        self,
        claim: Claim,
        result: dict[str, Any] | None = None,
        error: str | None = None,
        retryable: bool = True,
    ) -> bool:
        async with self.db.sessions.begin() as session:
            job = await session.scalar(
                select(Job)
                .where(
                    Job.id == claim.id,
                    Job.state == "running",
                    Job.lease_token == claim.token,
                    Job.lease_until > func.clock_timestamp(),
                )
                .with_for_update()
            )
            if job is None:
                return False
            if (
                result
                and result.get("state") == "deferred"
                and claim.kind in {"http.download", "torrent.download"}
            ):
                await self._end_attempt(session, job, "deferred", "schedule_wait")
                now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
                job.state, job.error_code = "queued", "schedule_wait"
                job.attempts = max(0, job.attempts - 1)
                job.run_after = now + timedelta(seconds=5)
                job.lease_token, job.lease_until, job.worker_id = None, None, None
                audit(session, "job.deferred", target=job.id, reason="schedule_wait")
            elif error:
                # Error codes are supplied by trusted handlers, never exception text.
                await self._release(
                    session,
                    job,
                    error,
                    "interrupted" if error == "worker_shutdown" else "failed",
                    retryable,
                )
            else:
                await self._end_attempt(session, job, "succeeded", None)
                finished_at = await session.scalar(select(func.clock_timestamp()))
                job.state = "succeeded"
                job.result = result or {}
                job.finished_at = finished_at
                job.lease_token = None
                job.lease_until = None
                job.worker_id = None
                audit(session, "job.succeeded", target=job.id)
            return True

    async def cancel(self, job_id: uuid.UUID, actor: uuid.UUID) -> Job:
        async with self.db.sessions.begin() as session:
            job = await session.get(Job, job_id, with_for_update=True)
            if job is None:
                raise AppError(404, "not_found", "Job not found.")
            if job.kind in {"http.download", "torrent.download", "torrent.cleanup"}:
                raise AppError(
                    409, "use_download_controls", "Use the profile download controls for this job."
                )
            if job.kind in {"provider.poll", "tracker.reconcile"}:
                raise AppError(409, "use_tracking_controls", "Disable the feed or watch instead.")
            if job.state in {"succeeded", "failed"}:
                raise AppError(409, "job_finished", "The job has already finished.")
            if job.state != "cancelled":
                if job.state == "running":
                    await self._end_attempt(session, job, "cancelled", "cancelled")
                job.state = "cancelled"
                job.lease_token = None
                job.lease_until = None
                job.worker_id = None
                job.finished_at = await session.scalar(select(func.clock_timestamp()))
                audit(session, "job.cancelled", actor, job.id)
            return job

    async def worker_seen(self, worker_id: uuid.UUID, stopped: bool = False) -> None:
        async with self.db.sessions.begin() as session:
            await session.execute(
                insert(WorkerHeartbeat)
                .values(
                    id=worker_id,
                    seen_at=func.clock_timestamp(),
                    stopped_at=func.clock_timestamp() if stopped else None,
                )
                .on_conflict_do_update(
                    index_elements=[WorkerHeartbeat.id],
                    set_={
                        "seen_at": func.clock_timestamp(),
                        "stopped_at": func.clock_timestamp() if stopped else None,
                    },
                )
            )
