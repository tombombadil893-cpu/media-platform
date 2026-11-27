import asyncio
import os
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from sqlalchemy import BigInteger, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from media_platform.audit import audit
from media_platform.catalogue import conflict, fingerprint, lock_key
from media_platform.config import Settings
from media_platform.db import Database
from media_platform.download_schemas import (
    ExecutePlan,
    ResourceCreate,
    TransferAction,
    TransferView,
)
from media_platform.errors import AppError
from media_platform.http_transfer import parse_url
from media_platform.jobs import Claim, Queue
from media_platform.models import (
    CatalogueEpisode,
    DownloadPlan,
    HttpResource,
    Job,
    Profile,
    ReleaseCandidate,
    SourceRecord,
    StorageRoot,
    TorrentResource,
    TorrentTask,
    Transfer,
    User,
)
from media_platform.planning import Planning
from media_platform.planning_schemas import ReleaseInput
from media_platform.security import Principal
from media_platform.sequences import head
from media_platform.storage import DownloadError, Storage, file_lock, open_directory, open_file


class Downloads:
    def __init__(self, db: Database, settings: Settings):
        self.db, self.settings = db, settings
        self.planning, self.storage, self.queue = (
            Planning(db),
            Storage(settings),
            Queue(db, settings),
        )

    async def init_storage(self) -> list[StorageRoot]:
        result = []
        for kind in ("staging", "library"):
            async with self.db.sessions.begin() as session:
                await lock_key(session, "download-storage")
                row = await session.scalar(select(StorageRoot).where(StorageRoot.kind == kind))
                if row is None:
                    marker = str(uuid.uuid4())
                    path = self.storage.path(kind)
                    if path.exists():
                        fd = open_directory(path)
                        try:
                            if os.listdir(fd) == [".media-platform-root"]:
                                file = open_file(fd, ".media-platform-root")
                                try:
                                    marker = str(uuid.UUID(os.read(file, 128).decode("ascii")))
                                finally:
                                    os.close(file)
                        finally:
                            os.close(fd)
                    filesystem_id, inode = self.storage.enrol(kind, marker)
                    row = StorageRoot(
                        kind=kind,
                        path=str(path),
                        filesystem_id=filesystem_id,
                        inode=inode,
                        marker=marker,
                    )
                    session.add(row)
                    await session.flush()
                    audit(session, "storage.enrolled", target=row.id, kind=kind)
                with self.storage.root(row):
                    pass
                result.append(row)
        return result

    async def roots(self, session: AsyncSession) -> tuple[StorageRoot, StorageRoot]:
        rows = {row.kind: row for row in (await session.scalars(select(StorageRoot))).all()}
        if set(rows) != {"staging", "library"}:
            raise DownloadError("storage_not_initialized")
        return rows["staging"], rows["library"]

    async def add_resource(
        self,
        data: ResourceCreate,
        actor: uuid.UUID | None,
        *,
        transaction: AsyncSession | None = None,
    ) -> HttpResource:
        parse_url(data.url.get_secret_value(), self.settings)
        async with self.planning.catalogue.write(transaction) as session:
            candidate = await session.get(ReleaseCandidate, data.candidate_id)
            if candidate is None:
                raise AppError(404, "not_found", "Candidate not found.")
            await self.planning.catalogue.snapshot(session, candidate.record_id, lock=True)
            await session.refresh(candidate)
            if candidate.version != data.candidate_version:
                raise conflict("candidate_changed")
            release = ReleaseInput.model_validate(candidate.payload)
            self.executable(release)
            if release.protocol != "http":
                raise DownloadError("http_resource_required")
            stage, _ = await self.roots(session)
            row = HttpResource(
                id=uuid.uuid4(),
                candidate_id=candidate.id,
                candidate_fingerprint=candidate.fingerprint,
                staging_root_id=stage.id,
                expires_at=data.expires_at,
            )
            row.secret_fingerprint = self.storage.secret_write(
                stage, f"resource-{row.id}.secret", data.url.get_secret_value()
            )
            session.add(row)
            await session.flush()
            audit(
                session, "download.resource_created", actor, row.id, candidate_id=str(candidate.id)
            )
            return row

    @staticmethod
    def executable(release: ReleaseInput) -> None:
        deferred = release.verification_mode == "torrent_probe"
        if (
            (not release.content_sha256 and not deferred)
            or not release.container
            or not release.size_bytes
        ):
            raise DownloadError("http_checksum_container_required")
        if release.protocol == "torrent" and (
            not release.torrent_info_hash or release.torrent_file_index is None
        ):
            raise DownloadError("torrent_identity_and_file_required")
        if not release.audio or (
            not deferred and any(t.stream_index is None for t in release.audio)
        ):
            raise DownloadError("audio_stream_indices_required")
        indices = [
            t.stream_index for t in release.audio + release.subtitles if t.stream_index is not None
        ]
        if len(indices) != len(set(indices)):
            raise DownloadError("duplicate_stream_indices")

    async def check_plan(
        self, session: AsyncSession, plan: DownloadPlan, profile: Profile, accepted: bool
    ) -> ReleaseCandidate:
        if plan.state != "authorized" or plan.candidate_id is None:
            raise DownloadError("plan_not_authorized")
        now = await session.scalar(select(func.clock_timestamp()))
        assert now is not None
        if not accepted and plan.expires_at <= now:
            raise DownloadError("plan_expired")
        episode = await session.get(CatalogueEpisode, plan.episode_id)
        assert episode is not None
        title = await self.planning.catalogue.title(session, episode.title_id)
        effective = await self.planning.effective_policy(session, profile, title)
        await lock_key(session, "dub-registry")
        assessed = await self.planning._assess(
            session, plan.candidate_id, episode.id, effective, accepted=accepted
        )
        if (
            not assessed["eligible"]
            or assessed["dependencies"] != plan.snapshot["selected"]["dependencies"]
        ):
            raise DownloadError("plan_stale")
        candidate = await session.get(ReleaseCandidate, plan.candidate_id)
        assert candidate is not None
        record = await session.get(SourceRecord, candidate.record_id)
        if (
            record
            and record.provider in {"anidub", "anistar", "animevost"}
            and record.provider not in self.settings.anime_sites
        ):
            raise DownloadError("provider_not_configured")
        return candidate

    async def resource(
        self, session: AsyncSession, resource_id: uuid.UUID, candidate: ReleaseCandidate
    ) -> HttpResource | TorrentResource:
        torrent = candidate.payload["protocol"] == "torrent"
        row: HttpResource | TorrentResource | None
        if torrent:
            if not self.settings.torrent_enabled:
                raise DownloadError("torrents_disabled")
            row = await session.get(TorrentResource, resource_id, with_for_update={"read": True})
        else:
            row = await session.get(HttpResource, resource_id)
        now = await session.scalar(select(func.clock_timestamp()))
        assert now is not None
        if (
            row is None
            or row.candidate_id != candidate.id
            or row.candidate_fingerprint != candidate.fingerprint
        ):
            raise DownloadError("resource_candidate_mismatch")
        if row.expires_at <= now:
            raise DownloadError("resource_expired")
        if isinstance(row, TorrentResource) and row.retired:
            raise DownloadError("torrent_resource_retired")
        return row

    async def reserve(
        self,
        session: AsyncSession,
        stage: StorageRoot,
        library: StorageRoot,
        size: int,
        exclude: uuid.UUID | None = None,
    ) -> None:
        await lock_key(session, "download-storage")
        query = select(func.coalesce(func.sum(Transfer.reservation_bytes), 0))
        if exclude:
            query = query.where(Transfer.id != exclude)
        reserved = int((await session.scalar(query)) or 0)
        with self.storage.root(stage) as stage_fd, self.storage.root(library) as library_fd:
            multiplier = 2 if stage.filesystem_id == library.filesystem_id else 1
            for fd in (stage_fd, library_fd):
                info = os.fstatvfs(fd)
                free = info.f_bavail * info.f_frsize
                playback_reserved = (
                    await session.scalar(
                        select(
                            func.coalesce(
                                func.sum(Job.payload["reservation_bytes"].astext.cast(BigInteger)),
                                0,
                            )
                        ).where(
                            Job.kind == "playback.prepare",
                            Job.state == "running",
                            Job.payload["filesystem_id"].astext == str(info.f_fsid),
                        )
                    )
                    or 0
                )
                if (
                    free
                    < (reserved + size) * multiplier
                    + playback_reserved
                    + self.settings.download_free_margin_bytes
                ):
                    raise DownloadError("insufficient_storage")

    async def find_resource(
        self, session: AsyncSession, selected: dict[str, Any]
    ) -> uuid.UUID | None:
        model = TorrentResource if selected["protocol"] == "torrent" else HttpResource
        query = select(model.id).where(
            model.candidate_id == uuid.UUID(selected["candidate_id"]),
            model.candidate_fingerprint == selected["dependencies"]["candidate_fingerprint"],
            model.expires_at > func.clock_timestamp(),
        )
        if model is TorrentResource:
            query = query.where(TorrentResource.retired.is_(False))
        return await session.scalar(query.order_by(model.expires_at.desc(), model.id).limit(1))

    async def latest_resource(self, session: AsyncSession, plan: DownloadPlan) -> uuid.UUID | None:
        return await self.find_resource(session, plan.snapshot["selected"])

    async def new_job(self, session: AsyncSession, row: Transfer) -> None:
        plan = await session.get(DownloadPlan, row.plan_id)
        assert plan
        job = Job(
            kind=row.protocol + ".download",
            payload={"transfer_id": str(row.id)},
            scope="download:" + str(row.id),
            idempotency_key=str(row.version),
            fingerprint=fingerprint({"transfer_id": str(row.id), "version": row.version}),
            priority=plan.snapshot["policy"]["rules"].get("download_priority", 0),
            max_attempts=5,
            created_by=row.actor_id,
        )
        session.add(job)
        await session.flush()
        row.job_id = job.id

    async def execute(self, data: ExecutePlan, current: Principal) -> Transfer:
        async with self.planning.catalogue.write() as session:
            plan, profile = await self.planning._owned_plan(session, data.plan_id, current)
            return await self.enqueue(session, plan, profile, data)

    async def enqueue(
        self,
        session: AsyncSession,
        plan: DownloadPlan,
        profile: Profile,
        data: ExecutePlan,
    ) -> Transfer:
        # Internal helper: caller holds authorization and plan locks, then validates dependencies.
        existing = await session.scalar(select(Transfer).where(Transfer.plan_id == plan.id))
        if existing:
            if (existing.resource_id or existing.torrent_resource_id) != data.resource_id:
                raise conflict("execution_conflict")
            return existing
        if plan.version != data.version:
            raise conflict()
        candidate = await self.check_plan(session, plan, profile, accepted=False)
        release = ReleaseInput.model_validate(candidate.payload)
        self.executable(release)
        resource = await self.resource(session, data.resource_id, candidate)
        stage, library = await self.roots(session)
        if stage.id != resource.staging_root_id:
            raise DownloadError("storage_configuration_changed")
        assert release.size_bytes and release.container
        capacity = release.size_bytes + (
            resource.boundary_bytes if isinstance(resource, TorrentResource) else 0
        )
        await self.reserve(session, stage, library, capacity)
        content_hash = release.content_sha256
        if release.verification_mode == "torrent_probe":
            # A completed native import already established this exact file's hash.
            # The runner still hashes/probes the library object against this profile's
            # candidate and policy before granting it an asset reference.
            content_hash = await session.scalar(
                select(Transfer.sha256)
                .join(TorrentTask, TorrentTask.transfer_id == Transfer.id)
                .where(
                    Transfer.state == "completed",
                    Transfer.sha256.is_not(None),
                    Transfer.asset_id.is_not(None),
                    Transfer.size_bytes == release.size_bytes,
                    TorrentTask.network_complete.is_(True),
                    TorrentTask.info_hash == release.torrent_info_hash,
                    TorrentTask.file_index == release.torrent_file_index,
                )
                .order_by(Transfer.completed_at.desc(), Transfer.id)
                .limit(1)
            )
        row = Transfer(
            id=uuid.uuid4(),
            plan_id=plan.id,
            profile_id=profile.id,
            actor_id=plan.actor_id,
            protocol=release.protocol,
            resource_id=resource.id if isinstance(resource, HttpResource) else None,
            torrent_resource_id=resource.id if isinstance(resource, TorrentResource) else None,
            staging_root_id=stage.id,
            library_root_id=library.id,
            state="queued",
            version=1,
            sha256=content_hash,
            size_bytes=release.size_bytes,
            container=release.container,
            reservation_bytes=capacity,
        )
        session.add(row)
        await session.flush()
        if isinstance(resource, TorrentResource):
            session.add(
                TorrentTask(
                    transfer_id=row.id,
                    info_hash=resource.info_hash,
                    file_index=resource.file_index,
                    file_count=resource.file_count,
                )
            )
        await self.new_job(session, row)
        audit(session, "download.queued", plan.actor_id, row.id, plan_id=str(plan.id))
        return row

    async def checked(
        self, session: AsyncSession, transfer_id: uuid.UUID, claim: Claim, policy: bool = True
    ) -> Transfer:
        initial = await session.get(Transfer, transfer_id)
        if initial is None:
            raise DownloadError("transfer_missing")
        if policy and initial.state != "completed":
            user = await session.get(User, initial.actor_id, with_for_update={"read": True})
            profile = await session.get(Profile, initial.profile_id, with_for_update=True)
            plan = await session.get(DownloadPlan, initial.plan_id, with_for_update=True)
            if (
                user is None
                or not user.active
                or profile is None
                or profile.owner_id != initial.actor_id
                or plan is None
            ):
                raise DownloadError("owner_unavailable")
            await self.check_plan(session, plan, profile, accepted=True)
        row = await session.get(Transfer, transfer_id, with_for_update=True, populate_existing=True)
        assert row is not None
        job = await session.get(Job, claim.id, with_for_update=True)
        now = await session.scalar(select(func.clock_timestamp()))
        assert now is not None
        if (
            row.job_id != claim.id
            or job is None
            or job.state != "running"
            or job.lease_token != claim.token
            or job.lease_until is None
            or job.lease_until <= now
        ):
            raise DownloadError("lease_lost")
        if row.state in {"paused", "cancelled", "failed"}:
            raise DownloadError("transfer_stopped")
        return row

    async def checkpoint(self, transfer_id: uuid.UUID, claim: Claim, **values: Any) -> Transfer:
        async with self.db.sessions.begin() as session:
            row = await self.checked(session, transfer_id, claim)
            if row.state == "completed":
                return row
            for key, value in values.items():
                setattr(row, key, value)
            return row

    async def failed(self, transfer_id: uuid.UUID, claim: Claim, error: DownloadError) -> None:
        if error.code in {"lease_lost", "transfer_stopped"}:
            return
        async with self.db.sessions.begin() as session:
            row = await self.checked(session, transfer_id, claim, policy=False)
            if row.state == "completed":
                return
            job = await session.get(Job, claim.id)
            assert job is not None
            row.state = (
                "queued" if error.retryable and job.attempts < job.max_attempts else "failed"
            )
            row.error_code, row.bytes_per_second = error.code, 0
            audit(session, "download.attempt_failed", row.actor_id, row.id, error_code=error.code)

    async def action(
        self,
        transfer_id: uuid.UUID,
        data: TransferAction,
        current: Principal,
        *,
        existing: AsyncSession | None = None,
    ) -> Transfer:
        async with self.planning.catalogue.write(existing) as session:
            initial = await session.get(Transfer, transfer_id)
            if initial is None:
                raise AppError(404, "not_found", "Download not found.")
            profile = await self.planning.profile(session, initial.profile_id, current, owner=True)
            plan = await session.get(DownloadPlan, initial.plan_id, with_for_update=True)
            assert plan is not None
            if data.action == "resume":
                candidate = await self.check_plan(session, plan, profile, accepted=True)
                resource_id = data.resource_id or initial.resource_id or initial.torrent_resource_id
                assert resource_id
                resource = await self.resource(session, resource_id, candidate)
            row = await session.get(
                Transfer, transfer_id, with_for_update=True, populate_existing=True
            )
            assert row is not None
            if row.version != data.version:
                raise conflict()
            if row.state == "completed":
                raise conflict("download_completed")
            job = await session.get(Job, row.job_id, with_for_update=True) if row.job_id else None
            if data.action == "resume":
                if row.state not in {"paused", "failed"} and not (job and job.state == "failed"):
                    raise conflict("download_not_resumable")
                stage, library = await self.roots(session)
                capacity = row.size_bytes + (
                    resource.boundary_bytes if isinstance(resource, TorrentResource) else 0
                )
                await self.reserve(session, stage, library, capacity, row.id)
                row.state, row.error_code, row.reservation_bytes = "queued", None, capacity
                if data.resource_id:
                    if row.protocol == "torrent":
                        row.torrent_resource_id = data.resource_id
                    else:
                        row.resource_id = data.resource_id
                row.version += 1
                await self.new_job(session, row)
            else:
                if data.resource_id:
                    raise AppError(
                        422, "invalid_action", "A resource may only be supplied when resuming."
                    )
                if data.action == "discard_partial":
                    if row.state not in {"cancelled", "paused", "failed"}:
                        raise conflict("download_not_stopped")
                    partial_root = await session.get(StorageRoot, row.staging_root_id)
                    assert partial_root is not None
                    with self.storage.root(partial_root) as fd, file_lock(fd, f"lock-{row.id}"):
                        if row.protocol == "torrent":
                            from media_platform.torrent_storage import clear

                            task = await session.get(TorrentTask, row.id, with_for_update=True)
                            assert task
                            clear(fd, task)
                            task.network_complete, task.stopped_at, task.resumed_bytes = (
                                False,
                                None,
                                0,
                            )
                        try:
                            part = open_file(fd, f"{row.id}.part")
                        except FileNotFoundError:
                            pass
                        else:
                            os.close(part)
                            os.unlink(f"{row.id}.part", dir_fd=fd)
                            os.fsync(fd)
                    row.bytes_downloaded, row.etag, row.reservation_bytes = 0, None, 0
                else:
                    if row.state == "cancelled":
                        raise conflict("download_cancelled")
                    if job and job.state in {"queued", "running"}:
                        if job.state == "running":
                            await self.queue._end_attempt(session, job, "cancelled", "cancelled")
                        job.state, job.lease_token, job.lease_until, job.worker_id = (
                            "cancelled",
                            None,
                            None,
                            None,
                        )
                        job.finished_at = await session.scalar(select(func.clock_timestamp()))
                    row.state = "paused" if data.action == "pause" else "cancelled"
                    if row.state == "cancelled":
                        row.reservation_bytes = 0
                row.version += 1
                row.bytes_per_second = 0
            audit(session, "download." + data.action, current.user.id, row.id)
            return row

    async def view(self, session: AsyncSession, row: Transfer) -> TransferView:
        view = TransferView.model_validate(row)
        job = await session.get(Job, row.job_id) if row.job_id else None
        if job:
            view.attempts, view.job_state = job.attempts, job.state
            if view.state not in {"completed", "paused", "cancelled", "failed"} and job.state in {
                "failed",
                "queued",
            }:
                view.state, view.error_code, view.bytes_per_second = job.state, job.error_code, 0
        if view.state == "queued":
            plan = await session.get(DownloadPlan, row.plan_id)
            assert plan
            episode = await session.get(CatalogueEpisode, plan.episode_id)
            assert episode
            first = await head(session, row.profile_id, episode.title_id)
            if first and first["transfer_id"] != row.id:
                view.waiting_for_episode_id = first["episode_id"]
                view.waiting_for_label = first["order_label"]
        return view

    @asynccontextmanager
    async def transfer_slot(self, transfer_id: uuid.UUID, claim: Claim) -> AsyncIterator[None]:
        # A cancelled/expired job can briefly leave a child unwinding. Fence actual
        # HTTP/native execution as well as logical admission, across all processes.
        async with self.db.sessions.begin() as session:
            row = await self.checked(session, transfer_id, claim)
            stage = await session.get(StorageRoot, row.staging_root_id)
            plan = await session.get(DownloadPlan, row.plan_id)
            assert stage and plan
            episode = await session.get(CatalogueEpisode, plan.episode_id)
            assert episode
            name = f"series-{row.profile_id}-{episode.title_id}.lock"
        with self.storage.root(stage) as fd:
            while True:
                lock = file_lock(fd, name)
                try:
                    lock.__enter__()
                    break
                except DownloadError as error:
                    if error.code != "transfer_busy":
                        raise
                    await self.checkpoint(transfer_id, claim)
                    await asyncio.sleep(0.25)
            try:
                await self.checkpoint(transfer_id, claim)
                yield
            finally:
                lock.__exit__(None, None, None)
