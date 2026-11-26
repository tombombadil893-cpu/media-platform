"""Attributed air dates are evidence about broadcast schedules, never DUB availability."""

import uuid
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from media_platform.catalogue import episode_fingerprint
from media_platform.catalogue_schemas import SourceEpisode
from media_platform.models import (
    CatalogueEpisode,
    CataloguePart,
    CatalogueTitle,
    EpisodeMapping,
    MetadataDocument,
    SourceRecord,
    TitleMapping,
    Watch,
)


async def calendar(
    session: AsyncSession, profile_id: uuid.UUID, offset: int = 0, title_id: uuid.UUID | None = None
) -> str:
    now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
    query = (
        select(MetadataDocument, SourceRecord, TitleMapping, CatalogueTitle)
        .join(SourceRecord, SourceRecord.id == MetadataDocument.record_id)
        .join(TitleMapping, TitleMapping.record_id == SourceRecord.id)
        .join(CatalogueTitle, CatalogueTitle.id == TitleMapping.title_id)
        .where(
            TitleMapping.state == "confirmed",
            TitleMapping.identity_fingerprint == SourceRecord.identity_fingerprint,
            MetadataDocument.revision == SourceRecord.revision,
        )
    )
    if title_id:
        query = query.where(CatalogueTitle.id == title_id)
    else:
        query = query.where(
            CatalogueTitle.id.in_(
                select(Watch.title_id).where(
                    Watch.profile_id == profile_id, Watch.enabled.is_(True)
                )
            )
        )
    documents = list((await session.execute(query.order_by(SourceRecord.id).limit(101))).all())
    entries = []
    for document, record, title_mapping, title in documents[:100]:
        source_episodes = {
            e["source_episode_id"]: SourceEpisode.model_validate(e)
            for e in document.document["observation"]["episodes"]
        }
        for scheduled in document.document["schedule"]:
            if not scheduled.get("air_at"):
                continue
            air_at = datetime.fromisoformat(scheduled["air_at"])
            if air_at < now:
                continue
            eid = scheduled["source_episode_id"]
            mapping = await session.get(EpisodeMapping, (record.id, eid))
            source = source_episodes.get(eid)
            if (
                not mapping
                or not source
                or mapping.mapping_version != title_mapping.version
                or mapping.episode_fingerprint != episode_fingerprint(source)
            ):
                continue
            episode = await session.get(CatalogueEpisode, mapping.episode_id)
            if not episode or episode.title_id != title.id:
                continue
            part = await session.get(CataloguePart, episode.part_id)
            assert part
            entries.append(
                (
                    air_at,
                    str(episode.id),
                    f"{title.name[:80]} / {part.name[:40]} / episode {episode.number}: {air_at.isoformat()}.\nSource: TVmaze show {record.source_id}; fetched {document.fetched_at.isoformat()}."
                    + (
                        " Schedule snapshot is older than 24 hours."
                        if now - document.fetched_at > timedelta(hours=24)
                        else ""
                    ),
                )
            )
    entries.sort(key=lambda e: (e[0], e[1]))
    lines = [e[2] for e in entries[offset : offset + 5]]
    if not lines:
        lines = ["No future air dates with current reviewed episode mappings in this selection."]
    lines.append(
        "Air dates can change and do not establish availability, a Russian DUB release or download permission. TVmaze / CC BY-SA; https://www.tvmaze.com. Refresh metadata explicitly with /metadata TITLE."
    )
    if len(entries) > offset + 5:
        lines.append(
            f"/calendar {offset + 5}"
            if not title_id
            else "Open this title's schedule for later dates."
        )
    if len(documents) > 100:
        lines.append(
            "Limited to 100 mapped metadata sources; inspect individual titles for other sources."
        )
    return "\n\n".join(lines)
