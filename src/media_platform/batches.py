import secrets
import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from media_platform.audit import audit
from media_platform.batch_schemas import BatchCreate, BatchExecute, BatchSkip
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
    Job,
    Profile,
    Transfer,
)
from media_platform.planning_schemas import ConfirmPlan, PlanCreate, PlanVersion, PlanView
from media_platform.security import Principal, digest
from media_platform.sequences import episode_order, head, validate_enrollment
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

    async def create(
        self,
        data: BatchCreate,
        key: str,
        current: Principal,
        *,
        existing: AsyncSession | None = None,
    ) -> dict[str, Any]:
        async with self.planning.catalogue.write(existing) as session:
            profile = await self.planning.profile(session, data.profile_id, current, owner=True)
            value = data.model_dump(mode="json")
            value["episode_ids"] = sorted(value["episode_ids"])
            value["skip_episode_ids"] = sorted(value["skip_episode_ids"])
            previous = await session.scalar(
                select(DownloadBatch).where(
                    DownloadBatch.profile_id == profile.id,
                    DownloadBatch.actor_id == current.user.id,
                    DownloadBatch.idempotency_key == key,
                )
            )
            if previous:
                compared = dict(value)
                if not previous.sequential and not compared["skip_episode_ids"]:
                    compared.pop("skip_episode_ids")
                if previous.request_fingerprint != fingerprint(compared):
                    raise conflict("idempotency_conflict")
                return await self.view(session, previous)
            await self.planning.catalogue.title(session, data.title_id)
            query = (
                select(CatalogueEpisode, CataloguePart)
                .join(CataloguePart, CataloguePart.id == CatalogueEpisode.part_id)
                .where(CatalogueEpisode.title_id == data.title_id)
            )
            if data.scope == "episodes":
                query = query.where(CatalogueEpisode.id.in_(data.episode_ids))
            elif data.scope == "season":
                query = query.where(
                    CataloguePart.season == data.season, CataloguePart.kind.in_(["season", "cour"])
                )
            pairs = sorted(
                (await session.execute(query.order_by(CatalogueEpisode.id).limit(201))).all(),
                key=lambda pair: episode_order(pair[1], pair[0]),
            )
            episodes = [episode for episode, _ in pairs]
            if not episodes or len(episodes) > 200:
                raise AppError(
                    422, "batch_episode_limit", "Select between 1 and 200 known episodes."
                )
            ids = {e.id for e in episodes}
            skipped = set(data.skip_episode_ids)
            if not skipped <= ids:
                raise AppError(
                    422,
                    "batch_skip_mismatch",
                    "Skipped episodes must belong to the reviewed selection.",
                )
            ranks = [
                tuple(episode_order(part, episode))
                for episode, part in pairs
                if episode.id not in skipped
            ]
            if len(set(ranks)) != len(ranks):
                raise conflict("batch_order_ambiguous")
            if (data.scope == "episodes" and ids != set(data.episode_ids)) or not set(
                data.candidates
            ) <= ids:
                raise AppError(
                    422,
                    "batch_episode_mismatch",
                    "Selection must belong to the requested title and scope.",
                )
            if data.mode == "manual" and set(data.candidates) != ids - skipped:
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
            for position, (episode, part) in enumerate(pairs, start=1):
                item = BatchItem(
                    batch_id=batch.id,
                    episode_id=episode.id,
                    disposition="blocked",
                    position=position,
                    order_key=episode_order(part, episode),
                    order_label=f"Season {part.season} / {part.name[:200]} / episode {episode.number}",
                    skipped=episode.id in skipped,
                )
                if item.skipped:
                    item.disposition = "skipped"
                    session.add(item)
                    continue
                accepted = await self.existing(session, profile.id, episode.id)
                if accepted:
                    item.transfer_id = accepted.id
                    item.disposition = (
                        "already_downloaded"
                        if accepted.state == "completed"
                        else "already_requested"
                    )
                    if accepted.state != "completed":
                        eligible += 1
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
        invalid = (
            not plans
            and not any(i.disposition == "already_requested" and not i.skipped for i in items)
        ) or row.expires_at <= now
        if row.sequential:
            if row.sequence_suspended:
                raise conflict("batch_restore_review_required")
            if any(i.disposition == "blocked" and not i.skipped for i in items):
                raise conflict("batch_gaps_require_review")
            for item in items:
                if item.skipped:
                    continue
                episode = await session.get(CatalogueEpisode, item.episode_id)
                assert episode
                part = await session.get(CataloguePart, episode.part_id)
                assert part
                if item.order_key != episode_order(part, episode):
                    invalid = True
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
        self,
        batch_id: uuid.UUID,
        data: PlanVersion,
        current: Principal,
        *,
        existing: AsyncSession | None = None,
    ) -> dict[str, Any]:
        result = None
        async with self.planning.catalogue.write(existing) as session:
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
        self,
        batch_id: uuid.UUID,
        data: ConfirmPlan,
        current: Principal,
        *,
        existing: AsyncSession | None = None,
        token_hash: str | None = None,
    ) -> dict[str, Any]:
        result = None
        async with self.planning.catalogue.write(existing) as session:
            row, profile, items, plans = await self.owned(session, batch_id, current)
            if row.state != "proposed" or row.version != data.version:
                raise conflict("batch_not_proposed")
            now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
            if (
                not row.token_hash
                or row.token_session_id != current.session_id
                or not row.token_expires_at
                or row.token_expires_at <= now
                or not secrets.compare_digest(
                    row.token_hash,
                    token_hash if token_hash is not None else digest(data.token.get_secret_value()),
                )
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
        self,
        batch_id: uuid.UUID,
        data: BatchExecute,
        current: Principal,
        *,
        existing: AsyncSession | None = None,
    ) -> dict[str, Any]:
        result = None
        async with self.planning.catalogue.write(existing) as session:
            row, profile, items, plans = await self.owned(session, batch_id, current)
            receipt = fingerprint(data.model_dump(mode="json", exclude={"version"}))
            if row.state == "executed":
                if row.execution_fingerprint != receipt:
                    raise conflict("execution_conflict")
                return await self.view(session, row)
            if row.state != "authorized" or row.version != data.version:
                raise conflict("batch_not_authorized")
            # Fence worker admission before attaching existing transfers to a sequence.
            # The queue never takes owner/profile/transfer locks under this lock.
            await session.execute(text("SELECT pg_advisory_xact_lock(719001)"))
            if not set(data.resources) <= {p.episode_id for p in plans}:
                raise AppError(
                    422, "batch_resource_mismatch", "Resources must belong to planned episodes."
                )
            if await self.fresh(session, row, profile, items, plans, "authorized"):
                for plan in plans:
                    item = next(i for i in items if i.plan_id == plan.id)
                    accepted = await self.existing(session, profile.id, plan.episode_id)
                    if accepted:
                        item.transfer_id = accepted.id
                        item.disposition = (
                            "already_downloaded"
                            if accepted.state == "completed"
                            else "already_requested"
                        )
                        # A batch item can also be executed through the single-plan API.
                        # Only cancel an unused duplicate plan, never its accepted transfer's plan.
                        if accepted.plan_id != plan.id:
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
                await session.flush()
                if row.sequential:
                    await validate_enrollment(session, profile.id, row.title_id)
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

    async def skip(
        self,
        batch_id: uuid.UUID,
        data: BatchSkip,
        current: Principal,
        *,
        existing: AsyncSession | None = None,
    ) -> dict[str, Any]:
        async with self.planning.catalogue.write(existing) as session:
            row, profile, items, _ = await self.owned(session, batch_id, current)
            if row.state != "executed" or not row.sequential or row.version != data.version:
                raise conflict("batch_not_executed")
            if row.sequence_suspended:
                raise conflict("batch_restore_review_required")
            item = next((i for i in items if i.episode_id == data.episode_id), None)
            if not item or item.skipped:
                raise conflict("batch_item_not_skippable")
            await session.execute(text("SELECT pg_advisory_xact_lock(719001)"))
            if item.transfer_id:
                transfer = await session.get(Transfer, item.transfer_id)
                assert transfer
                job = await session.get(Job, transfer.job_id) if transfer.job_id else None
                if (job and job.state in {"queued", "running"}) or (
                    transfer.state
                    not in {
                        "paused",
                        "failed",
                        "cancelled",
                        "completed",
                    }
                    and not (job and job.state == "failed")
                ):
                    raise conflict("stop_download_before_skipping")
            item.skipped, row.version = True, row.version + 1
            await session.flush()
            await validate_enrollment(session, profile.id, row.title_id)
            audit(
                session,
                "batch.episode_skipped",
                current.user.id,
                row.id,
                episode_id=str(item.episode_id),
            )
            return await self.view(session, row)

    async def view(self, session: AsyncSession, row: DownloadBatch) -> dict[str, Any]:
        items = (
            await session.scalars(
                select(BatchItem)
                .where(BatchItem.batch_id == row.id)
                .order_by(BatchItem.position, BatchItem.episode_id)
            )
        ).all()
        values: list[dict[str, Any]] = []
        for item in items:
            plan = await session.get(DownloadPlan, item.plan_id) if item.plan_id else None
            transfer = await session.get(Transfer, item.transfer_id) if item.transfer_id else None
            values.append(
                {
                    "episode_id": item.episode_id,
                    "position": item.position,
                    "label": item.order_label,
                    "skipped": item.skipped,
                    "disposition": item.disposition,
                    "plan": PlanView.model_validate(plan) if plan else None,
                    "transfer": await self.downloads.view(session, transfer) if transfer else None,
                }
            )
        first = (
            await head(session, row.profile_id, row.title_id)
            if row.sequential and row.state == "executed" and not row.sequence_suspended
            else None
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
            "sequence": {
                "mode": "sequential" if row.sequential else "legacy",
                "suspended": row.sequence_suspended,
                "total": len(items),
                "completed": sum(
                    v["transfer"] is not None
                    and v["transfer"].state == "completed"
                    and not v["skipped"]
                    for v in values
                ),
                "skipped": sum(i.skipped for i in items),
                "gaps": [
                    i.episode_id for i in items if i.disposition == "blocked" and not i.skipped
                ],
                "next_episode_id": first["episode_id"] if first else None,
                "next_label": first["order_label"] if first else None,
            },
        }
