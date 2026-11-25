import secrets
import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from media_platform.audit import audit
from media_platform.batch_schemas import BatchCreate, BatchExecute
from media_platform.catalogue import conflict, fingerprint, lock_key
from media_platform.config import Settings
from media_platform.db import Database
from media_platform.download_schemas import ExecutePlan
from media_platform.downloads import Downloads
from media_platform.errors import AppError
from media_platform.models import (
    BatchItem,
    CatalogueEpisode,
    CataloguePart,
    DownloadBatch,
    DownloadPlan,
    Profile,
    Transfer,
)
from media_platform.planning_schemas import ConfirmPlan, PlanCreate, PlanVersion, PlanView
from media_platform.security import Principal, digest
from media_platform.storage import DownloadError


class Batches:
    def __init__(self, db: Database, settings: Settings):
        self.db, self.downloads = db, Downloads(db, settings)
        self.planning = self.downloads.planning

    async def existing(
        self, session: AsyncSession, profile_id: uuid.UUID, episode_id: uuid.UUID
    ) -> Transfer | None:
        return await session.scalar(
            select(Transfer)
            .join(DownloadPlan, DownloadPlan.id == Transfer.plan_id)
            .where(Transfer.profile_id == profile_id, DownloadPlan.episode_id == episode_id)
            .order_by(Transfer.created_at, Transfer.id)
            .limit(1)
        )

    async def create(self, data: BatchCreate, key: str, current: Principal) -> dict[str, Any]:
        async with self.planning.catalogue.write() as session:
            profile = await self.planning.profile(session, data.profile_id, current, owner=True)
            value = data.model_dump(mode="json")
            value["episode_ids"] = sorted(value["episode_ids"])
            previous = await session.scalar(
                select(DownloadBatch).where(
                    DownloadBatch.profile_id == profile.id,
                    DownloadBatch.actor_id == current.user.id,
                    DownloadBatch.idempotency_key == key,
                )
            )
            if previous:
                if previous.request_fingerprint != fingerprint(value):
                    raise conflict("idempotency_conflict")
                return await self.view(session, previous)
            await self.planning.catalogue.title(session, data.title_id)
            query = select(CatalogueEpisode).where(CatalogueEpisode.title_id == data.title_id)
            if data.scope == "episodes":
                query = query.where(CatalogueEpisode.id.in_(data.episode_ids))
            elif data.scope == "season":
                query = query.join(
                    CataloguePart, CataloguePart.id == CatalogueEpisode.part_id
                ).where(
                    CataloguePart.season == data.season, CataloguePart.kind.in_(["season", "cour"])
                )
            episodes = (
                await session.scalars(
                    query.order_by(CatalogueEpisode.part_id, CatalogueEpisode.number).limit(201)
                )
            ).all()
            if not episodes or len(episodes) > 200:
                raise AppError(
                    422, "batch_episode_limit", "Select between 1 and 200 known episodes."
                )
            ids = {e.id for e in episodes}
            if (data.scope == "episodes" and ids != set(data.episode_ids)) or not set(
                data.candidates
            ) <= ids:
                raise AppError(
                    422,
                    "batch_episode_mismatch",
                    "Selection must belong to the requested title and scope.",
                )
            if data.mode == "manual" and set(data.candidates) != ids:
                raise AppError(
                    422,
                    "batch_exact_candidates_required",
                    "Manual batches require an exact candidate for every selected episode.",
                )
            now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
            batch = DownloadBatch(
                id=uuid.uuid4(),
                profile_id=profile.id,
                actor_id=current.user.id,
                title_id=data.title_id,
                mode=data.mode,
                state="blocked",
                request=value,
                request_fingerprint=fingerprint(value),
                idempotency_key=key,
                expires_at=now + timedelta(minutes=15),
            )
            session.add(batch)
            await session.flush()
            await lock_key(session, "dub-registry")
            eligible = 0
            for episode in episodes:
                item = BatchItem(batch_id=batch.id, episode_id=episode.id, disposition="blocked")
                existing = await self.existing(session, profile.id, episode.id)
                if existing:
                    item.transfer_id = existing.id
                    item.disposition = (
                        "already_downloaded"
                        if existing.state == "completed"
                        else "already_requested"
                    )
                else:
                    plan = await self.planning.build_plan(
                        session,
                        profile,
                        PlanCreate(
                            profile_id=profile.id,
                            episode_id=episode.id,
                            mode=data.mode,
                            candidate_id=data.candidates.get(episode.id),
                        ),
                        f"batch:{batch.id}:{episode.id}",
                        current.user.id,
                    )
                    item.plan_id, item.plan_version = plan.id, plan.version
                    if plan.state in {"proposed", "authorized"}:
                        item.disposition = "planned"
                        eligible += 1
                        batch.expires_at = min(batch.expires_at, plan.expires_at)
                session.add(item)
            if eligible:
                batch.state = "authorized" if data.mode == "automatic" else "proposed"
            audit(
                session,
                "batch.created",
                current.user.id,
                batch.id,
                episodes=len(episodes),
                eligible=eligible,
            )
            await session.flush()
            return await self.view(session, batch)

    async def owned(
        self, session: AsyncSession, batch_id: uuid.UUID, current: Principal
    ) -> tuple[DownloadBatch, Profile, list[BatchItem], list[DownloadPlan]]:
        initial = await session.get(DownloadBatch, batch_id)
        if initial is None:
            raise AppError(404, "not_found", "Batch not found.")
        profile = await self.planning.profile(session, initial.profile_id, current, owner=True)
        row = await session.get(
            DownloadBatch, batch_id, with_for_update=True, populate_existing=True
        )
        assert row
        if row.actor_id != current.user.id:
            raise AppError(404, "not_found", "Batch not found.")
        items = list(
            (
                await session.scalars(
                    select(BatchItem)
                    .where(BatchItem.batch_id == row.id)
                    .order_by(BatchItem.episode_id)
                )
            ).all()
        )
        ids = [i.plan_id for i in items if i.disposition == "planned"]
        plans = list(
            (
                await session.scalars(
                    select(DownloadPlan)
                    .where(DownloadPlan.id.in_(ids))
                    .order_by(DownloadPlan.id)
                    .with_for_update()
                )
            ).all()
        )
        return row, profile, items, plans

    async def fresh(
        self,
        session: AsyncSession,
        row: DownloadBatch,
        profile: Profile,
        items: list[BatchItem],
        plans: list[DownloadPlan],
        state: str,
    ) -> bool:
        versions = {i.plan_id: i.plan_version for i in items}
        now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
        invalid = not plans or row.expires_at <= now
        await lock_key(session, "dub-registry")
        for plan in plans:
            if plan.state != state or plan.version != versions[plan.id]:
                invalid = True
            elif await self.planning._fresh(session, plan, profile):
                invalid = True
        if invalid:
            row.state, row.version = "stale", row.version + 1
            row.token_hash = row.token_session_id = row.token_expires_at = None
        return not invalid

    async def challenge(
        self, batch_id: uuid.UUID, data: PlanVersion, current: Principal
    ) -> dict[str, Any]:
        result = None
        async with self.planning.catalogue.write() as session:
            row, profile, items, plans = await self.owned(session, batch_id, current)
            if row.state != "proposed" or row.version != data.version:
                raise conflict("batch_not_proposed")
            if await self.fresh(session, row, profile, items, plans, "proposed"):
                now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
                token = secrets.token_urlsafe(32)
                row.token_hash, row.token_session_id = digest(token), current.session_id
                row.token_expires_at = min(row.expires_at, now + timedelta(minutes=2))
                row.version += 1
                result = {
                    "batch_id": row.id,
                    "version": row.version,
                    "token": token,
                    "expires_at": row.token_expires_at,
                }
                audit(
                    session,
                    "batch.confirmation_issued",
                    current.user.id,
                    row.id,
                    version=row.version,
                )
        if result is None:
            raise conflict("batch_stale")
        return result

    async def confirm(
        self, batch_id: uuid.UUID, data: ConfirmPlan, current: Principal
    ) -> dict[str, Any]:
        result = None
        async with self.planning.catalogue.write() as session:
            row, profile, items, plans = await self.owned(session, batch_id, current)
            if row.state != "proposed" or row.version != data.version:
                raise conflict("batch_not_proposed")
            now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
            if (
                not row.token_hash
                or row.token_session_id != current.session_id
                or not row.token_expires_at
                or row.token_expires_at <= now
                or not secrets.compare_digest(row.token_hash, digest(data.token.get_secret_value()))
            ):
                raise AppError(403, "invalid_confirmation", "Confirmation is invalid or expired.")
            if await self.fresh(session, row, profile, items, plans, "proposed"):
                now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
                if row.token_expires_at <= now:
                    raise AppError(
                        403, "invalid_confirmation", "Confirmation is invalid or expired."
                    )
                for plan in plans:
                    plan.state, plan.version, plan.authorized_at = (
                        "authorized",
                        plan.version + 1,
                        now,
                    )
                    plan.token_hash = plan.token_session_id = plan.token_expires_at = None
                    next(i for i in items if i.plan_id == plan.id).plan_version = plan.version
                row.state, row.version = "authorized", row.version + 1
                row.token_hash = row.token_session_id = row.token_expires_at = None
                audit(session, "batch.authorized", current.user.id, row.id)
                result = await self.view(session, row)
        if result is None:
            raise conflict("batch_stale")
        return result

    async def execute(
        self, batch_id: uuid.UUID, data: BatchExecute, current: Principal
    ) -> dict[str, Any]:
        result = None
        async with self.planning.catalogue.write() as session:
            row, profile, items, plans = await self.owned(session, batch_id, current)
            receipt = fingerprint(data.model_dump(mode="json", exclude={"version"}))
            if row.state == "executed":
                if row.execution_fingerprint != receipt:
                    raise conflict("execution_conflict")
                return await self.view(session, row)
            if row.state != "authorized" or row.version != data.version:
                raise conflict("batch_not_authorized")
            if not set(data.resources) <= {p.episode_id for p in plans}:
                raise AppError(
                    422, "batch_resource_mismatch", "Resources must belong to planned episodes."
                )
            if await self.fresh(session, row, profile, items, plans, "authorized"):
                for plan in plans:
                    item = next(i for i in items if i.plan_id == plan.id)
                    existing = await self.existing(session, profile.id, plan.episode_id)
                    if existing:
                        item.transfer_id = existing.id
                        item.disposition = (
                            "already_downloaded"
                            if existing.state == "completed"
                            else "already_requested"
                        )
                        # A batch item can also be executed through the single-plan API.
                        # Only cancel an unused duplicate plan, never its accepted transfer's plan.
                        if existing.plan_id != plan.id:
                            plan.state, plan.version = "cancelled", plan.version + 1
                        continue
                    resource_id = data.resources.get(plan.episode_id)
                    if resource_id is None:
                        resource_id = await self.downloads.latest_resource(session, plan)
                    if resource_id is None:
                        raise DownloadError("batch_resource_required")
                    transfer = await self.downloads.enqueue(
                        session,
                        plan,
                        profile,
                        ExecutePlan(plan_id=plan.id, version=plan.version, resource_id=resource_id),
                    )
                    item.disposition, item.transfer_id = "queued", transfer.id
                row.state, row.version, row.execution_fingerprint = (
                    "executed",
                    row.version + 1,
                    receipt,
                )
                audit(session, "batch.executed", current.user.id, row.id)
                result = await self.view(session, row)
        if result is None:
            raise conflict("batch_stale")
        return result

    async def cancel(
        self, batch_id: uuid.UUID, data: PlanVersion, current: Principal
    ) -> dict[str, Any]:
        async with self.planning.catalogue.write() as session:
            row, _, items, plans = await self.owned(session, batch_id, current)
            if row.version != data.version:
                raise conflict()
            accepted = await session.scalar(
                select(Transfer.id).where(Transfer.plan_id.in_([p.id for p in plans])).limit(1)
            )
            if row.state == "executed" or accepted is not None:
                raise conflict("use_download_controls")
            row.state, row.version = "cancelled", row.version + 1
            row.token_hash = row.token_session_id = row.token_expires_at = None
            for plan in plans:
                plan.state, plan.version = "cancelled", plan.version + 1
                plan.token_hash = plan.token_session_id = plan.token_expires_at = None
            audit(session, "batch.cancelled", current.user.id, row.id)
            return await self.view(session, row)

    async def view(self, session: AsyncSession, row: DownloadBatch) -> dict[str, Any]:
        items = (
            await session.scalars(
                select(BatchItem).where(BatchItem.batch_id == row.id).order_by(BatchItem.episode_id)
            )
        ).all()
        values = []
        for item in items:
            plan = await session.get(DownloadPlan, item.plan_id) if item.plan_id else None
            transfer = await session.get(Transfer, item.transfer_id) if item.transfer_id else None
            values.append(
                {
                    "episode_id": item.episode_id,
                    "disposition": item.disposition,
                    "plan": PlanView.model_validate(plan) if plan else None,
                    "transfer": await self.downloads.view(session, transfer) if transfer else None,
                }
            )
        return {
            "id": row.id,
            "profile_id": row.profile_id,
            "title_id": row.title_id,
            "state": row.state,
            "mode": row.mode,
            "version": row.version,
            "created_at": row.created_at,
            "expires_at": row.expires_at,
            "selection": row.request,
            "items": values,
        }
