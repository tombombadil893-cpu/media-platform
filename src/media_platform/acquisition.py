"""Interactive acquisition facade. Identity, policy and execution remain core decisions."""

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from media_platform.acquisition_schemas import DiscoverySearch, Selection, WatchChange
from media_platform.batches import Batches
from media_platform.catalogue import conflict
from media_platform.config import Settings
from media_platform.db import Database
from media_platform.download_schemas import ExecutePlan, TransferView
from media_platform.errors import AppError
from media_platform.models import (
    CatalogueEpisode,
    CataloguePart,
    DownloadPlan,
    ProviderFeed,
    SourceRecord,
    TitleMapping,
    Transfer,
    Watch,
)
from media_platform.planning_schemas import ChallengeResult, PlanCreate, PlanVersion, PlanView
from media_platform.security import Principal
from media_platform.tracking import Tracking
from media_platform.tracking_schemas import WatchSet, WatchView


class Acquisition:
    def __init__(self, db: Database, settings: Settings):
        self.db, self.settings = db, settings
        self.batches = Batches(db, settings)
        self.downloads = self.batches.downloads
        self.planning = self.downloads.planning
        self.tracking = Tracking(db, settings)

    async def search(
        self, profile_id: uuid.UUID, data: DiscoverySearch, current: Principal
    ) -> dict[str, Any]:
        async with self.db.sessions() as session:
            await self.planning.profile(session, profile_id, current, owner=True)
        if data.provider == "local":
            return await self.planning.catalogue.search(data.query, 10)
        from media_platform.discovery import discover

        result = await discover(self.settings, data.query)
        # Only an exact provider record ID can link a result to a reviewed local
        # identity. Neither fuzzy title scores nor provider names establish it.
        async with self.db.sessions() as session:
            await self.planning.profile(session, profile_id, current, owner=True)
            for entry in result["results"]:
                record = await session.scalar(
                    select(SourceRecord).where(
                        SourceRecord.provider == "aniliberty",
                        SourceRecord.source_id == str(entry["release_id"]),
                    )
                )
                entry["title_id"] = None
                entry["mapping_status"] = "review_required"
                if record:
                    resolution = await self.planning.catalogue._resolve(session, record.id)
                    if resolution.status == "confirmed":
                        entry["title_id"] = str(resolution.title_id)
                        entry["mapping_status"] = "confirmed_title_only"
        return result

    async def title(
        self, profile_id: uuid.UUID, title_id: uuid.UUID, current: Principal, offset: int = 0
    ) -> dict[str, Any]:
        async with self.db.sessions() as session:
            await self.planning.profile(session, profile_id, current, owner=True)
            title = await self.planning.catalogue.title(session, title_id)
            rows = list(
                await session.execute(
                    select(CatalogueEpisode, CataloguePart)
                    .join(CataloguePart, CataloguePart.id == CatalogueEpisode.part_id)
                    .where(CatalogueEpisode.title_id == title_id)
                    .order_by(
                        CataloguePart.season,
                        CataloguePart.number,
                        CataloguePart.id,
                        CatalogueEpisode.number,
                        CatalogueEpisode.id,
                    )
                    .offset(offset)
                    .limit(11)
                )
            )
            # Feeds are listed only after checking the current mapping, including
            # observation revisions; a retained target ID alone is not confirmation.
            feeds = []
            for feed in (
                await session.scalars(
                    select(ProviderFeed)
                    .join(TitleMapping, TitleMapping.record_id == ProviderFeed.record_id)
                    .where(TitleMapping.title_id == title_id, TitleMapping.state == "confirmed")
                    .order_by(ProviderFeed.id)
                )
            ).all():
                resolution = await self.planning.catalogue._resolve(session, feed.record_id)
                if resolution.status == "confirmed" and resolution.title_id == title_id:
                    feeds.append(
                        {
                            "id": str(feed.id),
                            "provider": feed.provider,
                            "enabled": feed.enabled,
                            "error": feed.error_code,
                            "part_id": str(resolution.part_id) if resolution.part_id else None,
                        }
                    )
            return {
                "id": str(title.id),
                "name": title.name,
                "year": title.year,
                "episodes": [
                    {
                        "id": str(e.id),
                        "number": str(e.number),
                        "kind": p.kind,
                        "part": p.name,
                        "season": p.season,
                        "part_number": p.number,
                    }
                    for e, p in rows[:10]
                ],
                "next_offset": offset + 10 if len(rows) > 10 else None,
                "feeds": feeds,
            }

    async def options(
        self, profile_id: uuid.UUID, episode_id: uuid.UUID, current: Principal
    ) -> dict[str, Any]:
        return await self.planning.preview(profile_id, episode_id, current)

    async def select(
        self, profile_id: uuid.UUID, data: Selection, key: str, current: Principal
    ) -> dict[str, Any]:
        async with self.planning.catalogue.write() as session:
            profile = await self.planning.profile(session, profile_id, current, owner=True)
            existing = await self.batches.existing(session, profile_id, data.episode_id)
            if existing:
                return {
                    "existing_transfer": TransferView.model_validate(
                        await self.downloads.view(session, existing)
                    ).model_dump(mode="json")
                }
            plan = await self.planning.build_plan(
                session,
                profile,
                PlanCreate(
                    profile_id=profile_id,
                    episode_id=data.episode_id,
                    candidate_id=data.candidate_id,
                    mode="manual",
                ),
                key,
                current.user.id,
            )
            return {"plan": PlanView.model_validate(plan).model_dump(mode="json")}

    async def challenge(
        self, profile_id: uuid.UUID, plan_id: uuid.UUID, version: int, current: Principal
    ) -> ChallengeResult:
        async with self.db.sessions() as session:
            await self.planning.profile(session, profile_id, current, owner=True)
            plan = await session.get(DownloadPlan, plan_id)
            if not plan or plan.profile_id != profile_id:
                raise AppError(404, "not_found", "Plan not found.")
        return await self.planning.challenge(plan_id, PlanVersion(version=version), current)

    async def confirm(
        self,
        profile_id: uuid.UUID,
        plan_id: uuid.UUID,
        version: int,
        token_hash: str,
        current: Principal,
    ) -> TransferView:
        # Confirmation and queue creation commit together. There is no crash window
        # leaving an authorized plan without its requested acquisition.
        failure = None
        result = None
        async with self.planning.catalogue.write() as session:
            plan, profile = await self.planning._owned_plan(session, plan_id, current)
            if profile.id != profile_id:
                raise AppError(404, "not_found", "Plan not found.")
            accepted = await session.scalar(select(Transfer).where(Transfer.plan_id == plan.id))
            if accepted:
                return await self.downloads.view(session, accepted)
            failure = await self.planning.confirm_in_transaction(
                session, plan, profile, version, token_hash, current
            )
            if not failure:
                # A competing interactive/batch/tracker request may have queued this
                # episode since review. Preserve that transfer, even if cancelled.
                transfer = await self.batches.existing(session, profile_id, plan.episode_id)
                if transfer is None:
                    resource_id = await self.downloads.latest_resource(session, plan)
                    if not resource_id:
                        raise conflict("resource_unavailable")
                    transfer = await self.downloads.enqueue(
                        session,
                        plan,
                        profile,
                        ExecutePlan(plan_id=plan.id, version=plan.version, resource_id=resource_id),
                    )
                result = await self.downloads.view(session, transfer)
        if failure:
            raise conflict("plan_" + failure)
        assert result
        return result

    async def watches(self, profile_id: uuid.UUID, current: Principal) -> list[dict[str, Any]]:
        async with self.db.sessions() as session:
            await self.planning.profile(session, profile_id, current, owner=True)
            rows = (
                await session.scalars(
                    select(Watch)
                    .where(Watch.profile_id == profile_id)
                    .order_by(Watch.created_at, Watch.id)
                    .limit(100)
                )
            ).all()
            return [WatchView.model_validate(row).model_dump(mode="json") for row in rows]

    async def change_watch(
        self,
        profile_id: uuid.UUID,
        watch_id: uuid.UUID,
        data: WatchChange,
        current: Principal,
        *,
        existing: AsyncSession | None = None,
    ) -> WatchView:
        async with self.planning.catalogue.write(existing) as session:
            await self.planning.profile(session, profile_id, current, owner=True)
            row = await session.get(Watch, watch_id)
            if not row or row.profile_id != profile_id:
                raise AppError(404, "not_found", "Watch not found.")
            # Capture all values with the expected version. set_watch serializes
            # concurrent edits and rejects stale controls without overwriting them.
            if row.version != data.version:
                raise conflict()
            values = WatchSet.model_validate(
                {
                    "feed_id": row.feed_id,
                    "title_id": row.title_id,
                    "version": data.version,
                    "enabled": row.enabled if data.enabled is None else data.enabled,
                    "automatic": row.automatic,
                    "notifications": row.notifications,
                    "monitoring_mode": data.monitoring_mode or row.monitoring_mode,
                }
            )
            return WatchView.model_validate(
                await self.tracking.set_watch(profile_id, values, current, existing=session)
            )
