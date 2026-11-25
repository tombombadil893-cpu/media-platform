import uuid
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Query
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from media_platform.errors import AppError
from media_platform.models import (
    CatalogueEpisode,
    Notification,
    NotificationRead,
    ProviderFeed,
    TrackingEpisode,
    Watch,
)
from media_platform.security import Principal
from media_platform.tracking import CAPABILITIES, Tracking
from media_platform.tracking_schemas import FeedSet, FeedState, FeedView, WatchSet, WatchView


def add_tracking_routes(
    app: FastAPI, tracking: Tracking, principal: Callable[..., Any], admin: Callable[..., Any]
) -> None:
    Current = Annotated[Principal, Depends(principal)]
    Admin = Annotated[Principal, Depends(admin)]
    Limit = Annotated[int, Query(ge=1, le=100)]
    Offset = Annotated[int, Query(ge=0, le=100000)]
    prefix = "/api/v1/tracking"

    @app.get(prefix + "/capabilities")
    async def capabilities(current: Current) -> Any:
        return CAPABILITIES

    @app.put(prefix + "/feeds", response_model=FeedView)
    async def set_feed(data: FeedSet, current: Admin) -> Any:
        return await tracking.set_feed(data, current.user.id)

    @app.get(prefix + "/feeds", response_model=list[FeedView])
    async def feeds(current: Admin, limit: Limit = 50, offset: Offset = 0) -> Any:
        async with tracking.db.sessions() as session:
            return (
                await session.scalars(
                    select(ProviderFeed).order_by(ProviderFeed.id).offset(offset).limit(limit)
                )
            ).all()

    @app.post(prefix + "/feeds/{feed_id}/state", response_model=FeedView)
    async def feed_state(feed_id: uuid.UUID, data: FeedState, current: Admin) -> Any:
        return await tracking.feed_state(feed_id, data, current.user.id)

    @app.put(prefix + "/profiles/{profile_id}/watches", response_model=WatchView)
    async def set_watch(profile_id: uuid.UUID, data: WatchSet, current: Current) -> Any:
        return await tracking.set_watch(profile_id, data, current)

    @app.get(prefix + "/profiles/{profile_id}/watches", response_model=list[WatchView])
    async def watches(
        profile_id: uuid.UUID, current: Current, limit: Limit = 50, offset: Offset = 0
    ) -> Any:
        async with tracking.db.sessions() as session:
            await tracking.planning.profile(session, profile_id, current)
            return (
                await session.scalars(
                    select(Watch)
                    .where(Watch.profile_id == profile_id)
                    .order_by(Watch.id)
                    .offset(offset)
                    .limit(limit)
                )
            ).all()

    @app.get(prefix + "/watches/{watch_id}/status")
    async def watch_status(watch_id: uuid.UUID, current: Current) -> Any:
        async with tracking.db.sessions() as session:
            watch = await session.get(Watch, watch_id)
            if watch is None:
                raise AppError(404, "not_found", "Watch not found.")
            await tracking.planning.profile(session, watch.profile_id, current)
            resolution = await tracking.catalogue._resolve(session, watch.record_id)
            current_mapping = (
                resolution.status == "confirmed" and resolution.title_id == watch.title_id
            )
            rows = (
                (
                    await session.execute(
                        select(TrackingEpisode, CatalogueEpisode)
                        .join(CatalogueEpisode, CatalogueEpisode.id == TrackingEpisode.episode_id)
                        .where(TrackingEpisode.watch_id == watch.id)
                        .order_by(CatalogueEpisode.part_id, CatalogueEpisode.number)
                        .limit(200)
                    )
                ).all()
                if current_mapping
                else []
            )
            episodes = [
                {
                    "episode_id": row.episode_id,
                    "part_id": episode.part_id,
                    "number": episode.number,
                    "absolute_number": episode.absolute_number,
                    "status": row.status,
                    "updated_at": row.updated_at,
                    **row.details,
                }
                for row, episode in rows
            ]
            feed = await session.get(ProviderFeed, watch.feed_id)
            assert feed
            return {
                "watch": WatchView.model_validate(watch),
                "mapping_status": "confirmed" if current_mapping else "review_required",
                "episodes": episodes,
                "known_episodes": len(episodes),
                "missing_episode_ids": [
                    e["episode_id"] for e in episodes if e["missing"] and e.get("monitored", True)
                ],
                "latest_aired_episode": None,
                "next_scheduled_episode": None,
                "schedule_status": "not_supplied_by_manifest_v1",
                "provider_last_success_at": feed.last_success_at,
                "provider_error": feed.error_code,
                "pending_mappings": feed.pending_mappings,
            }

    @app.get(prefix + "/profiles/{profile_id}/notifications")
    async def notifications(
        profile_id: uuid.UUID,
        current: Current,
        unread_only: bool = False,
        limit: Limit = 50,
        offset: Offset = 0,
    ) -> Any:
        async with tracking.db.sessions() as session:
            await tracking.planning.profile(session, profile_id, current)
            query = (
                select(Notification, NotificationRead.read_at)
                .outerjoin(
                    NotificationRead,
                    (NotificationRead.notification_id == Notification.id)
                    & (NotificationRead.user_id == current.user.id),
                )
                .where(Notification.profile_id == profile_id)
            )
            if unread_only:
                query = query.where(NotificationRead.notification_id.is_(None))
            rows = (
                await session.execute(
                    query.order_by(Notification.created_at.desc(), Notification.id)
                    .offset(offset)
                    .limit(limit)
                )
            ).all()
            return [
                {
                    "id": n.id,
                    "watch_id": n.watch_id,
                    "episode_id": n.episode_id,
                    "kind": n.kind,
                    "details": n.details,
                    "created_at": n.created_at,
                    "read_at": read,
                }
                for n, read in rows
            ]

    @app.post(prefix + "/notifications/{notification_id}/read")
    async def read_notification(notification_id: uuid.UUID, current: Current) -> Any:
        async with tracking.db.sessions.begin() as session:
            row = await session.get(Notification, notification_id)
            if row is None:
                raise AppError(404, "not_found", "Notification not found.")
            await tracking.planning.profile(session, row.profile_id, current)
            await session.execute(
                insert(NotificationRead)
                .values(notification_id=row.id, user_id=current.user.id)
                .on_conflict_do_nothing()
            )
            return {"status": "read"}
