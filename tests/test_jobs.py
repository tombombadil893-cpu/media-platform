import asyncio
import os
import sys
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import func, select, update

from media_platform.errors import AppError
from media_platform.jobs import Queue
from media_platform.models import Job, JobAttempt
from media_platform.schemas import JobCreate, PingPayload
from media_platform.worker import Worker


async def expire(db, job_id):
    async with db.sessions.begin() as session:
        await session.execute(
            update(Job)
            .where(Job.id == job_id)
            .values(lease_until=func.clock_timestamp() - timedelta(seconds=1))
        )


async def due(db, job_id):
    async with db.sessions.begin() as session:
        await session.execute(
            update(Job).where(Job.id == job_id).values(run_after=func.clock_timestamp())
        )


async def state(db, job_id):
    async with db.sessions() as session:
        return await session.get(Job, job_id)


async def wait_state(db, job_id, desired, timeout=15):
    async with asyncio.timeout(timeout):
        while True:
            job = await state(db, job_id)
            if job.state == desired:
                return job
            await asyncio.sleep(0.05)


async def test_concurrent_enqueue_and_claim(db, settings):
    queue = Queue(db, settings)
    requests = await asyncio.gather(
        *(queue.enqueue(JobCreate(), "test", "one", None) for _ in range(8))
    )
    assert len({j.id for j in requests}) == 1
    await queue.enqueue(JobCreate(), "test", "two", None)
    claims = await asyncio.gather(*(queue.claim(uuid.uuid4()) for _ in range(8)))
    assert len([c for c in claims if c]) == 2
    assert len({c.id for c in claims if c}) == 2


async def test_lease_recovery_fences_old_attempt(db, settings):
    queue = Queue(db, settings)
    job = await queue.enqueue(JobCreate(), "test", "recover", None)
    old = await queue.claim(uuid.uuid4())
    await expire(db, job.id)
    assert not await queue.heartbeat(old)
    assert not await queue.finish(old, result={"stale": True})
    assert await queue.claim(uuid.uuid4()) is None  # recovery schedules backoff
    await due(db, job.id)
    new = await queue.claim(uuid.uuid4())
    assert new.id == old.id and new.token != old.token
    assert not await queue.finish(old, result={"stale": True})
    assert await queue.finish(new, result={"status": "ok"})
    result = await state(db, job.id)
    assert result.state == "succeeded" and result.attempts == 2
    async with db.sessions() as session:
        attempts = (await session.scalars(select(JobAttempt).order_by(JobAttempt.number))).all()
    assert [a.outcome for a in attempts] == ["expired", "succeeded"]


async def test_final_expired_attempt_is_failed(db, settings):
    queue = Queue(db, settings)
    job = await queue.enqueue(JobCreate(max_attempts=1), "test", "exhaust", None)
    await queue.claim(uuid.uuid4())
    await expire(db, job.id)
    assert await queue.claim(uuid.uuid4()) is None
    result = await state(db, job.id)
    assert result.state == "failed" and result.error_code == "lease_expired"
    assert result.finished_at and result.lease_token is None


async def test_retry_budget_and_priority(db, settings):
    queue = Queue(db, settings)
    low = await queue.enqueue(JobCreate(), "test", "low", None)
    high = await queue.enqueue(JobCreate(priority=10, max_attempts=2), "test", "high", None)
    first = await queue.claim(uuid.uuid4())
    assert first.id == high.id
    assert await queue.finish(first, error="synthetic_failure")
    assert (await state(db, high.id)).state == "queued"
    other = await queue.claim(uuid.uuid4())
    assert other.id == low.id
    await queue.finish(other)
    await due(db, high.id)
    retry = await queue.claim(uuid.uuid4())
    await queue.finish(retry, error="synthetic_failure")
    assert (await state(db, high.id)).state == "failed"


async def test_cancellation_fences_running_worker(app, db, settings):
    from pydantic import SecretStr

    from media_platform.schemas import UserCreate

    admin = await app.state.security.create_user(
        UserCreate(username="admin", password=SecretStr("test-password-42"), role="admin")
    )
    queue = Queue(db, settings)
    job = await queue.enqueue(
        JobCreate(payload=PingPayload(delay_seconds=10)), "test", "cancel", admin.id
    )
    claim = await queue.claim(uuid.uuid4())
    worker = Worker(db, settings)
    running = asyncio.create_task(worker.execute(claim))
    await queue.cancel(job.id, admin.id)
    await asyncio.wait_for(running, 3)
    assert not await queue.finish(claim)
    assert (await state(db, job.id)).state == "cancelled"


async def test_worker_shutdown_requeues_and_unknown_kind_exhausts(db, settings):
    queue = Queue(db, settings)
    job = await queue.enqueue(
        JobCreate(payload=PingPayload(delay_seconds=10)), "test", "shutdown", None
    )
    worker = Worker(db, settings)
    running = asyncio.create_task(worker.run())
    await wait_state(db, job.id, "running")
    worker.stop.set()
    await asyncio.wait_for(running, 3)
    result = await state(db, job.id)
    assert result.state == "queued" and result.error_code == "worker_shutdown"
    async with db.sessions.begin() as session:
        await session.execute(
            update(Job)
            .where(Job.id == job.id)
            .values(kind="unknown", max_attempts=2, run_after=func.clock_timestamp())
        )
    await Worker(db, settings).run(once=True)
    result = await state(db, job.id)
    assert result.state == "failed" and result.error_code == "invalid_job"


async def test_real_process_kill_and_restart(db, settings):
    queue = Queue(db, settings)
    job = await queue.enqueue(
        JobCreate(payload=PingPayload(delay_seconds=4)), "test", "process-kill", None
    )
    env = {
        **os.environ,
        "MEDIA_WORKER_LEASE_SECONDS": "3",
        "MEDIA_WORKER_POLL_SECONDS": "0.05",
        "MEDIA_WORKER_CONCURRENCY": "1",
    }
    python = sys.executable
    script = "from media_platform.cli import app; app()"
    processes = []
    try:
        first = await asyncio.create_subprocess_exec(
            python,
            "-c",
            script,
            "worker",
            env=env,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        processes.append(first)
        await wait_state(db, job.id, "running")
        first.kill()
        await first.wait()
        second = await asyncio.create_subprocess_exec(
            python,
            "-c",
            script,
            "worker",
            env=env,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        processes.append(second)
        recovered = await wait_state(db, job.id, "succeeded", timeout=20)
        assert recovered.attempts == 2 and recovered.result == {"status": "ok"}
    finally:
        for process in processes:
            if process.returncode is None:
                process.terminate()
                try:
                    await asyncio.wait_for(process.wait(), 5)
                except TimeoutError:
                    process.kill()
                    await process.wait()


async def test_idempotency_conflict(db, settings):
    queue = Queue(db, settings)
    await queue.enqueue(JobCreate(), "test", "same", None)
    with pytest.raises(AppError) as exc:
        await queue.enqueue(JobCreate(priority=1), "test", "same", None)
    assert exc.value.code == "idempotency_conflict"
