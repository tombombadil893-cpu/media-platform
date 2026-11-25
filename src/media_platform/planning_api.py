import uuid
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, Query
from sqlalchemy import select

from media_platform.catalogue_schemas import Provider
from media_platform.errors import AppError
from media_platform.models import (
    AcquisitionSource,
    DownloadPlan,
    DubAlias,
    DubGroup,
    ProfilePolicy,
    ReleaseCandidate,
)
from media_platform.planning import Planning
from media_platform.planning_schemas import (
    CandidateView,
    ChallengeResult,
    ConfirmPlan,
    DubAliasSet,
    GroupCreate,
    GroupStatus,
    PlanCreate,
    PlanVersion,
    PlanView,
    PolicyRules,
    PolicySet,
    ReleaseInput,
    SourcePermissionSet,
)
from media_platform.security import Principal


def add_planning_routes(
    app: FastAPI, planning: Planning, principal: Callable[..., Any], admin: Callable[..., Any]
) -> None:
    Current = Annotated[Principal, Depends(principal)]
    Admin = Annotated[Principal, Depends(admin)]
    Limit = Annotated[int, Query(ge=1, le=100)]
    Offset = Annotated[int, Query(ge=0, le=100000)]
    prefix = "/api/v1/planning"
    db = planning.db

    @app.post(prefix + "/dub-groups", status_code=201)
    async def group_create(data: GroupCreate, current: Admin) -> Any:
        row = await planning.create_group(data, current.user.id)
        return {"id": row.id, "name": row.name, "active": row.active, "version": row.version}

    @app.get(prefix + "/dub-groups")
    async def groups(current: Current, limit: Limit = 50, offset: Offset = 0) -> Any:
        async with db.sessions() as session:
            rows = (
                await session.scalars(
                    select(DubGroup)
                    .order_by(DubGroup.name, DubGroup.id)
                    .offset(offset)
                    .limit(limit)
                )
            ).all()
            return [
                {"id": r.id, "name": r.name, "active": r.active, "version": r.version} for r in rows
            ]

    @app.patch(prefix + "/dub-groups/{group_id}")
    async def group_status(group_id: uuid.UUID, data: GroupStatus, current: Admin) -> Any:
        row = await planning.group_status(group_id, data, current.user.id)
        return {"id": row.id, "name": row.name, "active": row.active, "version": row.version}

    @app.put(prefix + "/dub-aliases")
    async def alias_set(data: DubAliasSet, current: Admin) -> Any:
        row = await planning.set_alias(data, current.user.id)
        return {
            "provider": row.provider,
            "label": row.label,
            "group_id": row.group_id,
            "version": row.version,
        }

    @app.get(prefix + "/dub-aliases")
    async def aliases(current: Admin, limit: Limit = 50, offset: Offset = 0) -> Any:
        async with db.sessions() as session:
            rows = (
                await session.scalars(
                    select(DubAlias)
                    .order_by(DubAlias.provider, DubAlias.normalized)
                    .offset(offset)
                    .limit(limit)
                )
            ).all()
            return [
                {
                    "provider": r.provider,
                    "label": r.label,
                    "group_id": r.group_id,
                    "version": r.version,
                    "reason": r.reason,
                }
                for r in rows
            ]

    @app.put(prefix + "/sources/{provider}")
    async def source_set(provider: Provider, data: SourcePermissionSet, current: Admin) -> Any:
        row = await planning.set_source(provider, data, current.user.id)
        return {
            "provider": row.provider,
            "allow_http": row.allow_http,
            "allow_torrent": row.allow_torrent,
            "requires_seeding": row.requires_seeding,
            "version": row.version,
            "reason": row.reason,
        }

    @app.get(prefix + "/sources")
    async def sources(current: Admin, limit: Limit = 50, offset: Offset = 0) -> Any:
        async with db.sessions() as session:
            rows = (
                await session.scalars(
                    select(AcquisitionSource)
                    .order_by(AcquisitionSource.provider)
                    .offset(offset)
                    .limit(limit)
                )
            ).all()
            return [
                {
                    "provider": r.provider,
                    "allow_http": r.allow_http,
                    "allow_torrent": r.allow_torrent,
                    "requires_seeding": r.requires_seeding,
                    "version": r.version,
                    "reason": r.reason,
                }
                for r in rows
            ]

    @app.post(prefix + "/candidates", response_model=CandidateView, status_code=201)
    async def candidate_create(data: ReleaseInput, current: Admin) -> ReleaseCandidate:
        return await planning.ingest_release(data, current.user.id)

    @app.get(prefix + "/candidates/{candidate_id}", response_model=CandidateView)
    async def candidate(candidate_id: uuid.UUID, current: Admin) -> ReleaseCandidate:
        async with db.sessions() as session:
            row = await session.get(ReleaseCandidate, candidate_id)
            if row is None:
                raise AppError(404, "not_found", "Candidate not found.")
            return row

    @app.get(prefix + "/profiles/{profile_id}/policies/{scope}")
    async def policy(profile_id: uuid.UUID, scope: str, current: Current) -> Any:
        async with db.sessions() as session:
            profile = await planning.profile(session, profile_id, current)
            title_id = await planning._scope(session, scope)
            row = await session.get(ProfilePolicy, (profile_id, scope))
            if title_id:
                title = await planning.catalogue.title(session, title_id)
                effective = await planning.effective_policy(session, profile, title)
            else:
                rules = PolicyRules(
                    audio_mode="any_voice" if scope == "anime" else "original_audio"
                )
                effective = {"rules": row.rules if row else rules.model_dump(mode="json")}
            return {
                "scope": scope,
                "version": row.version if row else 0,
                "stored_rules": row.rules if row else None,
                "effective": effective,
            }

    @app.put(prefix + "/profiles/{profile_id}/policies/{scope}")
    async def policy_set(
        profile_id: uuid.UUID, scope: str, data: PolicySet, current: Current
    ) -> Any:
        row = await planning.set_policy(profile_id, scope, data, current)
        return {"scope": row.scope, "version": row.version, "rules": row.rules}

    @app.get(prefix + "/profiles/{profile_id}/episodes/{episode_id}/preview")
    async def preview(profile_id: uuid.UUID, episode_id: uuid.UUID, current: Current) -> Any:
        return await planning.preview(profile_id, episode_id, current)

    @app.post(prefix + "/plans", response_model=PlanView, status_code=201)
    async def plan_create(
        data: PlanCreate,
        current: Current,
        idempotency_key: Annotated[
            str, Header(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.:-]+$")
        ],
    ) -> DownloadPlan:
        return await planning.create_plan(data, idempotency_key, current)

    @app.get(prefix + "/profiles/{profile_id}/plans", response_model=list[PlanView])
    async def plans(
        profile_id: uuid.UUID, current: Current, limit: Limit = 50, offset: Offset = 0
    ) -> Any:
        async with db.sessions() as session:
            await planning.profile(session, profile_id, current)
            return (
                await session.scalars(
                    select(DownloadPlan)
                    .where(DownloadPlan.profile_id == profile_id)
                    .order_by(DownloadPlan.created_at.desc(), DownloadPlan.id)
                    .offset(offset)
                    .limit(limit)
                )
            ).all()

    @app.get(prefix + "/plans/{plan_id}", response_model=PlanView)
    async def plan(plan_id: uuid.UUID, current: Current) -> DownloadPlan:
        async with db.sessions() as session:
            row = await session.get(DownloadPlan, plan_id)
            if row is None:
                raise AppError(404, "not_found", "Plan not found.")
            await planning.profile(session, row.profile_id, current)
            return row

    @app.post(prefix + "/plans/{plan_id}/challenge", response_model=ChallengeResult)
    async def challenge(plan_id: uuid.UUID, data: PlanVersion, current: Current) -> ChallengeResult:
        return await planning.challenge(plan_id, data, current)

    @app.post(prefix + "/plans/{plan_id}/confirm", response_model=PlanView)
    async def confirm(plan_id: uuid.UUID, data: ConfirmPlan, current: Current) -> DownloadPlan:
        return await planning.confirm(plan_id, data, current)

    @app.post(prefix + "/plans/{plan_id}/cancel", response_model=PlanView)
    async def cancel(plan_id: uuid.UUID, data: PlanVersion, current: Current) -> DownloadPlan:
        return await planning.cancel(plan_id, data, current)
