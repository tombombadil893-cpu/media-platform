"""One fenced transfer per subprocess; durable checkpoints and no-clobber imports."""

import asyncio
import contextlib
import http.client
import json
import os
import sys
import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy import func, select

from media_platform.audit import audit
from media_platform.child_exec import parent_death
from media_platform.config import Settings, load_settings
from media_platform.db import Database
from media_platform.downloads import Downloads
from media_platform.http_transfer import connect, network_deadline, response_offset
from media_platform.jobs import Claim
from media_platform.media_verify import verify
from media_platform.models import (
    DownloadPlan,
    HttpResource,
    ImportJournal,
    LibraryAsset,
    ReleaseCandidate,
    StorageRoot,
    Transfer,
)
from media_platform.planning_schemas import ReleaseInput
from media_platform.schedule import Deferred, RateLimiter, allowed, limits
from media_platform.storage import (
    DownloadError,
    file_lock,
    hash_file,
    open_file,
    storage_error,
    write_all,
)

Hook = Callable[[str], Awaitable[None]]


class Runner:
    def __init__(self, db: Database, settings: Settings, hook: Hook | None = None):
        self.db, self.settings = db, settings
        self.downloads = Downloads(db, settings)
        self.hook = hook

    async def event(self, name: str) -> None:
        if self.hook:
            await self.hook(name)

    async def run(self, transfer_id: uuid.UUID, claim: Claim) -> dict[str, Any]:
        try:
            async with self.downloads.transfer_slot(transfer_id, claim):
                return await self._run(transfer_id, claim)
        except Deferred:
            await self.downloads.checkpoint(
                transfer_id, claim, state="queued", bytes_per_second=0, error_code="schedule_wait"
            )
            return {"transfer_id": str(transfer_id), "state": "deferred"}
        except OSError as error:
            raise storage_error(error) from None

    async def _run(self, transfer_id: uuid.UUID, claim: Claim) -> dict[str, Any]:
        service = self.downloads
        async with self.db.sessions.begin() as session:
            row = await service.checked(session, transfer_id, claim)
            stage = await session.get(StorageRoot, row.staging_root_id)
            library = await session.get(StorageRoot, row.library_root_id)
            plan = await session.get(DownloadPlan, row.plan_id)
            assert stage and library and plan
            candidate = await session.get(ReleaseCandidate, plan.candidate_id)
            assert candidate
            release = ReleaseInput.model_validate(candidate.payload)
            resource = await session.get(HttpResource, row.resource_id)
            assert resource
        with service.storage.root(stage) as stage_fd, service.storage.root(library) as library_fd:
            with file_lock(stage_fd, f"lock-{row.id}"):
                # Serialize shared content, including attempts belonging to different profiles.
                while True:
                    content_lock = file_lock(library_fd, f"lock-{row.sha256}")
                    try:
                        content_lock.__enter__()
                        break
                    except DownloadError as error:
                        if error.code != "transfer_busy":
                            raise
                        await service.checkpoint(row.id, claim)
                        await asyncio.sleep(0.25)
                try:
                    row = await service.checkpoint(row.id, claim)
                    if row.state == "completed":
                        self.cleanup(stage_fd, library_fd, row)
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
                            )
                        finally:
                            os.close(fd)
                        await self.complete(row, claim, asset.relative_name, report)
                    else:
                        fd = open_file(stage_fd, f"{row.id}.part", os.O_RDWR | os.O_CREAT)
                        try:
                            if os.fstat(fd).st_nlink != 1:
                                raise DownloadError("unsafe_partial_hardlink")
                            actual = os.fstat(fd).st_size
                            if actual < row.bytes_downloaded:
                                raise DownloadError("partial_file_shortened")
                            if actual > row.bytes_downloaded:
                                os.ftruncate(fd, row.bytes_downloaded)
                                os.fsync(fd)
                            if row.bytes_downloaded < row.size_bytes:
                                await self.fetch(row, claim, fd, stage, library, resource)
                            await service.checkpoint(
                                row.id, claim, state="verifying", bytes_per_second=0
                            )
                            report = await verify(
                                fd,
                                release,
                                plan.snapshot["selected"],
                                plan.snapshot["policy"],
                                self.settings,
                            )
                            await service.checkpoint(row.id, claim)
                            await self.event("verified")
                            await self.publish(row, claim, fd, library_fd, report)
                        finally:
                            os.close(fd)
                    self.cleanup(stage_fd, library_fd, row)
                    return {"transfer_id": str(row.id), "state": "completed"}
                finally:
                    content_lock.__exit__(None, None, None)

    async def fetch(
        self,
        row: Transfer,
        claim: Claim,
        fd: int,
        stage: StorageRoot,
        library: StorageRoot,
        resource: HttpResource,
    ) -> None:
        service = self.downloads
        if not allowed(self.settings.download_operations):
            raise Deferred()
        async with self.db.sessions() as session:
            now = await session.scalar(select(func.clock_timestamp()))
            assert now is not None
            if resource.expires_at <= now:
                raise DownloadError("resource_expired")
        url = service.storage.secret_read(
            stage, f"resource-{resource.id}.secret", resource.secret_fingerprint
        )
        offset = row.bytes_downloaded
        if offset and not row.etag:
            # Without a strong validator we must restart, never append an unvalidated response.
            os.ftruncate(fd, 0)
            os.fsync(fd)
            offset = 0
            await service.checkpoint(row.id, claim, bytes_downloaded=0, etag=None)
        headers = {"Range": f"bytes={offset}-", "If-Range": row.etag} if offset and row.etag else {}
        connection, response = connect(url, self.settings, headers)
        try:
            start, etag = response_offset(response, offset, row.size_bytes, row.etag)
            if start == 0:
                os.ftruncate(fd, 0)
                os.fsync(fd)
            os.lseek(fd, start, os.SEEK_SET)
            await service.checkpoint(
                row.id,
                claim,
                state="downloading",
                bytes_downloaded=start,
                etag=etag,
                error_code=None,
            )
            downloaded = start
            deadline = time.monotonic() + self.settings.download_attempt_timeout
            checkpoint_at, checkpoint_bytes = time.monotonic(), start
            limiter = RateLimiter()
            while downloaded < row.size_bytes:
                if not allowed(self.settings.download_operations):
                    os.fsync(fd)
                    await service.checkpoint(row.id, claim, bytes_downloaded=downloaded)
                    raise Deferred()
                rate, _ = limits(self.settings.download_operations)
                count = min(
                    262144, row.size_bytes - downloaded, max(1, rate // 4) if rate else 262144
                )
                await limiter.reserve(count, rate)
                if not allowed(self.settings.download_operations):
                    os.fsync(fd)
                    await service.checkpoint(row.id, claim, bytes_downloaded=downloaded)
                    raise Deferred()
                if time.monotonic() >= deadline:
                    raise DownloadError("transfer_attempt_timeout", True)
                try:
                    with network_deadline(self.settings.download_socket_timeout):
                        chunk = response.read1(count)
                except OSError, http.client.HTTPException:
                    raise DownloadError("download_interrupted", True) from None
                if not chunk:
                    raise DownloadError("download_interrupted", True)
                write_all(fd, chunk)
                downloaded += len(chunk)
                now = time.monotonic()
                if (
                    downloaded == row.size_bytes
                    or downloaded - checkpoint_bytes >= 4194304
                    or now - checkpoint_at >= 1
                ):
                    # Reopen roots to detect unmount/replacement while an old dirfd is still open.
                    with service.storage.root(stage), service.storage.root(library):
                        pass
                    os.fsync(fd)
                    speed = int((downloaded - checkpoint_bytes) / max(0.001, now - checkpoint_at))
                    await service.checkpoint(
                        row.id, claim, bytes_downloaded=downloaded, bytes_per_second=speed
                    )
                    checkpoint_at, checkpoint_bytes = now, downloaded
                    await self.event("checkpoint")
        finally:
            response.close()
            connection.close()

    async def publish(
        self, row: Transfer, claim: Claim, source_fd: int, library_fd: int, report: dict[str, Any]
    ) -> None:
        name = f"{row.sha256}.{row.container}"
        temporary = f"incoming-{row.id}"
        async with self.db.sessions.begin() as session:
            current = await self.downloads.checked(session, row.id, claim)
            journal = await session.get(ImportJournal, row.id)
            if journal is None:
                session.add(
                    ImportJournal(
                        transfer_id=row.id,
                        phase="prepared",
                        relative_name=name,
                        media_report=report,
                    )
                )
            elif journal.relative_name != name or journal.media_report != report:
                raise DownloadError("import_journal_conflict")
            current.state = "importing"
        await self.event("journal_prepared")
        try:
            target_fd = open_file(library_fd, temporary, os.O_RDWR | os.O_CREAT | os.O_EXCL)
        except FileExistsError:
            target_fd = open_file(library_fd, temporary, os.O_RDWR)
        try:
            # The journal owns this private temporary name. Never truncate a published object.
            if os.fstat(target_fd).st_size != row.size_bytes or hash_file(target_fd) != row.sha256:
                if os.fstat(target_fd).st_nlink != 1:
                    raise DownloadError("unsafe_import_hardlink")
                os.ftruncate(target_fd, 0)
                os.lseek(target_fd, 0, os.SEEK_SET)
                os.lseek(source_fd, 0, os.SEEK_SET)
                tick = time.monotonic()
                while chunk := os.read(source_fd, 1048576):
                    write_all(target_fd, chunk)
                    if time.monotonic() - tick >= 0.5:
                        await self.downloads.checkpoint(row.id, claim)
                        tick = time.monotonic()
                os.fsync(target_fd)
            if hash_file(target_fd) != row.sha256 or os.fstat(target_fd).st_size != row.size_bytes:
                raise DownloadError("import_copy_corrupt")
        finally:
            os.close(target_fd)
        os.fsync(library_fd)
        await self.event("copy_synced")
        # Hash any pre-existing destination outside row locks so a large recovery
        # file cannot starve the parent's lease heartbeat. The content lock remains held.
        existing_identity = None
        try:
            existing = open_file(library_fd, name)
        except FileNotFoundError:
            pass
        else:
            try:
                if (
                    os.fstat(existing).st_size != row.size_bytes
                    or hash_file(existing) != row.sha256
                ):
                    raise DownloadError("library_name_collision")
                existing_identity = os.fstat(existing)
            finally:
                os.close(existing)
        # The final checks and no-clobber publication occur under the same database locks.
        async with self.db.sessions.begin() as session:
            current = await self.downloads.checked(session, row.id, claim)
            library = await session.get(StorageRoot, row.library_root_id)
            stage = await session.get(StorageRoot, row.staging_root_id)
            assert library and stage
            with self.downloads.storage.root(library), self.downloads.storage.root(stage):
                try:
                    os.link(
                        temporary,
                        name,
                        src_dir_fd=library_fd,
                        dst_dir_fd=library_fd,
                        follow_symlinks=False,
                    )
                except FileExistsError:
                    existing = open_file(library_fd, name)
                    try:
                        actual = os.fstat(existing)
                        if existing_identity is None or (
                            actual.st_dev,
                            actual.st_ino,
                            actual.st_size,
                            actual.st_mtime_ns,
                            actual.st_ctime_ns,
                        ) != (
                            existing_identity.st_dev,
                            existing_identity.st_ino,
                            existing_identity.st_size,
                            existing_identity.st_mtime_ns,
                            existing_identity.st_ctime_ns,
                        ):
                            raise DownloadError("library_name_collision")
                    finally:
                        os.close(existing)
                os.fsync(library_fd)
                await self.event("published")
                await self.record_complete(session, current, name, report)
        await self.event("committed")

    async def record_complete(
        self, session: Any, row: Transfer, name: str, report: dict[str, Any]
    ) -> None:
        asset = await session.scalar(select(LibraryAsset).where(LibraryAsset.sha256 == row.sha256))
        if asset is None:
            asset = LibraryAsset(
                sha256=row.sha256,
                size_bytes=row.size_bytes,
                root_id=row.library_root_id,
                relative_name=name,
                media_report=report,
            )
            session.add(asset)
            await session.flush()
        journal = await session.get(ImportJournal, row.id)
        if journal is None:
            journal = ImportJournal(transfer_id=row.id, relative_name=name, media_report=report)
            session.add(journal)
        journal.phase = "committed"
        asset.integrity_state = "healthy"
        asset.checked_at = await session.scalar(select(func.clock_timestamp()))
        row.asset_id, row.state, row.reservation_bytes, row.bytes_per_second = (
            asset.id,
            "completed",
            0,
            0,
        )
        row.bytes_downloaded, row.error_code = row.size_bytes, None
        row.completed_at = await session.scalar(select(func.clock_timestamp()))
        row.version += 1
        audit(session, "download.completed", row.actor_id, row.id, asset_id=str(asset.id))

    async def complete(
        self, row: Transfer, claim: Claim, name: str, report: dict[str, Any]
    ) -> None:
        async with self.db.sessions.begin() as session:
            current = await self.downloads.checked(session, row.id, claim)
            stage = await session.get(StorageRoot, row.staging_root_id)
            library = await session.get(StorageRoot, row.library_root_id)
            assert stage and library
            with self.downloads.storage.root(stage), self.downloads.storage.root(library):
                await self.record_complete(session, current, name, report)

    @staticmethod
    def cleanup(stage_fd: int, library_fd: int, row: Transfer) -> None:
        # Cleanup follows durable completion; errors leave recoverable owned files in place.
        for root, name in ((stage_fd, f"{row.id}.part"), (library_fd, f"incoming-{row.id}")):
            try:
                fd = open_file(root, name)
                os.close(fd)
                os.unlink(name, dir_fd=root)
                os.fsync(root)
            except OSError, DownloadError:
                pass


async def main(transfer_id: uuid.UUID, job_id: uuid.UUID, token: uuid.UUID) -> int:
    settings = load_settings()
    db = Database(settings)
    claim = Claim(job_id, token, "http.download", {"transfer_id": str(transfer_id)})
    runner = Runner(db, settings)
    try:
        result = await runner.run(transfer_id, claim)
        print(json.dumps({"result": result}))
        return 0
    except Exception as error:
        failure = error if isinstance(error, DownloadError) else DownloadError("download_failed")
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
