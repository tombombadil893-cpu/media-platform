"""Administrator onboarding with explicit identity, episode and English-text reviews."""

import uuid
from typing import TYPE_CHECKING, Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from media_platform.catalogue import conflict, fingerprint
from media_platform.catalogue_schemas import (
    EpisodeCreate,
    EpisodeMappingSet,
    MappingSet,
    PartCreate,
    SynopsisReview,
    TitleCreate,
)
from media_platform.errors import AppError
from media_platform.metadata import Metadata
from media_platform.models import (
    CatalogueEpisode,
    CataloguePart,
    CatalogueTitle,
    EpisodeMapping,
    MetadataDocument,
    SourceRecord,
    SynopsisCandidate,
    TelegramBinding,
    TitleMapping,
    User,
)
from media_platform.security import Principal

if TYPE_CHECKING:
    from media_platform.guided_chat import GuidedChat


class GuidedCatalogue:
    def __init__(self, guided: GuidedChat):
        self.guided, self.catalogue = guided, guided.planning.catalogue

    async def outline(
        self, session: AsyncSession, record: SourceRecord, title_id: uuid.UUID
    ) -> list[dict[str, Any]]:
        document = await session.get(MetadataDocument, record.id)
        if not document or document.revision != record.revision:
            raise conflict("current_metadata_required")
        result = []
        for item in document.document["schedule"]:
            if not item["season"] or not item["number"]:
                continue  # Unknown special numbering requires individual mapping.
            parts = list(
                (
                    await session.scalars(
                        select(CataloguePart).where(
                            CataloguePart.title_id == title_id,
                            CataloguePart.season == item["season"],
                            CataloguePart.kind.in_(["season", "cour"]),
                        )
                    )
                ).all()
            )
            if len(parts) > 1 or (parts and parts[0].kind != "season"):
                raise conflict("choose_cour_mappings_individually")
            part = parts[0] if parts else None
            episode = (
                await session.scalar(
                    select(CatalogueEpisode).where(
                        CatalogueEpisode.part_id == part.id,
                        CatalogueEpisode.number == item["number"],
                    )
                )
                if part
                else None
            )
            mapping = await session.get(EpisodeMapping, (record.id, item["source_episode_id"]))
            result.append(
                {
                    "source_id": item["source_episode_id"],
                    "season": item["season"],
                    "number": item["number"],
                    "name": item["name"],
                    "part_id": str(part.id) if part else None,
                    "episode_id": str(episode.id) if episode else None,
                    "mapping_version": mapping.version if mapping else 0,
                    "previous_episode_id": str(mapping.episode_id) if mapping else None,
                }
            )
        return result

    async def screen(
        self,
        session: AsyncSession,
        binding: TelegramBinding,
        current: Principal,
        action: dict[str, Any],
    ) -> tuple[str, list[tuple[str, dict[str, Any]]], int]:
        op, offset = action["op"], action.get("offset", 0)
        options: list[tuple[str, dict[str, Any]]] = []
        if action.get("fetched", {}).get("error"):
            return (
                f"Metadata request stopped: {action['fetched']['error']}. Local controls remain available.",
                [("Retry metadata request", {k: v for k, v in action.items() if k != "fetched"})],
                15,
            )
        if op == "meta_search":
            for entry in action["fetched"]["results"]:
                options.append(
                    (
                        f"{entry['name']} ({entry['year'] or '?'}) · {entry['type']}",
                        {"op": "meta_preview", "show_id": entry["show_id"]},
                    )
                )
            return (
                "TVmaze metadata matches. Choose the exact show to inspect. These are summaries and schedules, not media downloads. No match creates a local identity automatically.",
                options,
                15,
            )
        if op == "meta_preview":
            value = action["fetched"]
            document = value["document"]
            observation = document["observation"]
            text = f"Metadata review: {observation['titles'][0]['text'][:140]} ({observation['year'] or 'year unknown'}).\nSource: TVmaze show {observation['source_id']}. {len(observation['episodes'])} observed episodes. Genres: {', '.join(document['genres'])[:200]}.\n{document['attribution']}\nImport records source evidence only. Title and episode mappings remain separate; English synopsis needs a full review. No download or monitoring starts."
            if document["truncated"]:
                text += "\nOnly the first 200 source episodes are included; later episodes remain unobserved."
            return (
                text,
                [
                    (
                        "Import reviewed observations (admin)",
                        {"op": "meta_import", "snapshot_id": value["id"]},
                    )
                ],
                2,
            )
        user = await session.get(User, current.user.id)
        if not user or user.role != "admin":
            raise AppError(403, "forbidden", "Shared catalogue changes require an administrator.")
        if op == "meta_import":
            result = await Metadata(self.guided.db, self.guided.settings).import_snapshot(
                binding.profile_id, uuid.UUID(action["snapshot_id"]), current, existing=session
            )
            return (
                "Metadata observations imported. Choose identity and English synopsis reviews next.",
                [("Review source identity", {"op": "source", "record_id": result["record_id"]})],
                15,
            )
        if op == "sources":
            records = list(
                (
                    await session.scalars(
                        select(SourceRecord)
                        .order_by(SourceRecord.provider, SourceRecord.source_id, SourceRecord.id)
                        .offset(offset)
                        .limit(7)
                    )
                ).all()
            )
            for record in records[:6]:
                _, payload = await self.catalogue.snapshot(session, record.id)
                options.append(
                    (
                        f"{payload['titles'][0]['text'][:36]} · {record.provider}",
                        {"op": "source", "record_id": str(record.id)},
                    )
                )
            if offset:
                options.append(
                    ("Previous sources", {"op": "sources", "offset": max(0, offset - 6)})
                )
            if len(records) > 6:
                options.append(("More sources", {"op": "sources", "offset": offset + 6}))
            return (
                "Source observations. Review exact identities, episode mappings and English summaries here. Discover metadata with /metadata TITLE. Acquisition permission remains separate.",
                options,
                15,
            )
        record, payload = await self.catalogue.snapshot(session, uuid.UUID(action["record_id"]))
        mapping = await session.get(TitleMapping, record.id)
        resolution = await self.catalogue._resolve(session, record.id)
        if "revision" in action and (
            record.revision != action["revision"]
            or (mapping.version if mapping else 0) != action["mapping_version"]
        ):
            raise conflict("source_review_stale")
        base: dict[str, Any] = {
            "record_id": str(record.id),
            "revision": record.revision,
            "mapping_version": mapping.version if mapping else 0,
        }
        name = payload["titles"][0]["text"]
        reason = "Explicit administrator review through private guided catalogue"
        if op == "source":
            options = [("Map to an existing title", {**base, "op": "source_titles"})]
            if record.provider == "aniliberty" and record.source_id.isdigit():
                options.append(
                    (
                        "Review provider torrent files",
                        {"op": "anime_preview", "release_id": int(record.source_id)},
                    )
                )
            for kind in (
                ["anime", "tv"]
                if payload.get("format") == "series" or payload.get("format") is None
                else [payload.get("kind") or "anime"]
            ):
                options.append(
                    (
                        f"Create distinct {kind} title",
                        {**base, "op": "source_create_review", "kind": kind},
                    )
                )
            if resolution.status == "confirmed":
                options.extend(
                    [
                        ("Review episode mappings", {**base, "op": "source_episodes"}),
                        ("Review English synopses", {**base, "op": "source_synopses"}),
                    ]
                )
                if await session.get(MetadataDocument, record.id):
                    options.append(
                        ("Review numbered season outline", {**base, "op": "source_outline"})
                    )
            return (
                f"{name[:120]} ({payload.get('year') or '?'})\n{record.provider} / {record.source_id}; observation {record.revision}; mapping {resolution.status}.\nSelecting a similarly named title is an explicit identity decision. A metadata mapping never grants media acquisition.",
                options,
                15,
            )
        if op == "source_titles":
            titles = list(
                (
                    await session.scalars(
                        select(CatalogueTitle)
                        .order_by(CatalogueTitle.name, CatalogueTitle.id)
                        .offset(offset)
                        .limit(7)
                    )
                ).all()
            )
            options = [
                (
                    f"{t.name} ({t.year or '?'}) · {t.kind}",
                    {**base, "op": "source_map_review", "title_id": str(t.id)},
                )
                for t in titles[:6]
            ]
            self.guided.pages(options, {**base, "op": op}, offset, offset + len(titles))
            return (
                f"Explicitly match {name[:100]} to one canonical title. Choose the correct season/version; similar names stay separate.",
                options,
                15,
            )
        if op in {
            "source_map_review",
            "source_map_save",
            "source_create_review",
            "source_create_save",
        }:
            creating = op.startswith("source_create")
            if creating and not payload.get("format") and not action.get("format"):
                formats = (
                    ["series"]
                    if action["kind"] == "tv"
                    else ["series", "movie", "ova", "ona", "special"]
                )
                return (
                    "The provider has not supplied a supported format. Choose the canonical format explicitly before reviewing the new title.",
                    [(value, {**action, "format": value}) for value in formats],
                    15,
                )
            title = (
                None
                if creating
                else await self.catalogue.title(session, uuid.UUID(action["title_id"]))
            )
            if creating:
                description = f"Create a distinct {action['kind']} / {action.get('format') or payload.get('format')} title: {name[:140]}"
            else:
                assert title
                description = f"Map to {title.name[:140]} ({title.year or '?'}) / {title.kind}"
            if op.endswith("_review"):
                return (
                    f"Review identity: {record.provider} / {record.source_id}, observation {record.revision}.\n{description}. Previous target: {mapping.title_id if mapping else 'none'}.\nNo acquisition, episode mapping or English-text approval is included.",
                    [
                        (
                            "Confirm identity mapping",
                            {**action, "op": op.replace("_review", "_save")},
                        )
                    ],
                    2,
                )
            if creating:
                title = await self.catalogue.create_title(
                    TitleCreate(
                        name=name,
                        kind=action["kind"],
                        format=action.get("format") or payload["format"],
                        year=payload.get("year"),
                    ),
                    current.user.id,
                    transaction=session,
                )
            assert title
            await self.catalogue.set_mapping(
                record.id,
                MappingSet(
                    state="confirmed",
                    title_id=title.id,
                    observation_revision=record.revision,
                    version=base["mapping_version"],
                    reason=reason,
                ),
                current.user.id,
                transaction=session,
            )
            return (
                f"Identity saved: {title.name[:100]}. Episode mappings and synopsis approval remain separate.",
                [("Continue onboarding", {"op": "source", "record_id": str(record.id)})],
                15,
            )
        if resolution.status != "confirmed" or not resolution.title_id:
            raise conflict("confirmed_title_required")
        title_id = resolution.title_id
        if op == "source_synopses":
            candidates = list(
                (
                    await session.scalars(
                        select(SynopsisCandidate)
                        .where(
                            SynopsisCandidate.record_id == record.id,
                            SynopsisCandidate.last_revision == record.revision,
                        )
                        .order_by(SynopsisCandidate.id)
                    )
                ).all()
            )
            return (
                "Read the complete text before confirming that it is English. This review controls synopsis publication and plot discovery.",
                [
                    (
                        f"Synopsis {n + 1} · {c.review} · {len(c.text)} characters",
                        {
                            **base,
                            "op": "source_synopsis",
                            "candidate_id": str(c.id),
                            "version": c.version,
                        },
                    )
                    for n, c in enumerate(candidates)
                ],
                15,
            )
        if op in {"source_synopsis", "source_synopsis_save"}:
            candidate = await session.get(SynopsisCandidate, uuid.UUID(action["candidate_id"]))
            if (
                not candidate
                or candidate.record_id != record.id
                or candidate.version != action["version"]
                or candidate.last_revision != record.revision
            ):
                raise conflict("synopsis_review_stale")
            if op == "source_synopsis_save":
                await self.catalogue.review_synopsis(
                    candidate.id,
                    SynopsisReview(review=action["review"], version=candidate.version),
                    current.user.id,
                    transaction=session,
                )
                return (
                    f"Synopsis review saved: {action['review']}. Source attribution is retained.",
                    [("Source", {"op": "source", "record_id": str(record.id)})],
                    15,
                )
            chunk = candidate.text[offset : offset + 1200]
            if offset + 1200 < len(candidate.text):
                options.append(("Continue reading", {**action, "offset": offset + 1200}))
            else:
                options.append(
                    (
                        "Confirm this is English",
                        {**action, "op": "source_synopsis_save", "review": "verified_english"},
                    )
                )
            options.append(
                ("Reject synopsis", {**action, "op": "source_synopsis_save", "review": "rejected"})
            )
            return (
                f"Synopsis review (spoilers) {offset + 1}–{offset + len(chunk)} / {len(candidate.text)}:\n{chunk}\n{candidate.attribution[:300]}",
                options,
                2,
            )
        if op == "source_episodes":
            episodes = payload["episodes"]
            options = [
                (
                    f"Source {e['number']} · {e['kind']}",
                    {**base, "op": "source_episode_choices", "source_id": e["source_episode_id"]},
                )
                for e in episodes[offset : offset + 6]
            ]
            self.guided.pages(options, {**base, "op": op}, offset, len(episodes))
            return (
                "Choose the source episode to map. Source numbering and canonical numbering can differ.",
                options,
                15,
            )
        if op == "source_episode_choices":
            rows = list(
                (
                    await session.execute(
                        select(CatalogueEpisode, CataloguePart)
                        .join(CataloguePart, CatalogueEpisode.part_id == CataloguePart.id)
                        .where(CatalogueEpisode.title_id == title_id)
                        .order_by(
                            CataloguePart.season,
                            CataloguePart.number,
                            CatalogueEpisode.number,
                            CatalogueEpisode.id,
                        )
                        .offset(offset)
                        .limit(7)
                    )
                ).all()
            )
            ep_mapping = await session.get(EpisodeMapping, (record.id, action["source_id"]))
            options = [
                (
                    f"{p.name} / episode {e.number}",
                    {
                        **base,
                        "op": "source_episode_review",
                        "source_id": action["source_id"],
                        "episode_id": str(e.id),
                        "episode_version": ep_mapping.version if ep_mapping else 0,
                    },
                )
                for e, p in rows[:6]
            ]
            self.guided.pages(options, action, offset, offset + len(rows))
            return (
                "Choose the exact canonical episode. If none exists, review the metadata season outline or create the canonical episode through the catalogue API.",
                options,
                15,
            )
        if op in {"source_episode_review", "source_episode_save"}:
            episode = await session.get(CatalogueEpisode, uuid.UUID(action["episode_id"]))
            if not episode or episode.title_id != title_id:
                raise conflict("episode_title_mismatch")
            part = await session.get(CataloguePart, episode.part_id)
            assert part
            if op == "source_episode_save":
                await self.catalogue.set_episode_mapping(
                    record.id,
                    action["source_id"],
                    EpisodeMappingSet(
                        episode_id=episode.id,
                        version=action["episode_version"],
                        observation_revision=record.revision,
                        mapping_version=resolution.mapping_version,
                        reason=reason,
                    ),
                    current.user.id,
                    transaction=session,
                )
                return (
                    "Episode mapping saved. Release/file selection and download confirmation remain separate.",
                    [("Source", {"op": "source", "record_id": str(record.id)})],
                    15,
                )
            return (
                f"Review source episode {action['source_id']} → {part.name[:100]} / episode {episode.number}. No download starts.",
                [("Confirm episode mapping", {**action, "op": "source_episode_save"})],
                2,
            )
        if op in {"source_outline", "source_outline_save"}:
            outline = await self.outline(session, record, title_id)
            if not outline:
                return (
                    "No unambiguous numbered regular episodes. Map specials and unknown numbering individually.",
                    [],
                    15,
                )
            outline_hash = fingerprint(outline)
            if action.get("outline_hash") and action["outline_hash"] != outline_hash:
                raise conflict("outline_review_stale")
            if op == "source_outline_save":
                parts: dict[int, CataloguePart] = {}
                for item in outline:
                    season = item["season"]
                    part = parts.get(season)
                    if not part:
                        part = (
                            await session.get(CataloguePart, uuid.UUID(item["part_id"]))
                            if item["part_id"]
                            else await self.catalogue.create_part(
                                title_id,
                                PartCreate(name=f"Season {season}", kind="season", season=season),
                                current.user.id,
                                transaction=session,
                            )
                        )
                        assert part
                        parts[season] = part
                    episode = (
                        await session.get(CatalogueEpisode, uuid.UUID(item["episode_id"]))
                        if item["episode_id"]
                        else await self.catalogue.create_episode(
                            part.id,
                            EpisodeCreate(number=item["number"], name=item["name"]),
                            current.user.id,
                            transaction=session,
                        )
                    )
                    assert episode
                    await self.catalogue.set_episode_mapping(
                        record.id,
                        item["source_id"],
                        EpisodeMappingSet(
                            episode_id=episode.id,
                            version=item["mapping_version"],
                            observation_revision=record.revision,
                            mapping_version=resolution.mapping_version,
                            reason=reason,
                        ),
                        current.user.id,
                        transaction=session,
                    )
                return (
                    f"Saved {len(outline)} reviewed regular episode mappings. Specials and unknown numbering were excluded. No media was queued.",
                    [("Source", {"op": "source", "record_id": str(record.id)})],
                    15,
                )
            lines = [
                f"Review {len(outline)} regular episode mappings. Specials/unknown numbers excluded. Existing links may be replaced only as displayed. No downloads."
            ]
            for item in outline[offset : offset + 6]:
                lines.append(
                    f"Source {item['source_id']} → S{item['season']} E{item['number']}: {'existing episode' if item['episode_id'] else 'create episode'}. Previous link: {item['previous_episode_id'] or 'none'}."
                )
            if offset + 6 < len(outline):
                options.append(
                    (
                        "Continue outline review",
                        {
                            **base,
                            "op": "source_outline",
                            "offset": offset + 6,
                            "outline_hash": outline_hash,
                        },
                    )
                )
            else:
                options.append(
                    (
                        "Save reviewed season outline",
                        {**base, "op": "source_outline_save", "outline_hash": outline_hash},
                    )
                )
            return "\n".join(lines), options, 2
        raise AppError(422, "invalid_action", "Unsupported source review.")
