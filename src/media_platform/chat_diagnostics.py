"""Authorized data retrieval; no host paths, arbitrary SQL or model-generated totals."""

import uuid
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from media_platform.errors import AppError
from media_platform.models import (
    CatalogueEpisode,
    CatalogueTitle,
    DownloadPlan,
    LibraryAsset,
    ProviderFeed,
    Transfer,
    User,
    Watch,
    WorkerHeartbeat,
)
from media_platform.security import Principal


async def diagnostics(session: AsyncSession, profile_id: uuid.UUID) -> str:
    now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
    workers = await session.scalar(
        select(func.count())
        .select_from(WorkerHeartbeat)
        .where(
            WorkerHeartbeat.stopped_at.is_(None),
            WorkerHeartbeat.seen_at >= now - timedelta(seconds=90),
        )
    )
    feeds = list(
        (
            await session.scalars(
                select(ProviderFeed)
                .join(Watch, Watch.feed_id == ProviderFeed.id)
                .where(Watch.profile_id == profile_id)
                .distinct()
                .order_by(ProviderFeed.id)
                .limit(11)
            )
        ).all()
    )
    lines = [f"Worker heartbeats within 90 seconds: {workers or 0}. Snapshot {now.isoformat()}."]
    for feed in feeds[:10]:
        lines.append(
            f"{feed.provider[:64]}: {'enabled' if feed.enabled else 'disabled'}; last success {feed.last_success_at.isoformat() if feed.last_success_at else 'none'}; failures {feed.failures}; status {feed.error_code or 'no recorded error'}; pending mappings {feed.pending_mappings}; next check {feed.next_check_at.isoformat()}; permission expires {feed.permission_expires_at.isoformat()}."
        )
    if not feeds:
        lines.append("No monitored providers in this profile.")
    if len(feeds) > 10:
        lines.append("Showing the first ten providers; inspect remaining watches with /monitor.")
    return "\n".join(lines)


async def largest(session: AsyncSession, current: Principal, offset: int = 0) -> str:
    user = await session.get(User, current.user.id)
    if not user or user.role != "admin":
        raise AppError(403, "forbidden", "Storage totals require an administrator.")
    # One physical asset per title even when multiple profiles/downloads share it.
    links = (
        select(
            CatalogueTitle.id.label("title_id"),
            CatalogueTitle.name,
            LibraryAsset.id.label("asset_id"),
            LibraryAsset.size_bytes,
        )
        .join(CatalogueEpisode, CatalogueEpisode.title_id == CatalogueTitle.id)
        .join(DownloadPlan, DownloadPlan.episode_id == CatalogueEpisode.id)
        .join(Transfer, Transfer.plan_id == DownloadPlan.id)
        .join(LibraryAsset, LibraryAsset.id == Transfer.asset_id)
        .where(Transfer.state == "completed")
        .distinct()
        .subquery()
    )
    query = (
        select(
            links.c.title_id,
            links.c.name,
            func.sum(links.c.size_bytes).label("bytes"),
            func.count().label("files"),
        )
        .group_by(links.c.title_id, links.c.name)
        .order_by(func.sum(links.c.size_bytes).desc(), links.c.title_id)
        .offset(offset)
        .limit(6)
    )
    rows = list((await session.execute(query)).all())
    total = await session.scalar(select(func.coalesce(func.sum(LibraryAsset.size_bytes), 0)))
    lines = [f"Largest titles in the managed library. Recorded unique physical bytes: {total}."]
    lines += [
        f"{name[:100]}: {size} bytes ({size / 1073741824:.2f} GiB), {files} distinct files."
        for _, name, size, files in rows[:5]
    ]
    if not rows:
        lines.append("No completed library titles.")
    lines.append(
        "Database snapshot, not a live disk scan. Cross-title shared files appear in each title; do not add title totals. Unmanaged files and system data are excluded. Use /storage for filesystem free space."
    )
    if len(rows) > 5:
        lines.append(f"/largest {offset + 5}")
    return "\n".join(lines)
