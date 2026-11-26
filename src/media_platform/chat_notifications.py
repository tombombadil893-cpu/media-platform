"""Bounded plain-text notifications built from canonical and reviewed data."""

import re
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from media_platform.catalogue import normalize_title
from media_platform.models import (
    CatalogueEpisode,
    CataloguePart,
    CatalogueTitle,
    DownloadPlan,
    DubAlias,
    DubGroup,
    Notification,
    ReleaseCandidate,
    Transfer,
)

IMPORTANT = {
    "download_completed",
    "download_failed",
    "dub_upgrade_available",
    "provider_unavailable",
    "provider_recovered",
    "library_attention_required",
}


def allowed(mode: str, kind: str) -> bool:
    return mode == "all" or (mode == "important" and kind in IMPORTANT)


def plain(value: str, limit: int = 100) -> str:
    return re.sub(r"https?://\S+", "[link omitted]", " ".join(value.split()))[:limit]


async def notification_text(session: AsyncSession, notice: Notification) -> str:
    text = (
        "Media update: "
        + notice.kind.replace("_", " ")
        + "\nObserved "
        + notice.created_at.isoformat()
        + "."
    )
    episode = await session.get(CatalogueEpisode, notice.episode_id) if notice.episode_id else None
    if episode:
        title = await session.get(CatalogueTitle, episode.title_id)
        part = await session.get(CataloguePart, episode.part_id)
        if title and part:
            text += f"\n{plain(title.name)} / {plain(part.name, 60)} / episode {episode.number}."
    transfer_id = notice.details.get("transfer_id")
    if transfer_id:
        try:
            transfer = await session.get(Transfer, uuid.UUID(transfer_id))
        except ValueError, TypeError:
            transfer = None
        if transfer and transfer.profile_id == notice.profile_id:
            plan = await session.get(DownloadPlan, transfer.plan_id)
            selected = plan.snapshot.get("selected", {}) if plan else {}
            audio = selected.get("audio") or {}
            group = audio.get("group") or {}
            text += f"\nAudio: {plain(audio.get('language') or 'unknown', 12)} / {plain(group.get('name') or audio.get('kind') or 'unverified')} ."
            text += f"\n/status {transfer.id}"
    candidate_id = notice.details.get("candidate_id")
    if notice.kind == "dub_upgrade_available" and candidate_id and episode:
        try:
            candidate = await session.get(ReleaseCandidate, uuid.UUID(candidate_id))
        except ValueError, TypeError:
            candidate = None
        if candidate and candidate.episode_id == episode.id:
            # Only reviewed canonical aliases provide a named voice group.
            from sqlalchemy import select

            from media_platform.models import SourceRecord

            record = await session.get(SourceRecord, candidate.record_id)
            if record:
                for audio in candidate.payload.get("audio", []):
                    alias = await session.scalar(
                        select(DubAlias).where(
                            DubAlias.provider == record.provider,
                            DubAlias.normalized == normalize_title(audio.get("group_label") or ""),
                        )
                    )
                    group_row = await session.get(DubGroup, alias.group_id) if alias else None
                    if group_row and group_row.active:
                        text += "\nAvailable DUB: " + plain(group_row.name) + "."
    return text + "\nUse /progress or /browse to review."
