import asyncio
import contextlib
import json
import logging
import os
import signal
import sys
import uuid
from typing import Any

from pydantic import ValidationError

from media_platform.config import Settings
from media_platform.db import Database
from media_platform.download_notices import collect as collect_download_notices
from media_platform.jobs import Claim, Queue
from media_platform.schemas import PingPayload
from media_platform.storage import DownloadError

logger = logging.getLogger(__name__)


async def dispatch(claim: Claim, settings: Settings | None = None) -> dict[str, Any]:
    if claim.kind == "anime.reconcile":
        from media_platform.anime_library import AnimeLibrary

        if settings is None:
            raise ValueError("Anime settings required")
        db = Database(settings)
        try:
            return await AnimeLibrary(db, settings).reconcile(
                uuid.UUID(claim.payload["strategy_id"]), claim
            )
        finally:
            await db.close()
    if claim.kind == "torrent.cleanup":
        from media_platform.torrents import Torrents

        if settings is None:
            raise ValueError("Torrent settings required")
        db = Database(settings)
        try:
            return await Torrents(db, settings).recover_cleanup(
                uuid.UUID(claim.payload["transfer_id"])
            )
        finally:
            await db.close()
    if claim.kind == "tracker.reconcile":
        from media_platform.tracking import Tracking

        if settings is None:
            raise ValueError("Tracking settings required")
        db = Database(settings)
        try:
            return await Tracking(db, settings).reconcile(
                uuid.UUID(claim.payload["watch_id"]), claim
            )
        finally:
            await db.close()
    if claim.kind in {
        "http.download",
        "torrent.download",
        "provider.poll",
        "library.scan",
        "playback.prepare",
    }:
        if settings is None:
            raise ValueError("Download settings required")
        provider = claim.kind == "provider.poll"
        scanning = claim.kind == "library.scan"
        preparing = claim.kind == "playback.prepare"
        runner = (
            "media_platform.playback"
            if preparing
            else "media_platform.provider_runner"
            if provider
            else (
                "media_platform.operations"
                if scanning
                else "media_platform.torrent_runner"
                if claim.kind == "torrent.download"
                else "media_platform.transfer_runner"
            )
        )
        object_id = (
            claim.id
            if preparing
            else uuid.UUID(
                claim.payload["feed_id" if provider else "scan_id" if scanning else "transfer_id"]
            )
        )
        env = dict(os.environ)
        for key, value in settings.model_dump(mode="json").items():
            if key == "database_url":
                value = settings.database_url.get_secret_value()
            env["MEDIA_" + key.upper()] = value if isinstance(value, str) else json.dumps(value)
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            runner,
            str(os.getpid()),
            str(object_id),
            str(claim.id),
            str(claim.token),
            *([str(int(claim.payload["version"]))] if provider else []),
            env=env,
            start_new_session=True,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            output, _ = await process.communicate()
            if not output or len(output) > 8192:
                raise DownloadError("download_process_interrupted", True)
            response = json.loads(output)
            if process.returncode != 0:
                raise DownloadError(
                    response.get("error", "download_failed"), response.get("retryable", False)
                )
            return dict(response["result"])
        finally:
            if process.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
            await process.wait()
    if claim.kind != "maintenance.ping":
        raise ValueError("Unsupported job kind")
    payload = PingPayload.model_validate(claim.payload)
    await asyncio.sleep(payload.delay_seconds)
    return {"status": "ok"}


class Worker:
    def __init__(self, db: Database, settings: Settings):
        self.db = db
        self.settings = settings
        self.queue = Queue(db, settings)
        self.id = uuid.uuid4()
        self.stop = asyncio.Event()

    async def execute(self, claim: Claim) -> None:
        task = asyncio.create_task(dispatch(claim, self.settings))
        stopping = asyncio.create_task(self.stop.wait())
        lease_lost = asyncio.Event()

        async def renew() -> None:
            try:
                while True:
                    await asyncio.sleep(self.settings.worker_lease_seconds / 3)
                    if not await self.queue.heartbeat(claim):
                        lease_lost.set()
                        task.cancel()
                        return
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.warning("job_lease_unavailable", extra={"job_id": str(claim.id)})
                lease_lost.set()
                task.cancel()

        renewing = asyncio.create_task(renew())
        try:
            done, _ = await asyncio.wait({task, stopping}, return_when=asyncio.FIRST_COMPLETED)
            if stopping in done and not task.done():
                finished, _ = await asyncio.wait(
                    {task}, timeout=self.settings.worker_shutdown_seconds
                )
                if not finished:
                    task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await task
                    await self.queue.finish(claim, error="worker_shutdown")
                    return
            if lease_lost.is_set():
                return
            try:
                result = await task
            except ValidationError, ValueError:
                await self.queue.finish(claim, error="invalid_job")
            except DownloadError as error:
                await self.queue.finish(claim, error=error.code, retryable=error.retryable)
            except Exception:
                logger.error("job_handler_failed", extra={"job_id": str(claim.id)})
                await self.queue.finish(claim, error="handler_failed")
            else:
                await self.queue.finish(claim, result=result)
        finally:
            for pending in (task, stopping, renewing):
                if not pending.done():
                    pending.cancel()
            await asyncio.gather(task, stopping, renewing, return_exceptions=True)

    async def slot(self, once: bool) -> None:
        while not self.stop.is_set():
            try:
                claim = await self.queue.claim(self.id)
                if claim:
                    await self.execute(claim)
                    await collect_download_notices(self.db)
                if once:
                    return
                if claim:
                    continue
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.error("worker_iteration_failed")
                if once:
                    raise RuntimeError("Worker could not process a job") from None
            try:
                await asyncio.wait_for(self.stop.wait(), self.settings.worker_poll_seconds)
            except TimeoutError:
                pass

    async def run(self, once: bool = False) -> None:
        from media_platform.torrents import Torrents
        from media_platform.tracking import Tracking

        if not await self.db.ready():
            raise RuntimeError("Database migrations are required")
        await self.queue.worker_seen(self.id)
        tracking = Tracking(self.db, self.settings)
        from media_platform.anime_library import AnimeLibrary

        anime = AnimeLibrary(self.db, self.settings)
        await anime.schedule()
        await tracking.schedule()
        await collect_download_notices(self.db)
        await Torrents(self.db, self.settings).schedule_cleanup()

        async def pulse() -> None:
            while not self.stop.is_set():
                try:
                    await asyncio.wait_for(self.stop.wait(), 5)
                except TimeoutError:
                    try:
                        await self.queue.worker_seen(self.id)
                        await tracking.schedule()
                        await anime.schedule()
                        await collect_download_notices(self.db)
                        await Torrents(self.db, self.settings).schedule_cleanup()
                    except Exception:
                        logger.warning("worker_heartbeat_unavailable")

        heartbeat = asyncio.create_task(pulse())
        logger.info("worker_started", extra={"worker_id": str(self.id)})
        try:
            await asyncio.gather(
                *(self.slot(once) for _ in range(1 if once else self.settings.worker_concurrency))
            )
        finally:
            heartbeat.cancel()
            await asyncio.gather(heartbeat, return_exceptions=True)
            with contextlib.suppress(Exception):
                await self.queue.worker_seen(self.id, stopped=True)
            logger.info("worker_stopped", extra={"worker_id": str(self.id)})


async def run_worker(settings: Settings, once: bool = False) -> None:
    db = Database(settings)
    worker = Worker(db, settings)
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, worker.stop.set)
    try:
        await worker.run(once)
    finally:
        await db.close()
