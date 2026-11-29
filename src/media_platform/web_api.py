"""Same-origin browser sessions, catalogue views and original-byte playback."""

import asyncio
import os
import re
import time
import uuid
from datetime import timedelta
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, Query, Request, Response
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import Field, ValidationError
from sqlalchemy import DateTime, Integer, String, cast, column, func, literal, select, text, values
from starlette.staticfiles import StaticFiles
from starlette.types import Receive, Scope, Send

from media_platform import playback
from media_platform.acquisition_schemas import DiscoverySearch
from media_platform.batch_schemas import BatchExecute
from media_platform.catalogue_schedule import calendar
from media_platform.download_schemas import TransferView
from media_platform.errors import AppError
from media_platform.models import (
    AuthSession,
    CatalogueEpisode,
    CataloguePart,
    CatalogueTitle,
    DownloadPlan,
    ImportJournal,
    Job,
    LibraryAsset,
    PlaybackSession,
    SourceRecord,
    StorageRoot,
    TitleAlias,
    TitlePreference,
    Transfer,
    User,
    ViewingProgress,
)
from media_platform.planning_schemas import ConfirmPlan
from media_platform.schemas import Input, Login, UserView
from media_platform.security import Principal
from media_platform.storage import DownloadError, Storage, open_file
from media_platform.web_search import WebSearch

COOKIE = "media_session"
UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}


def browser_origin(request: Request) -> None:
    """Cookie authority requires same-origin intent, including before login."""
    if (
        request.headers.get("origin") != str(request.base_url).rstrip("/")
        or request.headers.get("x-media-client") != "web"
        or request.headers.get("sec-fetch-site") not in {None, "same-origin", "none"}
    ):
        raise AppError(403, "browser_origin_required", "Reload this page and try again.")
    if request.url.scheme != "https" and request.url.hostname not in {
        "localhost",
        "127.0.0.1",
        "::1",
    }:
        raise AppError(403, "https_required", "Use HTTPS to sign in from another device.")


class PreferenceWrite(Input):
    version: int = Field(ge=0)
    saved: bool
    watched: bool
    reset_completion: bool = False


class PlaybackStart(Input):
    transfer_id: uuid.UUID
    device_name: str = Field(default="Web browser", min_length=1, max_length=80)
    take_over: bool = False


class PlaybackWrite(Input):
    version: int = Field(ge=1)
    position_ms: int = Field(ge=0)
    state: Literal["playing", "paused", "ended", "closed"]


def playback_compatibility(report: dict[str, Any]) -> str | None:
    return playback.compatibility(report)


def byte_range(header: str | None, size: int) -> tuple[int, int, int]:
    if header is None:
        return 0, size - 1, 200
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", header)
    if not match or not any(match.groups()):
        raise ValueError("invalid range")
    first, last = match.groups()
    if not first:
        suffix = int(last)
        if suffix <= 0:
            raise ValueError("invalid suffix")
        start, end = max(0, size - suffix), size - 1
    else:
        start, end = int(first), min(int(last), size - 1) if last else size - 1
    if start >= size or end < start:
        raise ValueError("unsatisfiable range")
    return start, end, 206


class DescriptorResponse(StreamingResponse):
    """Keep the validated inode open, including through disconnect/response errors."""

    descriptor: int

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            os.close(self.descriptor)


def add_web_routes(app: FastAPI, principal: Any, admin: Any) -> None:
    db, security, planning = app.state.db, app.state.security, app.state.planning
    settings = app.state.settings
    storage = Storage(settings)
    search = WebSearch(settings)
    Current = Annotated[Principal, Depends(principal)]
    prefix = "/api/v1/web"

    @app.post(prefix + "/batches/{batch_id}/confirm")
    async def confirm_batch(batch_id: uuid.UUID, data: ConfirmPlan, current: Current) -> Any:
        batches = app.state.batches
        async with planning.catalogue.write() as session:
            await batches.owned(session, batch_id, current)
            await session.execute(text("SELECT pg_advisory_xact_lock(719001)"))
            confirmed = await batches.confirm(batch_id, data, current, existing=session)
            return await batches.execute(
                batch_id, BatchExecute(version=confirmed["version"]), current, existing=session
            )

    @app.get(prefix + "/profiles/{profile_id}/downloads")
    async def download_list(
        profile_id: uuid.UUID,
        current: Current,
        offset: int = Query(default=0, ge=0),
        limit: int = Query(default=30, ge=1, le=100),
    ) -> Any:
        async with db.sessions() as session:
            await planning.profile(session, profile_id, current)
            rows = (
                await session.execute(
                    select(Transfer, CatalogueTitle, CatalogueEpisode, CataloguePart)
                    .join(DownloadPlan, DownloadPlan.id == Transfer.plan_id)
                    .join(CatalogueEpisode, CatalogueEpisode.id == DownloadPlan.episode_id)
                    .join(CatalogueTitle, CatalogueTitle.id == CatalogueEpisode.title_id)
                    .join(CataloguePart, CataloguePart.id == CatalogueEpisode.part_id)
                    .where(Transfer.profile_id == profile_id)
                    .order_by(Transfer.created_at.desc(), Transfer.id)
                    .offset(offset)
                    .limit(limit + 1)
                )
            ).all()
            items = []
            for transfer, title, episode, part in rows[:limit]:
                view = TransferView.model_validate(
                    await app.state.downloads.view(session, transfer)
                ).model_dump(mode="json")
                items.append(
                    {
                        **view,
                        "title": title.name,
                        "title_id": title.id,
                        "episode": episode.number,
                        "part": part.name,
                    }
                )
            return {"items": items, "next_offset": offset + limit if len(rows) > limit else None}

    @app.post(prefix + "/login")
    async def login(data: Login, request: Request, response: Response) -> Any:
        browser_origin(request)
        token, auth, user = await security.login(
            data.username,
            data.password.get_secret_value(),
            request.client.host if request.client else "unknown",
        )
        response.set_cookie(
            COOKIE,
            token,
            max_age=settings.session_hours * 3600,
            httponly=True,
            secure=request.url.scheme == "https",
            samesite="strict",
            path="/",
        )
        return {
            "user": UserView.model_validate(user),
            "expires_at": auth.expires_at,
            "session_id": auth.id,
        }

    @app.get(prefix + "/session")
    async def session_info(current: Current) -> Any:
        return {"user": UserView.model_validate(current.user), "session_id": current.session_id}

    @app.post(prefix + "/logout", status_code=204)
    async def logout(current: Current, response: Response) -> None:
        await security.revoke(current, current.session_id)
        response.delete_cookie(COOKIE, path="/", httponly=True, samesite="strict")

    @app.get(prefix + "/setup")
    async def setup() -> Any:
        async with db.sessions() as session:
            initialized = bool(
                await session.scalar(select(User.id).where(User.role == "admin").limit(1))
            )
        return {
            "initialized": initialized,
            "bootstrap": "Use media-platform bootstrap-admin on the server to create the first administrator.",
        }

    def counts(profile_id: uuid.UUID) -> tuple[Any, Any, Any, Any, Any]:
        episodes = (
            select(func.count())
            .where(CatalogueEpisode.title_id == CatalogueTitle.id)
            .correlate(CatalogueTitle)
            .scalar_subquery()
        )
        downloaded = (
            select(func.count(func.distinct(DownloadPlan.episode_id)))
            .select_from(Transfer)
            .join(DownloadPlan, DownloadPlan.id == Transfer.plan_id)
            .join(CatalogueEpisode, CatalogueEpisode.id == DownloadPlan.episode_id)
            .join(LibraryAsset, LibraryAsset.id == Transfer.asset_id)
            .where(
                Transfer.profile_id == profile_id,
                Transfer.state == "completed",
                LibraryAsset.integrity_state == "healthy",
                CatalogueEpisode.title_id == CatalogueTitle.id,
            )
            .correlate(CatalogueTitle)
            .scalar_subquery()
        )
        completed = (
            select(func.count())
            .select_from(ViewingProgress)
            .join(CatalogueEpisode, CatalogueEpisode.id == ViewingProgress.episode_id)
            .where(
                ViewingProgress.profile_id == profile_id,
                ViewingProgress.completed_at.is_not(None),
                CatalogueEpisode.title_id == CatalogueTitle.id,
            )
            .correlate(CatalogueTitle)
            .scalar_subquery()
        )
        saved = (
            select(TitlePreference.saved)
            .where(
                TitlePreference.profile_id == profile_id,
                TitlePreference.title_id == CatalogueTitle.id,
            )
            .correlate(CatalogueTitle)
            .scalar_subquery()
        )
        watched = (
            select(TitlePreference.watched)
            .where(
                TitlePreference.profile_id == profile_id,
                TitlePreference.title_id == CatalogueTitle.id,
            )
            .correlate(CatalogueTitle)
            .scalar_subquery()
        )
        return episodes, downloaded, completed, saved, watched

    @app.get(prefix + "/profiles/{profile_id}/titles")
    async def titles(
        profile_id: uuid.UUID,
        current: Current,
        q: str = Query(default="", max_length=300),
        kind: Literal["anime", "movie", "tv"] | None = None,
        status: Literal["all", "downloaded", "watched", "saved"] = "all",
        sort: Literal["name", "newest", "year"] = "name",
        limit: int = Query(default=36, ge=1, le=72),
        offset: int = Query(default=0, ge=0),
        include_sources: bool = False,
    ) -> Any:
        remote: dict[str, Any] = {"state": "idle", "results": [], "truncated": False}
        search_owner = False
        if include_sources and q.strip() and kind in {None, "anime"}:
            # Authorize before network/cache access; do not hold DB locks during I/O.
            async with db.sessions() as session:
                profile = await planning.profile(session, profile_id, current)
                search_owner = profile.owner_id == current.user.id
                if search_owner:
                    await planning.profile(session, profile_id, current, owner=True)
            if not search_owner:
                remote["state"] = "owner_only"
            else:
                try:
                    request = DiscoverySearch(query=q, provider="aniliberty")
                except ValidationError:
                    remote["state"] = "invalid_query"
                else:
                    remote = await search.search(profile_id, current.session_id, request.query)
        async with db.sessions() as session:
            await planning.profile(session, profile_id, current, owner=search_owner)
            confirmed = set()
            unlinked = []
            for entry in remote["results"]:
                record = await session.scalar(
                    select(SourceRecord).where(
                        SourceRecord.provider == "aniliberty",
                        SourceRecord.source_id == str(entry["release_id"]),
                    )
                )
                resolution = (
                    await planning.catalogue._resolve(session, record.id) if record else None
                )
                if resolution and resolution.status == "confirmed":
                    confirmed.add(resolution.title_id)
                else:
                    unlinked.append((entry["release_id"], entry["titles"][0], entry["year"]))
            episodes, downloaded, completed, saved, marked = counts(profile_id)
            watched = func.coalesce(marked, False) | ((episodes > 0) & (completed == episodes))
            query = select(
                cast(CatalogueTitle.id, String).label("id"),
                CatalogueTitle.name,
                CatalogueTitle.kind,
                CatalogueTitle.format,
                CatalogueTitle.year,
                episodes.label("episodes"),
                downloaded.label("downloaded"),
                completed.label("completed"),
                func.coalesce(saved, False).label("saved"),
                watched.label("watched"),
                CatalogueTitle.created_at,
                literal(None, Integer).label("source_release_id"),
            )
            if q.strip():
                pattern = (
                    "%"
                    + q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                    + "%"
                )
                query = query.where(
                    CatalogueTitle.name.ilike(pattern)
                    | CatalogueTitle.id.in_(
                        select(TitleAlias.title_id).where(TitleAlias.text.ilike(pattern))
                    )
                    | CatalogueTitle.id.in_(confirmed)
                )
            if kind:
                query = query.where(CatalogueTitle.kind == kind)
            if status != "all":
                query = query.where(
                    {"downloaded": downloaded > 0, "watched": watched, "saved": saved.is_(True)}[
                        status
                    ]
                )
            # Union before sorting/counting/paging, so a mapped title appears once
            # even when matched only by the provider's alternative title spelling.
            # Unconfirmed names never inherit another title's library status.
            if unlinked and status == "all":
                source = (
                    values(
                        column("release_id", Integer),
                        column("name", String),
                        column("year", Integer),
                    )
                    .data(unlinked)
                    .alias("source_matches")
                )
                combined = query.union_all(
                    select(
                        literal("aniliberty:") + cast(source.c.release_id, String),
                        source.c.name,
                        literal("anime"),
                        literal("anime"),
                        cast(source.c.year, Integer),
                        literal(0),
                        literal(0),
                        literal(0),
                        literal(False),
                        literal(False),
                        literal(None, DateTime(timezone=True)),
                        source.c.release_id,
                    )
                ).subquery()
            else:
                combined = query.subquery()
            total = await session.scalar(select(func.count()).select_from(combined))
            order = {
                "name": func.lower(combined.c.name),
                "newest": combined.c.created_at.desc().nullslast(),
                "year": combined.c.year.desc().nullslast(),
            }[sort]
            rows = (
                (
                    await session.execute(
                        select(combined)
                        .order_by(order, func.lower(combined.c.name), combined.c.id)
                        .offset(offset)
                        .limit(limit)
                    )
                )
                .mappings()
                .all()
            )
            return {
                "items": [
                    {key: value for key, value in row.items() if key != "created_at"}
                    for row in rows
                ],
                "total": total,
                "offset": offset,
                "limit": limit,
                "online": {"state": remote["state"], "truncated": remote["truncated"]},
            }

    @app.get(prefix + "/profiles/{profile_id}/titles/{title_id}")
    async def title_detail(
        profile_id: uuid.UUID,
        title_id: uuid.UUID,
        current: Current,
        offset: int = Query(default=0, ge=0),
    ) -> Any:
        async with db.sessions() as session:
            profile = await planning.profile(session, profile_id, current)
            title = await planning.catalogue.title(session, title_id)
            preference = await session.get(TitlePreference, (profile_id, title_id))
            episode_count, _, completed_count, _, marked = counts(profile_id)
            watched = await session.scalar(
                select(
                    func.coalesce(marked, False)
                    | ((episode_count > 0) & (completed_count == episode_count))
                )
                .select_from(CatalogueTitle)
                .where(CatalogueTitle.id == title_id)
            )
            episodes = (
                await session.execute(
                    select(CatalogueEpisode, CataloguePart)
                    .join(CataloguePart, CataloguePart.id == CatalogueEpisode.part_id)
                    .where(CatalogueEpisode.title_id == title_id)
                    .order_by(
                        CataloguePart.season,
                        CataloguePart.number,
                        CatalogueEpisode.number,
                        CatalogueEpisode.id,
                    )
                    .offset(offset)
                    .limit(201)
                )
            ).all()
            result = []
            for episode, part in episodes[:200]:
                progress = await session.get(ViewingProgress, (profile_id, episode.id))
                rows = (
                    await session.execute(
                        select(Transfer, DownloadPlan, LibraryAsset, ImportJournal)
                        .join(DownloadPlan, DownloadPlan.id == Transfer.plan_id)
                        .join(LibraryAsset, LibraryAsset.id == Transfer.asset_id)
                        .join(ImportJournal, ImportJournal.transfer_id == Transfer.id)
                        .where(
                            Transfer.profile_id == profile_id,
                            DownloadPlan.episode_id == episode.id,
                            Transfer.state == "completed",
                        )
                        .order_by(Transfer.completed_at.desc(), Transfer.id)
                    )
                ).all()
                versions = []
                for transfer, plan, asset, journal in rows:
                    report = journal.media_report
                    reason = playback_compatibility(report)
                    if asset.integrity_state != "healthy":
                        reason = "Library verification is required before playback."
                    versions.append(
                        {
                            "transfer_id": transfer.id,
                            "container": transfer.container,
                            "size_bytes": asset.size_bytes,
                            "audio": plan.snapshot.get("selected", {}).get("audio", {}),
                            "resolution": report.get("resolution"),
                            "duration_seconds": report.get("duration_seconds"),
                            "playable": reason is None,
                            "unavailable_reason": reason,
                        }
                    )
                result.append(
                    {
                        "id": episode.id,
                        "number": episode.number,
                        "name": episode.name,
                        "part_id": part.id,
                        "part_name": part.name,
                        "season": part.season,
                        "versions": versions,
                        "position_ms": progress.position_ms if progress else 0,
                        "completed": bool(progress and progress.completed_at),
                    }
                )
            return {
                "id": title.id,
                "name": title.name,
                "kind": title.kind,
                "format": title.format,
                "year": title.year,
                "owner": profile.owner_id == current.user.id,
                "watched": bool(watched),
                "preference": {
                    "version": preference.version if preference else 0,
                    "saved": preference.saved if preference else False,
                    "watched": preference.watched if preference else False,
                },
                "episodes": result,
                "next_offset": offset + 200 if len(episodes) > 200 else None,
            }

    @app.put(prefix + "/profiles/{profile_id}/titles/{title_id}/preference")
    async def preference(
        profile_id: uuid.UUID, title_id: uuid.UUID, data: PreferenceWrite, current: Current
    ) -> Any:
        async with db.sessions.begin() as session:
            await planning.profile(session, profile_id, current, owner=True)
            await planning.catalogue.title(session, title_id)
            row = await session.get(TitlePreference, (profile_id, title_id))
            if (row.version if row else 0) != data.version:
                raise AppError(
                    409, "version_conflict", "This title changed. Refresh and try again."
                )
            if row is None:
                row = TitlePreference(profile_id=profile_id, title_id=title_id, version=0)
                session.add(row)
            row.saved, row.watched = data.saved, data.watched
            row.version += 1
            row.updated_at = await session.scalar(select(func.clock_timestamp()))
            # An explicit unwatched action resets completion, retaining resume positions.
            if data.reset_completion and not data.watched:
                progresses = await session.scalars(
                    select(ViewingProgress)
                    .join(CatalogueEpisode, CatalogueEpisode.id == ViewingProgress.episode_id)
                    .where(
                        ViewingProgress.profile_id == profile_id,
                        CatalogueEpisode.title_id == title_id,
                    )
                )
                for progress in progresses:
                    progress.completed_at = None
                    progress.version += 1
            return {"version": row.version, "saved": row.saved, "watched": row.watched}

    @app.get(prefix + "/profiles/{profile_id}/history")
    async def history(
        profile_id: uuid.UUID,
        current: Current,
        limit: int = Query(default=30, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
    ) -> Any:
        async with db.sessions() as session:
            await planning.profile(session, profile_id, current)
            rows = (
                await session.execute(
                    select(ViewingProgress, CatalogueEpisode, CatalogueTitle, CataloguePart)
                    .join(CatalogueEpisode, CatalogueEpisode.id == ViewingProgress.episode_id)
                    .join(CatalogueTitle, CatalogueTitle.id == CatalogueEpisode.title_id)
                    .join(CataloguePart, CataloguePart.id == CatalogueEpisode.part_id)
                    .where(ViewingProgress.profile_id == profile_id)
                    .order_by(ViewingProgress.updated_at.desc(), ViewingProgress.episode_id)
                    .offset(offset)
                    .limit(limit + 1)
                )
            ).all()
            return {
                "items": [
                    {
                        "episode_id": ep.id,
                        "title_id": title.id,
                        "title": title.name,
                        "episode": ep.number,
                        "part": part.name,
                        "position_ms": p.position_ms,
                        "duration_ms": p.duration_ms,
                        "completed_at": p.completed_at,
                        "updated_at": p.updated_at,
                    }
                    for p, ep, title, part in rows[:limit]
                ],
                "next_offset": offset + limit if len(rows) > limit else None,
            }

    @app.get(prefix + "/profiles/{profile_id}/calendar")
    async def calendar_view(
        profile_id: uuid.UUID, current: Current, offset: int = Query(default=0, ge=0)
    ) -> Any:
        async with db.sessions() as session:
            await planning.profile(session, profile_id, current)
            return {"text": await calendar(session, profile_id, offset)}

    async def transfer_asset(session: Any, transfer_id: uuid.UUID, current: Principal) -> Any:
        row = await session.get(Transfer, transfer_id)
        if row is None:
            raise AppError(404, "not_found", "Download not found.")
        profile = await planning.profile(session, row.profile_id, current)
        asset = await session.get(LibraryAsset, row.asset_id) if row.asset_id else None
        journal = await session.get(ImportJournal, row.id)
        plan = await session.get(DownloadPlan, row.plan_id)
        if (
            row.state != "completed"
            or asset is None
            or journal is None
            or plan is None
            or asset.integrity_state != "healthy"
        ):
            raise AppError(409, "media_unavailable", "Verified local media is not available.")
        return row, asset, journal.media_report, plan, profile

    @app.post(prefix + "/playback")
    async def start_playback(data: PlaybackStart, current: Current) -> Any:
        async with db.sessions.begin() as session:
            transfer, asset, report, plan, profile = await transfer_asset(
                session, data.transfer_id, current
            )
            reason = playback_compatibility(report)
            if reason:
                raise AppError(409, "unsupported_playback", reason)
            duration = int(float(report.get("duration_seconds", 0)) * 1000)
            if duration <= 0:
                raise AppError(409, "media_unavailable", "Media duration is not verified.")
            owner = profile.owner_id == current.user.id
            if owner:
                await planning.profile(session, profile.id, current, owner=True)
            now = await session.scalar(select(func.clock_timestamp()))
            progress = await session.get(ViewingProgress, (profile.id, plan.episode_id))
            if owner and progress and progress.active_session_id:
                active = await session.get(PlaybackSession, progress.active_session_id)
                preparing = (
                    await session.get(Job, active.preparation_job_id)
                    if active and active.preparation_job_id
                    else None
                )
                if (
                    active
                    and active.closed_at is None
                    and active.expires_at > now
                    and (
                        active.updated_at > now - timedelta(minutes=2)
                        or preparing
                        and preparing.state in {"queued", "running"}
                    )
                ):
                    if not data.take_over:
                        raise AppError(
                            409,
                            "playback_active",
                            "This episode is open in another player. Take over saved progress?",
                        )
                    active.closed_at, active.state = now, "closed"
            row = PlaybackSession(
                id=uuid.uuid4(),
                user_id=current.user.id,
                auth_session_id=current.session_id,
                profile_id=profile.id,
                episode_id=plan.episode_id,
                transfer_id=transfer.id,
                device_name=data.device_name,
                duration_ms=duration,
                position_ms=min(progress.position_ms, duration) if progress else 0,
                expires_at=now + timedelta(hours=8),
                version=1,
                state="paused",
            )
            session.add(row)
            if not playback.direct_play(report) or report.get("subtitle_streams"):
                job = await playback.prepare(
                    session, settings, transfer, asset, report, current.user.id
                )
                row.preparation_job_id = job.id
            if owner:
                if progress is None:
                    progress = ViewingProgress(
                        profile_id=profile.id, episode_id=plan.episode_id, duration_ms=duration
                    )
                    session.add(progress)
                progress.active_session_id = row.id
            return {
                "id": row.id,
                "version": 1,
                "duration_ms": duration,
                "position_ms": row.position_ms,
                "saves_progress": owner,
                "media_url": prefix + f"/playback/{row.id}/media",
                "preparation": "queued" if row.preparation_job_id else "ready",
            }

    @app.patch(prefix + "/playback/{playback_id}")
    async def update_playback(playback_id: uuid.UUID, data: PlaybackWrite, current: Current) -> Any:
        async with db.sessions.begin() as session:
            row = await session.get(PlaybackSession, playback_id)
            if (
                row is None
                or row.user_id != current.user.id
                or row.auth_session_id != current.session_id
            ):
                raise AppError(404, "not_found", "Player session not found.")
            profile = await planning.profile(session, row.profile_id, current)
            owner = profile.owner_id == current.user.id
            if owner:
                await planning.profile(session, row.profile_id, current, owner=True)
            row = await session.get(
                PlaybackSession, playback_id, with_for_update=True, populate_existing=True
            )
            now = await session.scalar(select(func.clock_timestamp()))
            if row.closed_at or row.expires_at <= now or row.version != data.version:
                raise AppError(
                    409,
                    "playback_changed",
                    "This player session changed or expired. Reopen the player.",
                )
            row.position_ms = min(data.position_ms, row.duration_ms)
            row.state, row.updated_at = data.state, now
            row.version += 1
            if data.state == "closed":
                row.closed_at = now
            if owner:
                progress = await session.get(ViewingProgress, (row.profile_id, row.episode_id))
                if not progress or progress.active_session_id != row.id:
                    raise AppError(
                        409,
                        "playback_changed",
                        "Another player now saves progress for this episode.",
                    )
                progress.position_ms, progress.duration_ms = row.position_ms, row.duration_ms
                progress.updated_at = now
                progress.version += 1
                if row.position_ms >= row.duration_ms * 0.95:
                    progress.completed_at = progress.completed_at or now
                if row.closed_at:
                    progress.active_session_id = None
            return {"version": row.version, "position_ms": row.position_ms, "state": row.state}

    @app.get(prefix + "/playback")
    async def playback_sessions(current: Current) -> Any:
        async with db.sessions() as session:
            rows = (
                await session.execute(
                    select(PlaybackSession, CatalogueTitle)
                    .join(CatalogueEpisode, CatalogueEpisode.id == PlaybackSession.episode_id)
                    .join(CatalogueTitle, CatalogueTitle.id == CatalogueEpisode.title_id)
                    .where(
                        PlaybackSession.user_id == current.user.id,
                        PlaybackSession.closed_at.is_(None),
                        PlaybackSession.expires_at > func.clock_timestamp(),
                    )
                    .order_by(PlaybackSession.updated_at.desc())
                    .limit(100)
                )
            ).all()
            return [
                {
                    "id": row.id,
                    "title": title.name,
                    "device_name": row.device_name,
                    "state": row.state,
                    "updated_at": row.updated_at,
                    "version": row.version,
                }
                for row, title in rows
            ]

    @app.delete(prefix + "/playback/{playback_id}", status_code=204)
    async def stop_playback(playback_id: uuid.UUID, current: Current) -> None:
        async with db.sessions.begin() as session:
            row = await session.get(PlaybackSession, playback_id, with_for_update=True)
            if row is None or row.user_id != current.user.id:
                raise AppError(404, "not_found", "Player session not found.")
            row.closed_at = await session.scalar(select(func.clock_timestamp()))
            row.state = "closed"
            row.version += 1

    @app.api_route(prefix + "/playback/{playback_id}/media", methods=["GET", "HEAD"])
    async def media(
        playback_id: uuid.UUID,
        request: Request,
        current: Current,
        subtitle: int | None = Query(default=None, ge=0, le=1024),
    ) -> Response:
        async with db.sessions() as session:
            row = await session.get(PlaybackSession, playback_id)
            now = await session.scalar(select(func.clock_timestamp()))
            if (
                row is None
                or row.auth_session_id != current.session_id
                or row.user_id != current.user.id
                or row.closed_at
                or row.expires_at <= now
            ):
                raise AppError(404, "not_found", "Player session not found.")
            transfer, asset, report, plan, profile = await transfer_asset(
                session, row.transfer_id, current
            )
            root = await session.get(StorageRoot, asset.root_id)
            if root is None or playback_compatibility(report):
                raise AppError(409, "media_unavailable", "Media cannot be played in this browser.")
            job = await session.get(Job, row.preparation_job_id) if row.preparation_job_id else None
            if job and (
                job.fingerprint != playback.fingerprint(asset, report)
                or job.state != "succeeded"
                or not job.result
            ):
                raise AppError(
                    409,
                    "playback_not_ready",
                    "Playback preparation is not ready. Reopen the player if preparation failed.",
                )
            if not job and (not playback.direct_play(report) or subtitle is not None):
                raise AppError(
                    409, "media_unavailable", "Reopen the player to prepare this format."
                )
        size = asset.size_bytes
        content_type = "video/mp4" if transfer.container == "mp4" else "video/webm"
        try:
            with storage.root(root) as root_fd:
                fd = open_file(root_fd, asset.relative_name)
            info = os.fstat(fd)
            if info.st_nlink != 1 or info.st_size != size:
                os.close(fd)
                raise DownloadError("unsafe_storage_file")
            if job:
                os.close(fd)
                assert job.result
                item = (
                    job.result["media"]
                    if subtitle is None
                    else next((s for s in job.result["subtitles"] if s["index"] == subtitle), None)
                )
                if item is None:
                    raise AppError(404, "not_found", "Subtitle track not found.")
                with playback.cache(settings) as cache_fd:
                    fd = playback.open_output(cache_fd, job, item)
                size = item["size"]
                content_type = "text/vtt" if subtitle is not None else "video/" + item["suffix"]
        except OSError:
            raise DownloadError("storage_unavailable") from None
        try:
            start, end, status = byte_range(request.headers.get("range"), size)
        except ValueError, OverflowError:
            os.close(fd)
            return Response(
                status_code=416,
                headers={"Content-Range": f"bytes */{size}", "Accept-Ranges": "bytes"},
            )
        headers = {
            "Accept-Ranges": "bytes",
            "Content-Length": str(end - start + 1),
            "Content-Disposition": "inline",
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        }
        if status == 206:
            headers["Content-Range"] = f"bytes {start}-{end}/{size}"
        if request.method == "HEAD":
            os.close(fd)
            return Response(status_code=status, headers=headers, media_type=content_type)

        async def chunks() -> Any:
            position, checked = start, time.monotonic()
            while position <= end:
                if time.monotonic() - checked > 10:
                    async with db.sessions() as session:
                        auth = await session.get(AuthSession, current.session_id)
                        active = await session.get(PlaybackSession, playback_id)
                        user = await session.get(User, current.user.id)
                        now = await session.scalar(select(func.clock_timestamp()))
                        if (
                            not auth
                            or auth.revoked_at
                            or auth.expires_at <= now
                            or not active
                            or active.closed_at
                            or active.expires_at <= now
                            or not user
                            or not user.active
                        ):
                            return
                        try:
                            await planning.profile(session, profile.id, current)
                        except AppError:
                            return
                    checked = time.monotonic()
                chunk = await asyncio.to_thread(
                    os.pread, fd, min(256 * 1024, end - position + 1), position
                )
                if not chunk:
                    return
                position += len(chunk)
                yield chunk

        response = DescriptorResponse(
            chunks(), status_code=status, headers=headers, media_type=content_type
        )
        response.descriptor = fd
        return response

    @app.get(prefix + "/playback/{playback_id}/status")
    async def playback_status(playback_id: uuid.UUID, current: Current) -> Any:
        async with db.sessions() as session:
            row = await session.get(PlaybackSession, playback_id)
            now = await session.scalar(select(func.clock_timestamp()))
            if (
                not row
                or row.user_id != current.user.id
                or row.auth_session_id != current.session_id
                or row.closed_at
                or row.expires_at <= now
            ):
                raise AppError(404, "not_found", "Player session not found.")
            _, asset, report, _, _ = await transfer_asset(session, row.transfer_id, current)
            job = await session.get(Job, row.preparation_job_id) if row.preparation_job_id else None
            if not job:
                return {
                    "state": "ready",
                    "subtitles": [],
                    "unsupported_subtitles": 0,
                    "audio_copied": True,
                }
            state, error = job.state, None
            if job.fingerprint != playback.fingerprint(asset, report):
                state, error = "failed", "The media verification changed. Reopen the player."
            elif state == "succeeded":
                if playback.cached(settings, job):
                    state = "ready"
                else:
                    state, error = (
                        "failed",
                        "The playback copy is no longer available. Reopen the player.",
                    )
            elif state in {"failed", "cancelled"}:
                error = {
                    "playback_cache_full": "There is not enough playback cache space. Close other players or adjust the cache limit.",
                    "playback_preparation_timeout": "Playback preparation timed out. Reopen the player to retry.",
                    "playback_closed": "This player was closed or its access changed. Reopen it to continue.",
                }.get(
                    job.error_code or "",
                    "Playback preparation failed. The original is preserved; reopen the player to retry.",
                )
            result = job.result if state == "ready" and job.result else {}
            return {
                "state": state,
                "error": error,
                "audio_copied": result.get("audio_copied", True),
                "unsupported_subtitles": result.get("unsupported_subtitles", 0),
                "subtitles": [
                    {
                        "index": s["index"],
                        "language": s["language"],
                        "label": s["label"],
                        "url": prefix + f"/playback/{row.id}/media?subtitle={s['index']}",
                    }
                    for s in result.get("subtitles", [])
                ],
            }

    from media_platform.grouped_search import add_grouped_routes

    app.state.grouped_search = add_grouped_routes(app, principal, planning, search, titles, counts)
    from media_platform.anime_discovery import add_discovery

    add_discovery(app, principal, app.state.grouped_search, titles, counts)
    from media_platform.site_acquisition import add_site_acquisition

    add_site_acquisition(app, admin, app.state.grouped_search)
    from media_platform.anime_library import add_anime_library

    add_anime_library(app, principal, admin, app.state.grouped_search)


def add_website(app: FastAPI) -> None:
    directory = Path(__file__).parent / "web_static"
    if not (directory / "index.html").is_file():
        return
    app.mount("/assets", StaticFiles(directory=directory / "assets"), name="web-assets")

    @app.get("/{path:path}", include_in_schema=False)
    async def website(path: str) -> Response:
        # Unknown API/media routes must never be disguised as a successful HTML page.
        if path.split("/", 1)[0] in {"api", "health", "assets", "docs", "redoc", "openapi.json"}:
            raise AppError(404, "not_found", "Page not found.")
        return FileResponse(
            directory / "index.html",
            headers={
                "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; media-src 'self' blob:; connect-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'; form-action 'self'",
                "Referrer-Policy": "same-origin",
                "X-Frame-Options": "DENY",
            },
        )
