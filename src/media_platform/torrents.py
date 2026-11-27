import json
import os
import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from media_platform.audit import audit
from media_platform.catalogue import conflict
from media_platform.config import Settings
from media_platform.db import Database
from media_platform.downloads import Downloads
from media_platform.errors import AppError
from media_platform.http_transfer import parse_url
from media_platform.models import (
    Job,
    ReleaseCandidate,
    StorageRoot,
    TorrentResource,
    TorrentTask,
    Transfer,
)
from media_platform.planning_schemas import ReleaseInput
from media_platform.storage import DownloadError, file_lock, open_file
from media_platform.torrent_meta import Metainfo, parse, peer_allowed, permitted_trackers
from media_platform.torrent_schemas import TorrentResourceCreate
from media_platform.torrent_storage import clear


class Torrents:
    def __init__(self, db: Database, settings: Settings):
        self.db, self.settings = db, settings
        self.downloads = Downloads(db, settings)

    @staticmethod
    def document(data: TorrentResourceCreate) -> dict[str, Any]:
        return {
            "https_seed": data.https_seed.get_secret_value() if data.https_seed else None,
            "metainfo_base64": data.metainfo_base64.get_secret_value(),
            "peers": [p.model_dump() for p in data.peers],
            "use_trackers": data.use_trackers,
        }

    def routes(
        self, meta: Metainfo, value: dict[str, Any]
    ) -> tuple[list[tuple[str, int]], list[str]]:
        if not self.settings.torrent_enabled:
            raise DownloadError("torrents_disabled")
        peers = [(p["host"], p["port"]) for p in value["peers"]]
        if any(not peer_allowed(host, port, self.settings) for host, port in peers):
            raise DownloadError("torrent_peer_not_allowed")
        trackers = permitted_trackers(meta, self.settings) if value["use_trackers"] else []
        seed = value.get("https_seed")
        if seed:
            if (
                not self.settings.torrent_https_seed_enabled
                or len(meta.sizes) != 1
                or peers
                or value["use_trackers"]
            ):
                raise DownloadError("torrent_https_seed_not_allowed")
            parse_url(seed, self.settings)
            return [], []
        if not peers and not trackers:
            raise DownloadError("torrent_peer_source_required")
        return peers, trackers

    async def add_resource(
        self,
        data: TorrentResourceCreate,
        actor: uuid.UUID | None,
        *,
        transaction: AsyncSession | None = None,
    ) -> TorrentResource:
        meta = parse(data.metainfo_base64.get_secret_value())
        private = self.document(data)
        self.routes(meta, private)
        async with self.downloads.planning.catalogue.write(transaction) as session:
            candidate = await session.get(ReleaseCandidate, data.candidate_id)
            if candidate is None:
                raise AppError(404, "not_found", "Candidate not found.")
            await self.downloads.planning.catalogue.snapshot(
                session, candidate.record_id, lock=True
            )
            await session.refresh(candidate)
            if candidate.version != data.candidate_version:
                raise conflict("candidate_changed")
            release = ReleaseInput.model_validate(candidate.payload)
            self.downloads.executable(release)
            index = release.torrent_file_index
            if (
                release.protocol != "torrent"
                or meta.info_hash != release.torrent_info_hash
                or index is None
                or index >= len(meta.sizes)
                or meta.sizes[index] != release.size_bytes
            ):
                raise DownloadError("torrent_candidate_mismatch")
            stage, _ = await self.downloads.roots(session)
            row = TorrentResource(
                id=uuid.uuid4(),
                candidate_id=candidate.id,
                candidate_fingerprint=candidate.fingerprint,
                staging_root_id=stage.id,
                expires_at=data.expires_at,
                info_hash=meta.info_hash,
                file_index=index,
                file_count=len(meta.sizes),
                boundary_bytes=2 * meta.piece_length,
            )
            row.secret_fingerprint = self.downloads.storage.secret_write(
                stage, f"torrent-resource-{row.id}.secret", json.dumps(private, ensure_ascii=True)
            )
            session.add(row)
            await session.flush()
            audit(
                session, "torrent.resource_created", actor, row.id, candidate_id=str(candidate.id)
            )
            return row

    def read(self, root: StorageRoot, row: TorrentResource) -> tuple[Metainfo, dict[str, Any]]:
        value = json.loads(
            self.downloads.storage.secret_read(
                root, f"torrent-resource-{row.id}.secret", row.secret_fingerprint, 524288
            )
        )
        meta = parse(value["metainfo_base64"])
        if meta.info_hash != row.info_hash or len(meta.sizes) != row.file_count:
            raise DownloadError("torrent_resource_changed")
        self.routes(meta, value)
        return meta, value

    async def cleanup(self, transfer_id: uuid.UUID) -> None:
        try:
            await self._cleanup(transfer_id)
        except (DownloadError, OSError) as error:
            async with self.db.sessions.begin() as session:
                task = await session.get(TorrentTask, transfer_id, with_for_update=True)
                if task:
                    task.cleanup_error = (
                        error.code if isinstance(error, DownloadError) else "torrent_cleanup_failed"
                    )
            raise

    async def _cleanup(self, transfer_id: uuid.UUID) -> None:
        # No engine runs here: called after its thread/session stopped or in a separate
        # recovery job after acquiring the same transfer OS lock. Never delete library files.
        async with self.db.sessions.begin() as session:
            row = await session.get(Transfer, transfer_id)
            task = await session.get(TorrentTask, transfer_id, with_for_update=True)
            if row is None or task is None or row.state != "completed":
                raise DownloadError("torrent_import_not_committed")
            resource = await session.get(
                TorrentResource, row.torrent_resource_id, with_for_update=True
            )
            root = await session.get(StorageRoot, row.staging_root_id)
            assert resource and root
            with self.downloads.storage.root(root) as fd:
                clear(fd, task)
                other = await session.scalar(
                    select(Transfer.id)
                    .where(
                        Transfer.torrent_resource_id == resource.id, Transfer.state != "completed"
                    )
                    .limit(1)
                )
                if other is None and not resource.retired:
                    name = f"torrent-resource-{resource.id}.secret"
                    try:
                        file = open_file(fd, name)
                    except FileNotFoundError:
                        pass
                    else:
                        os.close(file)
                        os.unlink(name, dir_fd=fd)
                        os.fsync(fd)
                    resource.retired = True
            task.cleaned_at = (await session.execute(select(func.clock_timestamp()))).scalar_one()
            task.cleanup_error = None
            audit(session, "torrent.cleaned", row.actor_id, row.id)

    async def recover_cleanup(self, transfer_id: uuid.UUID) -> dict[str, str]:
        async with self.db.sessions() as session:
            row = await session.get(Transfer, transfer_id)
            if row is None:
                raise DownloadError("transfer_missing")
            root = await session.get(StorageRoot, row.staging_root_id)
            assert root
        with self.downloads.storage.root(root) as fd, file_lock(fd, f"lock-{row.id}"):
            await self.cleanup(row.id)
        return {"transfer_id": str(row.id), "state": "completed"}

    async def schedule_cleanup(self) -> int:
        async with self.db.sessions.begin() as session:
            from media_platform.catalogue import fingerprint, lock_key

            await lock_key(session, "torrent-cleanup-scheduler")
            rows = (
                await session.execute(
                    select(TorrentTask, Transfer)
                    .join(Transfer, Transfer.id == TorrentTask.transfer_id)
                    .where(Transfer.state == "completed", TorrentTask.cleaned_at.is_(None))
                    .limit(50)
                    .with_for_update(of=TorrentTask)
                )
            ).all()
            now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
            count = 0
            for task, row in rows:
                previous = await session.get(Job, row.job_id) if row.job_id else None
                if previous and previous.state in {"queued", "running"}:
                    continue
                if (
                    previous
                    and previous.kind == "torrent.cleanup"
                    and previous.finished_at
                    and previous.finished_at + timedelta(hours=1) > now
                ):
                    continue
                payload = {"transfer_id": str(row.id)}
                job = Job(
                    kind="torrent.cleanup",
                    payload=payload,
                    fingerprint=fingerprint(payload),
                    scope="torrent-cleanup:" + str(row.id),
                    idempotency_key=str(uuid.uuid4()),
                    max_attempts=5,
                    priority=-4,
                    created_by=row.actor_id,
                )
                session.add(job)
                await session.flush()
                row.job_id = job.id
                count += 1
            return count
