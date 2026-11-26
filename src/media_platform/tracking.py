"""Durable polling, explicit monitoring grants and profile-scoped notification events."""

import json
import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from media_platform.audit import audit
from media_platform.catalogue import conflict, fingerprint, lock_key
from media_platform.config import Settings
from media_platform.db import Database
from media_platform.download_schemas import ExecutePlan, ResourceCreate
from media_platform.downloads import Downloads
from media_platform.errors import AppError
from media_platform.jobs import Claim
from media_platform.models import (
    CatalogueEpisode,
    CataloguePart,
    DownloadPlan,
    EpisodeMapping,
    HttpResource,
    Job,
    Notification,
    Profile,
    ProviderBudget,
    ProviderFeed,
    ReleaseCandidate,
    SourceRecord,
    StorageRoot,
    TorrentResource,
    TrackingEpisode,
    Transfer,
    User,
    Watch,
)
from media_platform.planning_schemas import PlanCreate, PolicyRules, ReleaseInput
from media_platform.policy import dub_rank
from media_platform.provider_http import validate_endpoint
from media_platform.security import Principal, digest
from media_platform.storage import DownloadError
from media_platform.tracking_schemas import FeedSet, FeedState, Manifest, WatchSet

CAPABILITIES = {
    "adapter": "manifest_v1",
    "adapters": {
        "manifest_v1": "configured_manifest",
        "aniliberty_v1": "reviewed_official_release_torrent_file",
    },
    "search": False,
    "details": True,
    "episodes": True,
    "release_candidates": True,
    "http_resources": True,
    "conditional_polling": True,
    "health": True,
    "torrent_resolution": "v1_metainfo_and_explicit_peers_or_permitted_http_trackers",
    "dub_evidence": "explicitly_trusted_publisher_only",
}


class Tracking:
    def __init__(self, db: Database, settings: Settings):
        self.db, self.settings = db, settings
        self.downloads = Downloads(db, settings)
        self.planning = self.downloads.planning
        self.catalogue = self.planning.catalogue

    async def set_feed(
        self, data: FeedSet, actor: uuid.UUID | None, *, transaction: AsyncSession | None = None
    ) -> ProviderFeed:
        validate_endpoint(data.endpoint.get_secret_value(), self.settings)
        endpoint = data.endpoint.get_secret_value()
        if data.adapter == "aniliberty_v1":
            from media_platform.aniliberty import validate_selection_endpoint

            for selection in data.reviewed_selections:
                validate_selection_endpoint(endpoint, selection)
            endpoint = json.dumps(
                {
                    "endpoint": endpoint,
                    "selections": [
                        selection.model_dump(mode="json") for selection in data.reviewed_selections
                    ],
                }
            )
            if len(endpoint.encode("ascii")) > 1048576:
                raise AppError(
                    422,
                    "provider_selection_limit",
                    "Reduce the reviewed episode/file selection to fit the private configuration limit.",
                )
        async with self.catalogue.write(transaction) as session:
            await lock_key(session, "feed-config|" + str(data.record_id))
            row = await session.scalar(
                select(ProviderFeed)
                .where(ProviderFeed.record_id == data.record_id)
                .with_for_update()
            )
            if (row.version if row else 0) != data.version:
                raise conflict()
            record = await session.get(SourceRecord, data.record_id)
            if record is None:
                raise AppError(404, "not_found", "Source record not found.")
            if data.adapter == "aniliberty_v1" and (
                not data.reviewed_selections
                or record.provider != "aniliberty"
                or record.source_id != str(data.reviewed_selections[0].release_id)
            ):
                raise conflict("provider_identity_mismatch")
            stage, _ = await self.downloads.roots(session)
            now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
            if row is None:
                row = ProviderFeed(record_id=record.id, provider=record.provider)
                session.add(row)
            for key, value in data.model_dump(
                exclude={"record_id", "version", "endpoint", "anime_selection", "anime_selections"}
            ).items():
                setattr(row, key, value)
            row.version = data.version + 1
            row.staging_root_id = stage.id
            row.endpoint_name = f"feed-{uuid.uuid4()}.secret"
            row.endpoint_hash = self.downloads.storage.secret_write(
                stage, row.endpoint_name, endpoint
            )
            row.cache_name = row.cache_hash = row.etag = row.last_modified = None
            row.last_success_at = None
            row.error_code, row.failures = None, 0
            row.next_check_at = max(row.next_check_at, now) if data.version else now
            await session.execute(
                insert(ProviderBudget)
                .values(provider=record.provider, next_allowed_at=now)
                .on_conflict_do_nothing()
            )
            await session.flush()
            audit(session, "tracking.feed_configured", actor, row.id, version=row.version)
            return row

    async def feed_state(
        self,
        feed_id: uuid.UUID,
        data: FeedState,
        actor: uuid.UUID,
        *,
        transaction: AsyncSession | None = None,
    ) -> ProviderFeed:
        async with self.catalogue.write(transaction) as session:
            row = await session.get(ProviderFeed, feed_id, with_for_update=True)
            if row is None:
                raise AppError(404, "not_found", "Feed not found.")
            if row.version != data.version:
                raise conflict()
            row.enabled, row.version = data.enabled, row.version + 1
            # Re-enabling cannot bypass an outstanding Retry-After deadline.
            audit(session, "tracking.feed_state", actor, row.id, enabled=row.enabled)
            return row

    async def set_watch(
        self,
        profile_id: uuid.UUID,
        data: WatchSet,
        current: Principal,
        *,
        existing: AsyncSession | None = None,
    ) -> Watch:
        async with self.catalogue.write(existing) as session:
            profile = await self.planning.profile(session, profile_id, current, owner=True)
            feed = await session.get(ProviderFeed, data.feed_id)
            if feed is None:
                raise AppError(404, "not_found", "Feed not found.")
            resolution = await self.catalogue._resolve(session, feed.record_id)
            if resolution.status != "confirmed" or resolution.title_id != data.title_id:
                raise conflict("confirmed_title_required")
            row = await session.scalar(
                select(Watch).where(
                    Watch.profile_id == profile.id, Watch.record_id == feed.record_id
                )
            )
            if (row.version if row else 0) != data.version:
                raise conflict()
            if row is not None and "monitoring_mode" not in data.model_fields_set:
                data = data.model_copy(update={"monitoring_mode": row.monitoring_mode})
            baseline = None
            if row is None or row.monitoring_mode != data.monitoring_mode:
                baseline = await self.capture_baseline(
                    session, feed, data.title_id, resolution.part_id
                )
            now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
            if row is None:
                row = Watch(profile_id=profile.id, record_id=feed.record_id)
                session.add(row)
            for key, value in data.model_dump(exclude={"version"}).items():
                setattr(row, key, value)
            row.owner_id, row.version = current.user.id, data.version + 1
            if baseline is not None:
                row.baseline, row.cutoff_at = baseline, None if baseline.get("pending") else now
            row.next_check_at = now
            await session.flush()
            audit(session, "tracking.watch_set", current.user.id, row.id, automatic=row.automatic)
            return row

    async def capture_baseline(
        self,
        session: AsyncSession,
        feed: ProviderFeed,
        title_id: uuid.UUID,
        part_id: uuid.UUID | None,
    ) -> dict[str, Any]:
        now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
        if (
            not feed.last_success_at
            or feed.error_code
            or not feed.cache_name
            or not feed.cache_hash
            or not feed.enabled
            or feed.permission_expires_at <= now
        ):
            return {"pending": True}
        root = await session.get(StorageRoot, feed.staging_root_id)
        assert root
        manifest = Manifest.model_validate_json(
            self.downloads.storage.secret_read(
                root, feed.cache_name, feed.cache_hash, self.settings.provider_max_bytes * 6
            )
        )
        if now - manifest.observation.observed_at > timedelta(hours=24):
            return {"pending": True}
        available = {
            r.source_episode_id for r in manifest.releases if r.availability == "available"
        }
        query = select(CataloguePart.id).where(CataloguePart.title_id == title_id)
        if part_id:
            query = query.where(CataloguePart.id == part_id)
        numbers = {str(i): 0 for i in (await session.scalars(query)).all()}
        episodes = []
        await lock_key(session, "dub-registry")
        for source_id in sorted(available):
            try:
                _, binding = await self.planning._binding(session, feed.record_id, source_id)
            except AppError:
                continue
            episode = await session.get(CatalogueEpisode, uuid.UUID(binding["episode_id"]))
            assert episode
            if episode.title_id != title_id or (part_id and episode.part_id != part_id):
                continue
            episodes.append(str(episode.id))
            numbers[str(episode.part_id)] = max(
                numbers.get(str(episode.part_id), 0), episode.number
            )
        return {
            "pending": False,
            "episodes": episodes,
            "source_episodes": sorted(available),
            "part_numbers": numbers,
        }

    async def fence(self, session: AsyncSession, claim: Claim) -> None:
        job = await session.get(Job, claim.id, with_for_update=True, populate_existing=True)
        now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
        if (
            job is None
            or job.state != "running"
            or job.lease_token != claim.token
            or job.lease_until is None
            or job.lease_until <= now
        ):
            raise DownloadError("lease_lost")

    async def schedule(self) -> int:
        count = 0
        async with self.db.sessions.begin() as session:
            await lock_key(session, "tracking-scheduler")
            now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
            busy = set(
                (
                    await session.scalars(
                        select(ProviderFeed.provider)
                        .join(Job, Job.id == ProviderFeed.job_id)
                        .where(Job.state.in_(["queued", "running"]))
                    )
                ).all()
            )
            feeds = (
                await session.scalars(
                    select(ProviderFeed)
                    .where(
                        ProviderFeed.enabled,
                        ProviderFeed.permission_expires_at > now,
                        ProviderFeed.next_check_at <= now,
                    )
                    .order_by(ProviderFeed.next_check_at, ProviderFeed.id)
                    .limit(100)
                    .with_for_update()
                )
            ).all()
            for feed in feeds:
                budget = await session.get(ProviderBudget, feed.provider)
                if feed.provider in busy or (budget and budget.next_allowed_at > now):
                    continue
                await self._job(session, feed, "provider.poll", "feed_id")
                feed.next_check_at = now + timedelta(seconds=feed.interval_seconds)
                busy.add(feed.provider)
                count += 1
            watches = (
                await session.scalars(
                    select(Watch)
                    .where(Watch.enabled, Watch.next_check_at <= now)
                    .order_by(Watch.next_check_at, Watch.id)
                    .limit(100)
                    .with_for_update()
                )
            ).all()
            for watch in watches:
                job = await session.get(Job, watch.job_id) if watch.job_id else None
                if job and job.state in {"queued", "running"}:
                    continue
                await self._job(session, watch, "tracker.reconcile", "watch_id")
                watch.next_check_at = now + timedelta(seconds=30)
                count += 1
        return count

    @staticmethod
    async def _job(session: AsyncSession, row: ProviderFeed | Watch, kind: str, key: str) -> None:
        payload = {key: str(row.id), "version": row.version}
        job = Job(
            kind=kind,
            payload=payload,
            scope=kind + ":" + str(row.id),
            idempotency_key=str(uuid.uuid4()),
            fingerprint=fingerprint(payload),
            priority=-5,
            max_attempts=3,
        )
        session.add(job)
        await session.flush()
        row.job_id = job.id

    async def apply_manifest(
        self, session: AsyncSession, feed: ProviderFeed, manifest: Manifest
    ) -> int:
        record = await session.get(SourceRecord, feed.record_id)
        assert record is not None
        if (
            manifest.observation.provider != feed.provider
            or manifest.observation.source_id != record.source_id
        ):
            raise DownloadError("provider_identity_changed")
        now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
        if now - manifest.observation.observed_at > timedelta(hours=24):
            raise DownloadError("provider_snapshot_expired")
        if any(r.valid_until <= now for r in manifest.releases):
            raise DownloadError("provider_snapshot_expired")
        record = await self.catalogue.ingest(manifest.observation, None, transaction=session)
        pending = 0
        for release in manifest.releases:
            try:
                _, binding = await self.planning._binding(
                    session, record.id, release.source_episode_id
                )
            except AppError:
                pending += 1
                continue
            existing = await session.scalar(
                select(ReleaseCandidate).where(
                    ReleaseCandidate.record_id == record.id,
                    ReleaseCandidate.source_episode_id == release.source_episode_id,
                    ReleaseCandidate.release_id == release.release_id,
                )
            )
            values = release.model_dump(
                mode="json",
                exclude={
                    "url",
                    "url_expires_at",
                    "torrent_metainfo_base64",
                    "torrent_peers",
                    "torrent_use_trackers",
                    "torrent_expires_at",
                },
            )
            if not feed.trust_release_metadata:
                values["quality_evidence"] = "unknown"
                for track in values["audio"] + values["subtitles"]:
                    for key in tuple(track):
                        if key.endswith("_evidence"):
                            track[key] = "unknown"
            candidate = await self.planning.ingest_release(
                ReleaseInput(
                    **values,
                    record_id=record.id,
                    version=existing.version if existing else 0,
                    **{
                        k: binding[k]
                        for k in (
                            "observation_revision",
                            "mapping_version",
                            "episode_mapping_version",
                        )
                    },
                ),
                None,
                transaction=session,
            )
            if release.url and release.url_expires_at and release.url_expires_at > now:
                # Unsupported/non-executable candidates remain visible without a resource.
                try:
                    self.downloads.executable(ReleaseInput.model_validate(candidate.payload))
                except DownloadError:
                    continue
                previous = await session.scalar(
                    select(HttpResource).where(
                        HttpResource.candidate_id == candidate.id,
                        HttpResource.candidate_fingerprint == candidate.fingerprint,
                        HttpResource.secret_fingerprint == digest(release.url.get_secret_value()),
                        HttpResource.expires_at == release.url_expires_at,
                    )
                )
                if previous is None:
                    await self.downloads.add_resource(
                        ResourceCreate(
                            candidate_id=candidate.id,
                            candidate_version=candidate.version,
                            url=release.url,
                            expires_at=release.url_expires_at,
                        ),
                        None,
                        transaction=session,
                    )
            if (
                self.settings.torrent_enabled
                and release.torrent_metainfo_base64
                and release.torrent_expires_at
                and release.torrent_expires_at > now
            ):
                from media_platform.torrent_schemas import TorrentResourceCreate
                from media_platform.torrents import Torrents

                try:
                    self.downloads.executable(ReleaseInput.model_validate(candidate.payload))
                except DownloadError:
                    continue
                resource_input = TorrentResourceCreate(
                    candidate_id=candidate.id,
                    candidate_version=candidate.version,
                    metainfo_base64=release.torrent_metainfo_base64,
                    peers=release.torrent_peers,
                    use_trackers=release.torrent_use_trackers,
                    expires_at=release.torrent_expires_at,
                )
                secret_hash = digest(
                    json.dumps(Torrents.document(resource_input), ensure_ascii=True)
                )
                previous_torrent = await session.scalar(
                    select(TorrentResource).where(
                        TorrentResource.candidate_id == candidate.id,
                        TorrentResource.candidate_fingerprint == candidate.fingerprint,
                        TorrentResource.secret_fingerprint == secret_hash,
                        TorrentResource.expires_at == release.torrent_expires_at,
                        TorrentResource.retired.is_(False),
                    )
                )
                if previous_torrent is None:
                    await Torrents(self.db, self.settings).add_resource(
                        resource_input, None, transaction=session
                    )
        # Absence from a manifest is not a withdrawal. Publishers must send an explicit
        # withdrawn state; older omitted evidence expires by its own bounded validity.
        return pending

    async def notify(
        self,
        session: AsyncSession,
        watch: Watch,
        kind: str,
        key: str,
        episode_id: uuid.UUID | None = None,
        **details: Any,
    ) -> None:
        if watch.notifications:
            if kind in {"download_completed", "download_failed"} and details.get("transfer_id"):
                from media_platform.download_notices import record_notice

                transfer = await session.get(Transfer, uuid.UUID(details["transfer_id"]))
                assert transfer and transfer.profile_id == watch.profile_id
                await record_notice(session, transfer, kind, watch.id)
                return
            await session.execute(
                insert(Notification)
                .values(
                    profile_id=watch.profile_id,
                    watch_id=watch.id,
                    event_key=key,
                    kind=kind,
                    episode_id=episode_id,
                    details=details,
                )
                .on_conflict_do_nothing(constraint="uq_notification_event")
            )

    async def reconcile(self, watch_id: uuid.UUID, claim: Claim) -> dict[str, Any]:
        async with self.catalogue.write() as session:
            initial = await session.get(Watch, watch_id)
            if initial is None:
                raise DownloadError("watch_missing")
            # Feed -> owner -> profile -> watch -> plan/registry/source -> transfer -> job.
            # Feed configuration never locks profiles. Network I/O holds none of these locks.
            feed = await session.get(ProviderFeed, initial.feed_id, with_for_update={"read": True})
            user = await session.get(User, initial.owner_id, with_for_update={"read": True})
            profile = await session.get(Profile, initial.profile_id, with_for_update=True)
            watch = await session.get(Watch, watch_id, with_for_update=True, populate_existing=True)
            assert watch and feed
            if (
                not watch.enabled
                or watch.version != claim.payload["version"]
                or watch.job_id != claim.id
                or user is None
                or not user.active
                or profile is None
                or profile.owner_id != watch.owner_id
            ):
                return {"status": "inactive"}
            now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
            resolution = await self.catalogue._resolve(session, watch.record_id)
            if resolution.status != "confirmed" or resolution.title_id != watch.title_id:
                await self.notify(
                    session, watch, "mapping_required", "mapping:" + str(watch.version)
                )
                await session.execute(
                    delete(TrackingEpisode).where(TrackingEpisode.watch_id == watch.id)
                )
                await self.fence(session, claim)
                return {"status": "mapping_required"}
            if feed.error_code or not feed.enabled or feed.permission_expires_at <= now:
                await self.notify(
                    session,
                    watch,
                    "provider_unavailable",
                    "provider:" + str(feed.version) + ":" + str(feed.last_success_at),
                    code=feed.error_code or "provider_disabled_or_permission_expired",
                )
            if feed.pending_mappings:
                await self.notify(
                    session,
                    watch,
                    "mapping_required",
                    "episodes:" + str(resolution.observation_revision),
                )
            if watch.baseline.get("pending"):
                baseline = await self.capture_baseline(
                    session, feed, watch.title_id, resolution.part_id
                )
                if not baseline.get("pending"):
                    watch.baseline, watch.cutoff_at = baseline, now
            title = await self.catalogue.title(session, watch.title_id)
            effective = await self.planning.effective_policy(session, profile, title)
            query = select(CatalogueEpisode).where(CatalogueEpisode.title_id == watch.title_id)
            if resolution.part_id:
                query = query.where(CatalogueEpisode.part_id == resolution.part_id)
            episodes = (
                await session.scalars(
                    query.order_by(CatalogueEpisode.part_id, CatalogueEpisode.number).limit(201)
                )
            ).all()
            if len(episodes) > 200:
                raise DownloadError("tracking_episode_limit")
            await session.execute(
                delete(TrackingEpisode).where(
                    TrackingEpisode.watch_id == watch.id,
                    TrackingEpisode.episode_id.not_in([e.id for e in episodes]),
                )
            )
            await lock_key(session, "dub-registry")
            for episode in episodes:
                await self._episode(session, watch, profile, feed, episode, effective, now)
            await self.fence(session, claim)
            return {"status": "reconciled", "episodes": len(episodes)}

    async def monitored(
        self, session: AsyncSession, watch: Watch, episode: CatalogueEpisode
    ) -> bool:
        if watch.monitoring_mode == "existing_and_future":
            return True
        baseline = watch.baseline
        if baseline.get("pending") or str(episode.part_id) not in baseline.get("part_numbers", {}):
            return False
        existing = str(episode.id) in baseline.get("episodes", []) or (
            episode.number <= baseline.get("part_numbers", {}).get(str(episode.part_id), -1)
        )
        if not existing:
            sources = (
                await session.scalars(
                    select(EpisodeMapping.source_episode_id).where(
                        EpisodeMapping.record_id == watch.record_id,
                        EpisodeMapping.episode_id == episode.id,
                    )
                )
            ).all()
            existing = bool(set(sources) & set(baseline.get("source_episodes", [])))
        return existing if watch.monitoring_mode == "existing_only" else not existing

    async def _episode(
        self,
        session: AsyncSession,
        watch: Watch,
        profile: Profile,
        feed: ProviderFeed,
        episode: CatalogueEpisode,
        effective: dict[str, Any],
        now: Any,
    ) -> None:
        monitored = await self.monitored(session, watch, episode)
        choices = await self.planning._choices(session, episode.id, effective, None)
        selected = next((c for c in choices if c["eligible"]), None)
        candidates = (
            await session.scalars(
                select(ReleaseCandidate).where(
                    ReleaseCandidate.record_id == watch.record_id,
                    ReleaseCandidate.episode_id == episode.id,
                    ReleaseCandidate.valid_until > now,
                )
            )
        ).all()
        current_candidates = []
        for candidate in candidates:
            try:
                _, binding = await self.planning._binding(
                    session, candidate.record_id, candidate.source_episode_id
                )
            except AppError:
                continue
            if binding == candidate.binding:
                current_candidates.append(candidate)
        available = any(c.payload["availability"] == "available" for c in current_candidates)
        announced = any(c.payload["availability"] == "announced" for c in current_candidates)
        history = (
            await session.execute(
                select(Transfer, DownloadPlan)
                .join(DownloadPlan, DownloadPlan.id == Transfer.plan_id)
                .where(Transfer.profile_id == profile.id, DownloadPlan.episode_id == episode.id)
                .order_by(Transfer.created_at.desc(), Transfer.id)
            )
        ).all()
        completed = next((t for t, p in history if t.state == "completed"), None)
        existing = next((t for t, p in history if t.state != "completed"), None)
        status = (
            "downloaded"
            if completed
            else "download_in_progress"
            if existing
            else "available"
            if available
            else "announced"
            if announced
            else "unknown"
        )
        details: dict[str, Any] = {
            "monitored": monitored,
            "available": available,
            "announced": announced,
            "eligible": selected is not None,
            "missing": completed is None,
            "candidate_id": selected["candidate_id"] if selected else None,
            "rejections": sorted({r for c in choices for r in c["reasons"]}),
            "transfer_id": str(completed.id)
            if completed
            else str(existing.id)
            if existing
            else None,
        }
        for kind, present in (
            ("episode_announced", announced),
            ("episode_available", available),
            ("matching_release_available", selected is not None),
        ):
            if present and monitored:
                await self.notify(session, watch, kind, kind + ":" + str(episode.id), episode.id)
        for transfer, plan in history:
            job = await session.get(Job, transfer.job_id) if transfer.job_id else None
            state = (
                "failed"
                if job and job.state == "failed" and transfer.state != "completed"
                else transfer.state
            )
            if monitored and state in {"completed", "failed"}:
                await self.notify(
                    session,
                    watch,
                    "download_" + state,
                    f"download:{transfer.id}:{transfer.version}:{state}",
                    episode.id,
                    transfer_id=str(transfer.id),
                    code=transfer.error_code or (job.error_code if job else None),
                )
            if existing and transfer.id == existing.id:
                status = "download_" + state
                if completed:
                    details["upgrade_transfer_id"] = str(existing.id)
                    details["upgrade_state"] = state
                    details["upgrade_error_code"] = transfer.error_code or (
                        job.error_code if job else None
                    )
        if completed:
            status = "downloaded"
            from media_platform.models import LibraryAsset

            retained_assets = [
                await session.get(LibraryAsset, t.asset_id)
                for t, p in history
                if t.state == "completed"
            ]
            present = any(
                a and a.integrity_state not in {"missing", "corrupt", "unsafe"}
                for a in retained_assets
            )
            details["library_checked"] = any(
                a and a.checked_at is not None for a in retained_assets
            )
            if not present:
                status = "library_attention_required"
                details["missing"] = True
                details["library_states"] = sorted(
                    {a.integrity_state if a else "missing" for a in retained_assets}
                )
        elif not monitored and not existing:
            status = "outside_monitoring_scope"
        rules = PolicyRules.model_validate(effective["rules"])
        upgrade = False
        if (
            completed
            and not existing
            and selected
            and monitored
            and rules.audio_mode in {"upgrade_later", "custom_priority"}
            and not details["missing"]
        ):
            retained = [(t, p) for t, p in history if t.state == "completed"]
            best_rank = min(dub_rank(rules, p.snapshot["selected"]["audio"]) for t, p in retained)
            proposed_rank = dub_rank(rules, selected["audio"])
            same_version = any(
                selected["candidate_id"] == str(p.candidate_id)
                and selected["dependencies"]["candidate_fingerprint"]
                == p.snapshot["selected"]["dependencies"]["candidate_fingerprint"]
                for t, p in retained
            )
            upgrade = proposed_rank < best_rank and not same_version
            if upgrade:
                details["dub_upgrade"] = {
                    "candidate_id": selected["candidate_id"],
                    "current_rank": best_rank,
                    "proposed_rank": proposed_rank,
                    "automatic": rules.automatic_upgrades,
                    "retained_asset_ids": [str(t.asset_id) for t, p in retained],
                }
                await self.notify(
                    session,
                    watch,
                    "dub_upgrade_available",
                    "upgrade:"
                    + str(episode.id)
                    + ":"
                    + selected["candidate_id"]
                    + ":"
                    + str(proposed_rank)
                    + ":"
                    + fingerprint(effective),
                    episode.id,
                    **details["dub_upgrade"],
                )
        # A failed/cancelled/paused transfer is an explicit stop, not permission to create
        # another download. A strictly better DUB may create a separate transfer only
        # after a verified base import and explicit automatic-upgrade authorization.
        if (
            (not history or (upgrade and rules.automatic_upgrades))
            and selected
            and monitored
            and watch.automatic
            and effective["rules"]["automatic_enabled"]
            and feed.enabled
            and feed.permission_expires_at > now
            and not feed.error_code
            and feed.last_success_at is not None
        ):
            resource = await self.downloads.find_resource(session, selected)
            if resource:
                try:
                    async with session.begin_nested():
                        plan = await self.planning.build_plan(
                            session,
                            profile,
                            PlanCreate(
                                profile_id=profile.id, episode_id=episode.id, mode="automatic"
                            ),
                            "tracker:"
                            + fingerprint(
                                {
                                    "watch": str(watch.id),
                                    "version": watch.version,
                                    "episode": str(episode.id),
                                    "selected": selected["dependencies"],
                                }
                            ),
                            watch.owner_id,
                        )
                        if plan.state != "authorized":
                            raise DownloadError("automatic_plan_blocked")
                        transfer = await self.downloads.enqueue(
                            session,
                            plan,
                            profile,
                            ExecutePlan(
                                plan_id=plan.id, version=plan.version, resource_id=resource
                            ),
                        )
                        if upgrade:
                            details["upgrade_transfer_id"] = str(transfer.id)
                        else:
                            status, details["transfer_id"] = "download_queued", str(transfer.id)
                        await self.notify(
                            session,
                            watch,
                            "dub_upgrade_started" if upgrade else "download_started",
                            "started:" + str(transfer.id),
                            episode.id,
                            transfer_id=str(transfer.id),
                        )
                except DownloadError as error:
                    details["execution_blocked"] = error.code
                    await self.notify(
                        session,
                        watch,
                        "download_blocked",
                        "blocked:" + str(episode.id) + ":" + error.code,
                        episode.id,
                        code=error.code,
                    )
            else:
                details["execution_blocked"] = "http_resource_required"
        await session.execute(
            insert(TrackingEpisode)
            .values(
                watch_id=watch.id,
                episode_id=episode.id,
                status=status,
                details=details,
                updated_at=now,
            )
            .on_conflict_do_update(
                index_elements=[TrackingEpisode.watch_id, TrackingEpisode.episode_id],
                set_={"status": status, "details": details, "updated_at": now},
            )
        )
