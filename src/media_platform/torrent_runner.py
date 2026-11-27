"""Torrent orchestration around the existing verified import journal."""

import asyncio
import contextlib
import json
import os
import sys
import time
import uuid
from typing import Any

from sqlalchemy import func, select

from media_platform.audit import audit
from media_platform.child_exec import parent_death
from media_platform.config import load_settings
from media_platform.db import Database
from media_platform.jobs import Claim
from media_platform.media_verify import verify
from media_platform.models import (
    DownloadPlan,
    LibraryAsset,
    ReleaseCandidate,
    StorageRoot,
    TorrentResource,
    TorrentTask,
    Transfer,
)
from media_platform.planning_schemas import ReleaseInput
from media_platform.schedule import Deferred, allowed
from media_platform.storage import DownloadError, file_lock, hash_file, open_file
from media_platform.torrent_engine import Engine
from media_platform.torrent_storage import atomic_write, check_files, data_name, directory
from media_platform.torrent_tracker import announce
from media_platform.torrents import Torrents
from media_platform.transfer_runner import Runner


class TorrentRunner(Runner):
    async def _run(self, transfer_id: uuid.UUID, claim: Claim) -> dict[str, Any]:
        service, torrents = self.downloads, Torrents(self.db, self.settings)
        async with self.db.sessions.begin() as session:
            row = await service.checked(session, transfer_id, claim)
            stage = await session.get(StorageRoot, row.staging_root_id)
            library = await session.get(StorageRoot, row.library_root_id)
            task = await session.get(TorrentTask, row.id)
            plan = await session.get(DownloadPlan, row.plan_id)
            resource = await session.get(TorrentResource, row.torrent_resource_id)
            assert stage and library and task and plan and resource
            candidate = await session.get(ReleaseCandidate, plan.candidate_id)
            assert candidate
            release = ReleaseInput.model_validate(candidate.payload)
        with service.storage.root(stage) as stage_fd, service.storage.root(library) as library_fd:
            with file_lock(stage_fd, f"lock-{row.id}"):
                while True:
                    lock_id = (
                        f"torrent-{task.info_hash}-{task.file_index}"
                        if release.verification_mode == "torrent_probe"
                        else row.sha256
                    )
                    content_lock = file_lock(library_fd, f"lock-{lock_id}")
                    try:
                        content_lock.__enter__()
                        break
                    except DownloadError as error:
                        if error.code != "transfer_busy":
                            raise
                        await service.checkpoint(row.id, claim)
                        await asyncio.sleep(0.25)
                try:
                    current = await service.checkpoint(row.id, claim)
                    if current.state == "completed":
                        self.cleanup(stage_fd, library_fd, current)
                        await torrents.cleanup(row.id)
                        return {"transfer_id": str(row.id), "state": "completed"}
                    async with self.db.sessions() as session:
                        asset = await session.scalar(
                            select(LibraryAsset).where(LibraryAsset.sha256 == row.sha256)
                        )
                    if asset:
                        if asset.root_id != library.id:
                            raise DownloadError("asset_storage_changed")
                        fd = open_file(library_fd, asset.relative_name)
                        try:
                            report = await verify(
                                fd,
                                release,
                                plan.snapshot["selected"],
                                plan.snapshot["policy"],
                                self.settings,
                                torrent_sha256=row.sha256,
                            )
                        finally:
                            os.close(fd)
                        await self.stopped(row, claim, 0, 0)
                        await self.complete(row, claim, asset.relative_name, report)
                    else:
                        with directory(stage_fd, task, create=True) as task_fd:
                            engine = await self.acquire(
                                row, task, claim, task_fd, stage, library, resource
                            )
                            imported = False
                            try:
                                fd = open_file(task_fd, data_name(task.file_index))
                                try:
                                    report = await verify(
                                        fd,
                                        release,
                                        plan.snapshot["selected"],
                                        plan.snapshot["policy"],
                                        self.settings,
                                        torrent_sha256=row.sha256,
                                    )
                                    await service.checkpoint(row.id, claim)
                                    await self.event("verified")
                                    if release.verification_mode == "torrent_probe":
                                        while True:
                                            final_lock = file_lock(library_fd, f"lock-{row.sha256}")
                                            try:
                                                final_lock.__enter__()
                                                break
                                            except DownloadError as error:
                                                if error.code != "transfer_busy":
                                                    raise
                                                await service.checkpoint(row.id, claim)
                                                await asyncio.sleep(0.25)
                                        try:
                                            await self.publish(row, claim, fd, library_fd, report)
                                        finally:
                                            final_lock.__exit__(None, None, None)
                                    else:
                                        await self.publish(row, claim, fd, library_fd, report)
                                    imported = True
                                finally:
                                    os.close(fd)
                            finally:
                                if engine:
                                    engine.close(imported=imported)
                    # The native handle/session is already stopped. Successful verification and
                    # the committed import now authorize owned metadata/partial cleanup.
                    self.cleanup(stage_fd, library_fd, row)
                    await torrents.cleanup(row.id)
                    return {"transfer_id": str(row.id), "state": "completed"}
                finally:
                    content_lock.__exit__(None, None, None)

    async def stopped(self, row: Transfer, claim: Claim, resumed: int, failures: int) -> None:
        assert row.sha256
        async with self.db.sessions.begin() as session:
            current = await self.downloads.checked(session, row.id, claim)
            if current.sha256 is not None and current.sha256 != row.sha256:
                raise DownloadError("completed_torrent_file_changed")
            current.sha256 = row.sha256
            task = await session.get(TorrentTask, row.id)
            assert task
            task.network_complete = True
            task.stopped_at = (await session.execute(select(func.clock_timestamp()))).scalar_one()
            task.resumed_bytes = max(task.resumed_bytes, resumed)
            task.hash_failures += failures
            current.state, current.bytes_downloaded, current.bytes_per_second = (
                "verifying",
                row.size_bytes,
                0,
            )
            audit(session, "torrent.stopped_for_verification", row.actor_id, row.id)
        await self.event("torrent_stopped")

    async def acquire(
        self,
        row: Transfer,
        task: TorrentTask,
        claim: Claim,
        fd: int,
        stage: StorageRoot,
        library: StorageRoot,
        resource: TorrentResource,
    ) -> Engine | None:
        # A complete expected file is checked before constructing a network-capable session.
        # This also handles a crash between libtorrent completion and the durable stop marker.
        try:
            partial = open_file(fd, data_name(task.file_index))
        except FileNotFoundError:
            complete = False
        else:
            try:
                complete = (
                    os.fstat(partial).st_size == row.size_bytes and hash_file(partial) == row.sha256
                )
            finally:
                os.close(partial)
        if task.network_complete or complete:
            if not complete:
                raise DownloadError("completed_torrent_file_changed")
            assert row.sha256
            atomic_write(fd, "finished", row.sha256.encode("ascii"))
            await self.stopped(row, claim, row.size_bytes, 0)
            return None
        torrents = Torrents(self.db, self.settings)
        meta, private = torrents.read(stage, resource)
        peers, trackers = torrents.routes(meta, private)
        atomic_write(fd, "metadata", meta.raw)
        if private.get("https_seed"):
            from media_platform.torrent_seed import acquire_seed

            await acquire_seed(
                self,
                row,
                task,
                claim,
                fd,
                stage,
                library,
                meta,
                private["https_seed"],
                resource.expires_at,
            )
            return None
        if resource.expires_at.timestamp() <= time.time():
            raise DownloadError("resource_expired")
        if not allowed(self.settings.download_operations):
            raise Deferred()
        engine = Engine(fd, task, meta, self.settings)
        engine.add_peers(peers)
        engine.start()
        started, last_progress, previous = time.monotonic(), time.monotonic(), -1
        due = {url: 0.0 for url in trackers}
        announced: set[str] = set()
        progress: dict[str, int] = {}
        try:
            while not engine.finished.is_set():
                if engine.deferred.is_set():
                    raise Deferred()
                progress = engine.snapshot()
                now = time.monotonic()
                if now - started >= self.settings.torrent_attempt_timeout:
                    raise DownloadError("torrent_attempt_timeout", True)
                if progress["bytes"] != previous:
                    previous, last_progress = progress["bytes"], now
                if (
                    engine.ready.is_set()
                    and now - last_progress >= self.settings.torrent_stall_timeout
                ):
                    raise DownloadError("torrent_stalled", True)
                with self.downloads.storage.root(stage), self.downloads.storage.root(library):
                    pass
                check_files(fd, task)
                await self.downloads.checkpoint(
                    row.id,
                    claim,
                    state="downloading",
                    bytes_downloaded=min(row.size_bytes, progress["bytes"]),
                    bytes_per_second=progress["speed"],
                    error_code=None,
                )
                if engine.ready.is_set():
                    engine.activate.set()
                    for url in trackers:
                        if now < due[url] or engine.finished.is_set():
                            continue
                        try:
                            found, interval = announce(
                                url,
                                meta.info_hash,
                                engine.peer_id,
                                progress["port"],
                                progress["bytes"],
                                progress["uploaded"],
                                max(0, sum(meta.sizes) - progress["bytes"]),
                                self.settings,
                                "started" if url not in announced else "",
                            )
                            engine.add_peers(found)
                            due[url] = time.monotonic() + interval
                            announced.add(url)
                        except DownloadError:
                            due[url] = time.monotonic() + 60
                        await self.downloads.checkpoint(row.id, claim)
                await self.event("torrent_checkpoint")
                await asyncio.sleep(0.2)
            progress = engine.snapshot()
            # Native paused+flushed receipt precedes durable completion and media verification.
            check_files(fd, task)
            for name in os.listdir(fd):
                file = open_file(fd, name)
                try:
                    os.fsync(file)
                finally:
                    os.close(file)
            selected_fd = open_file(fd, data_name(task.file_index))
            try:
                if os.fstat(selected_fd).st_size != row.size_bytes:
                    raise DownloadError("torrent_file_size_mismatch")
                actual_sha = hash_file(selected_fd)
            finally:
                os.close(selected_fd)
            if row.sha256 is not None and row.sha256 != actual_sha:
                raise DownloadError("checksum_mismatch")
            row.sha256 = actual_sha
            atomic_write(fd, "finished", actual_sha.encode("ascii"))
            await self.stopped(row, claim, progress["resumed"], progress["hash_failures"])
        except BaseException:
            engine.close()
            raise
        # No completed/seeding announce is sent. A best-effort stopped event removes
        # this outbound-only client from the tracker while keeping credentials private.
        for url in announced:
            with contextlib.suppress(Exception):
                announce(
                    url,
                    meta.info_hash,
                    engine.peer_id,
                    progress.get("port", 0),
                    progress.get("bytes", 0),
                    progress.get("uploaded", 0),
                    max(0, sum(meta.sizes) - progress.get("bytes", 0)),
                    self.settings,
                    "stopped",
                )
        return engine


async def main(transfer_id: uuid.UUID, job_id: uuid.UUID, token: uuid.UUID) -> int:
    os.umask(0o077)
    settings = load_settings()
    db = Database(settings)
    runner = TorrentRunner(db, settings)
    claim = Claim(job_id, token, "torrent.download", {"transfer_id": str(transfer_id)})
    try:
        print(json.dumps({"result": await runner.run(transfer_id, claim)}))
        return 0
    except Exception as error:
        failure = error if isinstance(error, DownloadError) else DownloadError("torrent_failed")
        with contextlib.suppress(Exception):
            await runner.downloads.failed(transfer_id, claim, failure)
        print(json.dumps({"error": failure.code, "retryable": failure.retryable}))
        return 1
    finally:
        await db.close()


if __name__ == "__main__":
    parent_death(int(sys.argv[1]))
    raise SystemExit(
        asyncio.run(main(uuid.UUID(sys.argv[2]), uuid.UUID(sys.argv[3]), uuid.UUID(sys.argv[4])))
    )
