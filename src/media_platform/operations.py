"""Read-only filesystem reconciliation with durable, admin-only scan receipts."""

import asyncio
import contextlib
import hashlib
import json
import os
import stat
import sys
import uuid
from collections import Counter
from typing import Any

from sqlalchemy import func, select

from media_platform.audit import audit
from media_platform.child_exec import parent_death
from media_platform.config import Settings, load_settings
from media_platform.db import Database
from media_platform.jobs import Claim
from media_platform.models import Job, LibraryAsset, LibraryScan, StorageRoot, Transfer
from media_platform.storage import (
    DownloadError,
    Storage,
    file_lock,
    hash_file,
    open_directory,
    open_file,
    write_all,
)


def identity(info: os.stat_result) -> tuple[int, int, int, int, int]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def inspect_file(root_fd: int, name: str) -> tuple[int, str]:
    fd = open_file(root_fd, name)
    try:
        before = os.fstat(fd)
        if before.st_nlink != 1:
            raise DownloadError("unsafe_library_link")
        digest = hash_file(fd)
        after = os.stat(name, dir_fd=root_fd, follow_symlinks=False)
        if identity(before) != identity(os.fstat(fd)) or identity(before) != identity(after):
            raise DownloadError("library_file_changed_during_scan")
        return before.st_size, digest
    finally:
        os.close(fd)


class Operations:
    def __init__(self, db: Database, settings: Settings):
        self.db, self.settings = db, settings
        self.storage = Storage(settings)

    async def request_scan(self, actor: uuid.UUID | None = None) -> LibraryScan:
        async with self.db.sessions.begin() as session:
            await session.execute(select(func.pg_advisory_xact_lock(719002)))
            pending = await session.scalar(
                select(LibraryScan)
                .join(Job, Job.id == LibraryScan.job_id)
                .where(Job.state.in_(["queued", "running"]))
                .order_by(LibraryScan.created_at)
            )
            if pending:
                return pending
            scan = LibraryScan(id=uuid.uuid4(), state="queued", summary={})
            payload = {"scan_id": str(scan.id)}
            job = Job(
                id=uuid.uuid4(),
                kind="library.scan",
                payload=payload,
                priority=-10,
                max_attempts=3,
                fingerprint=hashlib.sha256(
                    json.dumps(payload, sort_keys=True).encode()
                ).hexdigest(),
                scope="library.scan",
                idempotency_key=str(scan.id),
                created_by=actor,
            )
            session.add(job)
            await session.flush()
            scan.job_id = job.id
            session.add(scan)
            audit(session, "library.scan_requested", actor, scan.id)
            return scan

    async def fence(self, session: Any, scan_id: uuid.UUID, claim: Claim) -> LibraryScan:
        scan = await session.get(LibraryScan, scan_id, with_for_update=True)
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
        if scan is None or job is None or scan.job_id != job.id:
            raise DownloadError("scan_lease_lost")
        return scan

    async def scan(self, scan_id: uuid.UUID, claim: Claim) -> dict[str, Any]:
        try:
            return await self._scan(scan_id, claim)
        except Exception as exc:
            code = exc.code if isinstance(exc, DownloadError) else "library_scan_failed"
            with contextlib.suppress(Exception):
                async with self.db.sessions.begin() as session:
                    scan = await self.fence(session, scan_id, claim)
                    scan.state, scan.error_code = "failed", code
                    scan.finished_at = await session.scalar(select(func.clock_timestamp()))
            raise DownloadError(code, code == "transfer_busy") from None

    async def _scan(self, scan_id: uuid.UUID, claim: Claim) -> dict[str, Any]:
        async with self.db.sessions.begin() as session:
            scan = await self.fence(session, scan_id, claim)
            if scan.state == "completed":
                return {"scan_id": str(scan.id), "state": "completed"}
            scan.state, scan.error_code = "running", None
            scan.started_at = await session.scalar(select(func.clock_timestamp()))
            root = await session.scalar(select(StorageRoot).where(StorageRoot.kind == "library"))
            if root is None:
                raise DownloadError("storage_not_enrolled")
            assets = (
                await session.scalars(select(LibraryAsset).where(LibraryAsset.root_id == root.id))
            ).all()
        findings: list[dict[str, Any]] = []
        counts: Counter[str] = Counter()
        seen = 0

        def record(value: dict[str, Any]) -> None:
            counts[value["state"]] += 1
            if len(findings) < 1000:
                findings.append(value)

        with self.storage.root(root) as root_fd, file_lock(root_fd, "lock-library-scan"):
            known = {a.relative_name for a in assets}
            hashes = {a.sha256: str(a.id) for a in assets}
            for asset in assets:
                state = "healthy"
                try:
                    with file_lock(root_fd, "lock-" + asset.sha256):
                        size, digest = await asyncio.to_thread(
                            inspect_file, root_fd, asset.relative_name
                        )
                        if size != asset.size_bytes or digest != asset.sha256:
                            state = "corrupt"
                except FileNotFoundError:
                    state = "missing"
                except DownloadError as error:
                    state = "busy" if error.code == "transfer_busy" else "unsafe"
                except OSError:
                    state = "unsafe"
                with self.storage.root(root):
                    pass  # A lost/replaced mount is not a library full of missing files.
                if state != "busy":
                    async with self.db.sessions.begin() as session:
                        await self.fence(session, scan_id, claim)
                        current = await session.get(LibraryAsset, asset.id, with_for_update=True)
                        assert current
                        current.integrity_state = state
                        current.checked_at = await session.scalar(select(func.clock_timestamp()))
                record({"asset_id": str(asset.id), "name": asset.relative_name, "state": state})

            async def walk(fd: int, prefix: str = "", depth: int = 0) -> None:
                nonlocal seen
                # scandir bounds traversal without following links, including manually added folders.
                with os.scandir(fd) as entries:
                    for entry in entries:
                        seen += 1
                        if seen > 50000:
                            raise DownloadError("library_scan_entry_limit")
                        if not prefix and (
                            entry.name in known
                            or entry.name == ".media-platform-root"
                            or entry.name.startswith(("lock-", "incoming-"))
                        ):
                            continue
                        name = prefix + entry.name
                        info = entry.stat(follow_symlinks=False)
                        if stat.S_ISDIR(info.st_mode) and depth < 10:
                            if info.st_uid != os.geteuid() or info.st_mode & 0o077:
                                record({"name": name, "state": "unsafe_unmanaged"})
                                continue
                            child = os.open(
                                entry.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd
                            )
                            try:
                                await walk(child, name + "/", depth + 1)
                            finally:
                                os.close(child)
                        elif stat.S_ISREG(info.st_mode):
                            try:
                                size, digest = await asyncio.to_thread(inspect_file, fd, entry.name)
                                record(
                                    {
                                        "name": name,
                                        "state": "unmanaged",
                                        "size_bytes": size,
                                        "sha256": digest,
                                        "matching_asset_id": hashes.get(digest),
                                    }
                                )
                            except OSError, DownloadError:
                                record({"name": name, "state": "unsafe_unmanaged"})
                        else:
                            record({"name": name, "state": "unsafe_unmanaged"})
                        if seen % 50 == 0:
                            async with self.db.sessions.begin() as session:
                                await self.fence(session, scan_id, claim)

            await walk(root_fd)
            with self.storage.root(root):
                pass
        summary = {
            "counts": dict(counts),
            "findings": findings,
            "findings_truncated": sum(counts.values()) > len(findings),
            "files_deleted": 0,
        }
        async with self.db.sessions.begin() as session:
            scan = await self.fence(session, scan_id, claim)
            scan.state, scan.summary = "completed", summary
            scan.finished_at = await session.scalar(select(func.clock_timestamp()))
            audit(session, "library.scan_completed", target=scan.id, counts=dict(counts))
        return {"scan_id": str(scan_id), "state": "completed", "counts": dict(counts)}

    async def storage_status(self) -> list[dict[str, Any]]:
        async with self.db.sessions() as session:
            roots = (await session.scalars(select(StorageRoot))).all()
            reserved = await session.scalar(select(func.sum(Transfer.reservation_bytes))) or 0
            preparing = (
                await session.scalars(
                    select(Job.payload).where(
                        Job.kind == "playback.prepare", Job.state == "running"
                    )
                )
            ).all()
            managed = await session.scalar(select(func.sum(LibraryAsset.size_bytes))) or 0
        result = []
        for root in roots:
            item: dict[str, Any] = {"root_id": str(root.id), "kind": root.kind}
            try:
                with self.storage.root(root) as fd:
                    stats = os.fstatvfs(fd)
                free = stats.f_bavail * stats.f_frsize
                playback_reserved = sum(
                    int(p.get("reservation_bytes", 0))
                    for p in preparing
                    if p.get("filesystem_id") == str(stats.f_fsid)
                )
                item.update(
                    free_bytes=free,
                    total_bytes=stats.f_blocks * stats.f_frsize,
                    reserved_bytes=reserved + playback_reserved,
                    playback_reserved_bytes=playback_reserved,
                    managed_library_bytes=managed,
                    warning=free
                    < reserved + playback_reserved + self.settings.download_free_margin_bytes,
                )
            except DownloadError as error:
                item.update(error_code=error.code, warning=True)
            result.append(item)
        return result

    async def reattach_storage(self, kind: str, allow_missing: bool = False) -> dict[str, Any]:
        """Explicit local recovery after restoring a DB; never called by workers or the API."""
        if kind not in {"library", "staging"}:
            raise DownloadError("invalid_storage_kind")
        path = self.storage.path(kind)
        async with self.db.sessions.begin() as session:
            # Fence admission while verifying the replacement mount. API/worker must be stopped.
            await session.execute(select(func.pg_advisory_xact_lock(719001)))
            active = await session.scalar(
                select(func.count()).select_from(Job).where(Job.state.in_(["queued", "running"]))
            )
            if active:
                raise DownloadError("restore_requires_quiescent_queue")
            row = await session.scalar(
                select(StorageRoot).where(StorageRoot.kind == kind).with_for_update()
            )
            if row is None:
                raise DownloadError("storage_not_enrolled")
            fd = open_directory(path)
            try:
                info = os.fstat(fd)
                if info.st_uid != os.geteuid() or info.st_mode & 0o077:
                    raise DownloadError("unsafe_storage_root")
                assets = (
                    await session.scalars(
                        select(LibraryAsset).where(LibraryAsset.root_id == row.id)
                    )
                ).all()
                missing = 0
                for asset in assets:
                    try:
                        size, digest = await asyncio.to_thread(
                            inspect_file, fd, asset.relative_name
                        )
                    except FileNotFoundError:
                        if not allow_missing:
                            raise DownloadError("restore_media_missing") from None
                        asset.integrity_state = "missing"
                        missing += 1
                    else:
                        if (size, digest) != (asset.size_bytes, asset.sha256):
                            raise DownloadError("restore_media_corrupt")
                        asset.integrity_state = "healthy"
                    asset.checked_at = await session.scalar(select(func.clock_timestamp()))
                try:
                    marker = open_file(fd, ".media-platform-root")
                except FileNotFoundError:
                    marker = open_file(
                        fd, ".media-platform-root", os.O_WRONLY | os.O_CREAT | os.O_EXCL
                    )
                    try:
                        write_all(marker, row.marker.encode("ascii"))
                        os.fsync(marker)
                    finally:
                        os.close(marker)
                else:
                    try:
                        if os.read(marker, 128).decode("ascii") != row.marker:
                            raise DownloadError("storage_identity_changed")
                    finally:
                        os.close(marker)
                os.fsync(fd)
                row.path, row.filesystem_id, row.inode = (
                    str(path),
                    str(os.fstatvfs(fd).f_fsid),
                    info.st_ino,
                )
                audit(
                    session,
                    "storage.reattached",
                    target=row.id,
                    kind=kind,
                    assets=len(assets),
                    missing=missing,
                )
                return {
                    "root_id": str(row.id),
                    "kind": kind,
                    "assets_checked": len(assets),
                    "missing": missing,
                }
            finally:
                os.close(fd)


async def main(scan_id: uuid.UUID, job_id: uuid.UUID, token: uuid.UUID) -> int:
    settings = load_settings()
    db = Database(settings)
    try:
        result = await Operations(db, settings).scan(
            scan_id, Claim(job_id, token, "library.scan", {"scan_id": str(scan_id)})
        )
        print(json.dumps({"result": result}))
        return 0
    except Exception as error:
        failure = (
            error if isinstance(error, DownloadError) else DownloadError("library_scan_failed")
        )
        print(json.dumps({"error": failure.code, "retryable": failure.retryable}))
        return 1
    finally:
        await db.close()


if __name__ == "__main__":
    parent_death(int(sys.argv[1]))
    raise SystemExit(
        asyncio.run(main(uuid.UUID(sys.argv[2]), uuid.UUID(sys.argv[3]), uuid.UUID(sys.argv[4])))
    )
