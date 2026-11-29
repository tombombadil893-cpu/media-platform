"""Read-only presentation assembled from current confirmed metadata, never inferred identity."""

from typing import Any

from sqlalchemy import select

from media_platform.models import MetadataDocument, SourceRecord, TitleMapping


async def presentation(
    planning: Any, entries: list[dict[str, Any]], title_id: Any = None
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "aliases": list(dict.fromkeys(t for e in entries for t in e.get("titles", []))),
        "year": next((e["year"] for e in entries if e.get("year")), None),
        "genres": [],
        "rating": None,
        "total_episodes": None,
        "airing_status": None,
        "next_episode_at": None,
        "synopsis": {"status": "missing_verified_english", "text": None},
        "schedule": [],
    }
    for entry in entries:
        metadata = entry.get("metadata") or {}
        for key in ("genres", "rating", "total_episodes", "airing_status"):
            if metadata.get(key) and not result.get(key):
                result[key] = metadata[key]
    async with planning.db.sessions() as session:
        if not title_id:
            for entry in entries:
                record = await session.scalar(
                    select(SourceRecord).where(
                        SourceRecord.provider == entry["provider"],
                        SourceRecord.source_id == entry["source_id"],
                    )
                )
                if record:
                    resolved = await planning.catalogue._resolve(session, record.id)
                    if resolved.status == "confirmed":
                        title_id = resolved.title_id
                        break
        if title_id:
            documents = (
                await session.execute(
                    select(MetadataDocument, SourceRecord)
                    .join(SourceRecord, SourceRecord.id == MetadataDocument.record_id)
                    .join(TitleMapping, TitleMapping.record_id == SourceRecord.id)
                    .where(
                        TitleMapping.title_id == title_id,
                        TitleMapping.state == "confirmed",
                        TitleMapping.identity_fingerprint == SourceRecord.identity_fingerprint,
                        MetadataDocument.revision == SourceRecord.revision,
                    )
                )
            ).all()
            for document, _ in documents:
                result["genres"] = list(
                    dict.fromkeys(result["genres"] + document.document.get("genres", []))
                )
                result["schedule"].extend(document.document.get("schedule", []))
    if title_id:
        result["synopsis"] = await planning.catalogue.synopsis(title_id, False)
        result["title_id"] = str(title_id)
    from datetime import UTC, datetime

    future = []
    for episode in result["schedule"]:
        if episode.get("air_at"):
            try:
                value = datetime.fromisoformat(episode["air_at"].replace("Z", "+00:00"))
                if value > datetime.now(UTC):
                    future.append(value)
            except ValueError:
                pass
    result["next_episode_at"] = min(future).isoformat() if future else None
    return result
