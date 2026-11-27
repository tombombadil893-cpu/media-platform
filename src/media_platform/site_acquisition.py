"""Explicit episode/file and publisher-trust review for on-demand site releases."""

import uuid
from datetime import timedelta
from time import monotonic
from typing import Any, Literal

from fastapi import Depends, FastAPI
from pydantic import Field, SecretStr
from sqlalchemy import func, select

from media_platform.anime_grouping import signature
from media_platform.anime_sites import LABELS
from media_platform.catalogue import conflict, episode_fingerprint, lock_key
from media_platform.catalogue_schemas import (
    AliasInput,
    EpisodeCreate,
    EpisodeMappingSet,
    MappingSet,
    ObservationInput,
    PartCreate,
    Reason,
    SourceEpisode,
    TitleCreate,
)
from media_platform.errors import AppError
from media_platform.models import (
    AcquisitionSource,
    CatalogueEpisode,
    CataloguePart,
    EpisodeMapping,
    MetadataSnapshot,
    ReleaseCandidate,
    SourceRecord,
    TitleMapping,
    User,
)
from media_platform.planning_schemas import AudioTrack, ReleaseInput, SourcePermissionSet
from media_platform.schemas import Input
from media_platform.torrent_schemas import TorrentResourceCreate
from media_platform.torrents import Torrents


class SitePreview(Input):
    snapshot: uuid.UUID
    group: int = Field(ge=0, le=1000)
    entry: int = Field(ge=0, le=100)
    torrent_id: str = Field(pattern=r"^[0-9]{1,15}$")


class SiteReview(SitePreview):
    file_index: int = Field(ge=0, le=1023)
    episode: int = Field(ge=1, le=100000)
    source_episode_id: str = Field(min_length=1, max_length=128)
    title_id: uuid.UUID | None = None
    format: Literal["series", "movie", "ova", "ona", "special"]
    season: int = Field(default=1, ge=1, le=1000)
    cour: int | None = Field(default=None, ge=1, le=1000)
    permission_reason: Reason
    trust_publisher_voice: Literal[True]


class SiteConfirm(Input):
    review_id: uuid.UUID


def episode_index(
    preview: dict[str, Any], selection: SiteReview, provider: str
) -> list[dict[str, Any]]:
    """Publisher observations only: these rows create no canonical episode mappings."""
    kind = "regular" if selection.format == "series" else selection.format
    if provider == "anidub":
        values = [
            {
                "source_episode_id": f"torrent-{selection.torrent_id}-file-{f['index']}",
                "number": f["episode_hint"],
            }
            for f in preview["files"]
            if f.get("episode_hint")
        ]
    else:
        values = preview.get("episodes", [])
    result = {
        e["source_episode_id"]: {
            "source_episode_id": e["source_episode_id"],
            "number": str(e["number"]),
            "kind": kind,
            "numbering": "local",
        }
        for e in values
    }
    selected = {
        "source_episode_id": selection.source_episode_id,
        "number": str(selection.episode),
        "kind": kind,
        "numbering": "local",
    }
    # Retain the reviewed selection even when a large publisher index is bounded.
    result.pop(selection.source_episode_id, None)
    ordered = sorted(result.values(), key=lambda e: (int(e["number"]), e["source_episode_id"]))
    return sorted([selected, *ordered[:199]], key=lambda e: e["source_episode_id"])


def add_site_acquisition(app: FastAPI, admin: Any, service: Any) -> None:
    planning, settings = service.planning, service.settings
    catalogue, db = planning.catalogue, planning.db
    torrents = Torrents(db, settings)

    async def authorize(session: Any, profile_id: uuid.UUID, current: Any) -> None:
        await planning.profile(session, profile_id, current, owner=True)
        user = await session.get(User, current.user.id, populate_existing=True)
        if not user or user.role != "admin":
            raise AppError(403, "admin_required", "An administrator must review this source.")

    async def selected(
        profile_id: uuid.UUID, data: SitePreview, current: Any
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        entries = await service.load(profile_id, current, str(data.snapshot), data.group)
        if data.entry >= len(entries):
            raise conflict("search_selection_changed")
        entry = entries[data.entry]
        if entry["provider"] not in settings.anime_sites:
            raise conflict("provider_not_configured")
        preview = await service.preview(entry, data.torrent_id)
        await service.load(profile_id, current, str(data.snapshot), data.group)
        async with catalogue.write() as session:
            await authorize(session, profile_id, current)
        return entry, preview

    @app.post("/api/v1/web/profiles/{profile_id}/site-preview")
    async def preview(
        profile_id: uuid.UUID, data: SitePreview, current: Any = Depends(admin)
    ) -> Any:
        entry, value = await selected(profile_id, data, current)
        return {
            "provider": LABELS[entry["provider"]],
            "files": value["files"],
            "voice_attested": value["voice_attested"],
        }

    @app.post("/api/v1/web/profiles/{profile_id}/site-review")
    async def review(profile_id: uuid.UUID, data: SiteReview, current: Any = Depends(admin)) -> Any:
        entry, preview = await selected(profile_id, data, current)
        file = next((f for f in preview["files"] if f["index"] == data.file_index), None)
        if not file or not preview["voice_attested"]:
            raise conflict("provider_evidence_required")
        if entry.get("format") and entry["format"] != data.format:
            raise conflict("provider_format_changed")
        if entry["provider"] == "animevost":
            episode = next(
                (
                    e
                    for e in preview["episodes"]
                    if e["source_episode_id"] == data.source_episode_id
                    and e["number"] == data.episode
                ),
                None,
            )
            if not episode or data.torrent_id != data.source_episode_id:
                raise conflict("provider_episode_changed")
        else:
            expected_id = f"torrent-{data.torrent_id}-file-{file['index']}"
            if entry["provider"] == "anistar" and any(
                e.get("torrent_id") == data.torrent_id and e["number"] == data.episode
                for e in preview.get("episodes", [])
            ):
                expected_id = f"torrent-{data.torrent_id}"
            if data.source_episode_id != expected_id or file["episode_hint"] not in {
                None,
                data.episode,
            }:
                raise conflict("provider_file_selection_changed")
        if data.format == "movie" and data.episode != 1:
            raise conflict("invalid_movie_number")
        selected_torrent = next(
            (t for t in preview.get("torrents", []) if t["id"] == data.torrent_id), None
        )
        if selected_torrent and selected_torrent.get("episode") not in {None, data.episode}:
            raise conflict("provider_episode_changed")
        # Validate all network capabilities before presenting a confirmation.
        private = {
            "metainfo_base64": preview["metainfo_base64"],
            "peers": [],
            "use_trackers": not bool(preview.get("https_seed")),
            "https_seed": preview.get("https_seed"),
        }
        from media_platform.torrent_meta import parse

        torrents.routes(parse(private["metainfo_base64"]), private)
        async with catalogue.write() as session:
            await authorize(session, profile_id, current)
            await lock_key(session, "dub-registry")
            record = await session.scalar(
                select(SourceRecord).where(
                    SourceRecord.provider == entry["provider"],
                    SourceRecord.source_id == entry["source_id"],
                )
            )
            mapping = await catalogue._resolve(session, record.id) if record else None
            if mapping and mapping.status not in {
                "confirmed",
                "unmatched",
                "suggested",
                "external_id",
            }:
                raise conflict("manual_identity_review_required")
            if (
                mapping
                and mapping.status == "confirmed"
                and str(mapping.title_id) != str(data.title_id)
            ):
                raise conflict("existing_mapping_must_be_preserved")
            if data.title_id:
                title = await catalogue.title(session, data.title_id)
                if title.kind != "anime" or title.format != data.format:
                    raise conflict("incompatible_title")
                name = title.name
            else:
                name = signature(entry)["name"] if data.format == "series" else entry["titles"][0]
            source = await session.get(AcquisitionSource, entry["provider"])
            if source and source.requires_seeding:
                raise conflict("seeding_required")
            await torrents.downloads.roots(session)
            now = await session.scalar(select(func.clock_timestamp()))
            review_id = uuid.uuid4()
            for key in list(service.review_resources):
                if service.review_resources[key][0] <= monotonic():
                    del service.review_resources[key]
            service.review_resources[str(review_id)] = (monotonic() + 600, private)
            while len(service.review_resources) > 64:
                service.review_resources.popitem(last=False)
            document = {
                "provider": "site_review",
                "profile_id": str(profile_id),
                "selection": data.model_dump(mode="json"),
                "entry": entry,
                "file": file,
                "episode_index": episode_index(preview, data, entry["provider"]),
                "info_hash": preview["info_hash"],
                "record_id": str(record.id) if record else None,
                "record_revision": record.revision if record else 0,
                "mapping_version": mapping.mapping_version if mapping else 0,
                "permission_version": source.version if source else 0,
                "name": name,
                "title_version": title.version if data.title_id else None,
            }
            session.add(
                MetadataSnapshot(
                    id=review_id,
                    actor_id=current.user.id,
                    session_id=current.session_id,
                    expires_at=now + timedelta(minutes=10),
                    document=document,
                )
            )
            return {
                "review_id": review_id,
                "name": name,
                "season": data.season,
                "cour": data.cour,
                "format": data.format,
                "episode": data.episode,
                "file": file,
                "provider": LABELS[entry["provider"]],
                "new_title": not data.title_id,
                "quality": "Verified after transfer against your saved policy",
                "permission_reason": data.permission_reason,
            }

    @app.post("/api/v1/web/profiles/{profile_id}/site-confirm")
    async def confirm(
        profile_id: uuid.UUID, data: SiteConfirm, current: Any = Depends(admin)
    ) -> Any:
        async with catalogue.write() as session:
            await authorize(session, profile_id, current)
            await lock_key(session, "dub-registry")
            row = await session.get(MetadataSnapshot, data.review_id, with_for_update=True)
            now = await session.scalar(select(func.clock_timestamp()))
            if (
                not row
                or row.actor_id != current.user.id
                or row.session_id != current.session_id
                or row.expires_at <= now
                or row.document.get("provider") != "site_review"
                or row.document.get("profile_id") != str(profile_id)
            ):
                raise conflict("provider_review_expired")
            doc = row.document
            if doc.get("result"):
                return doc["result"]
            resource = service.review_resources.get(str(row.id))
            if not resource or resource[0] <= monotonic():
                raise conflict("provider_review_expired")
            private = resource[1]
            selection = SiteReview.model_validate(doc["selection"])
            entry, provider = doc["entry"], doc["entry"]["provider"]
            if provider not in settings.anime_sites:
                raise conflict("provider_not_configured")
            await lock_key(session, f"source|{provider}|{entry['source_id']}")
            record = await session.scalar(
                select(SourceRecord)
                .where(
                    SourceRecord.provider == provider, SourceRecord.source_id == entry["source_id"]
                )
                .with_for_update()
            )
            if (record.revision if record else 0) != doc["record_revision"]:
                raise conflict("source_changed")
            old_mapping = await session.get(TitleMapping, record.id) if record else None
            if (old_mapping.version if old_mapping else 0) != doc["mapping_version"]:
                raise conflict("mapping_changed")
            source = await session.get(AcquisitionSource, provider, with_for_update=True)
            if (source.version if source else 0) != doc["permission_version"]:
                raise conflict("source_permission_changed")
            if source and source.requires_seeding:
                raise conflict("seeding_required")
            if not source or not source.allow_torrent:
                await planning.set_source(
                    provider,
                    SourcePermissionSet(
                        version=doc["permission_version"],
                        allow_http=source.allow_http if source else False,
                        allow_torrent=True,
                        reason=selection.permission_reason,
                    ),
                    current.user.id,
                    transaction=session,
                )
            title = (
                await catalogue.title(session, selection.title_id)
                if selection.title_id
                else await catalogue.create_title(
                    TitleCreate(
                        name=doc["name"],
                        kind="anime",
                        format=selection.format,
                        year=entry.get("year"),
                        aliases=[AliasInput(text=t) for t in entry["titles"]],
                    ),
                    current.user.id,
                    transaction=session,
                )
            )
            if selection.title_id and title.version != doc["title_version"]:
                raise conflict("title_changed")
            part_kind = (
                ("cour" if selection.cour else "season")
                if selection.format == "series"
                else selection.format
            )
            season = selection.season if part_kind in {"season", "cour"} else 0
            part = await session.scalar(
                select(CataloguePart).where(
                    CataloguePart.title_id == title.id,
                    CataloguePart.kind == part_kind,
                    CataloguePart.season == season,
                    CataloguePart.number == (selection.cour or 1),
                )
            )
            if not part:
                part = await catalogue.create_part(
                    title.id,
                    PartCreate(
                        kind=part_kind,
                        season=season,
                        number=selection.cour or 1,
                        name=f"Season {season}" if season else selection.format.title(),
                    ),
                    current.user.id,
                    transaction=session,
                )
            if old_mapping and (
                old_mapping.title_id != title.id or old_mapping.part_id not in {None, part.id}
            ):
                raise conflict("existing_mapping_must_be_preserved")
            episode = await session.scalar(
                select(CatalogueEpisode).where(
                    CatalogueEpisode.part_id == part.id,
                    CatalogueEpisode.number == selection.episode,
                )
            )
            if not episode:
                episode = await catalogue.create_episode(
                    part.id,
                    EpisodeCreate(number=selection.episode),
                    current.user.id,
                    transaction=session,
                )
            source_episode = next(
                e
                for e in doc["episode_index"]
                if e["source_episode_id"] == selection.source_episode_id
            )
            if record:
                _, observation = await catalogue.snapshot(session, record.id, lock=True)
                episodes = {e["source_episode_id"]: e for e in observation["episodes"]}
            else:
                observation = {
                    "titles": [{"text": t, "language": "und"} for t in entry["titles"]],
                    "kind": "anime",
                    "format": selection.format,
                    "year": entry.get("year"),
                }
                episodes = {}
            # Never discard earlier observations to make room for another pack.
            # Existing source revisions still fence actual publisher evidence changes.
            if selection.source_episode_id not in episodes and len(episodes) >= 200:
                raise conflict("provider_episode_limit")
            episodes[selection.source_episode_id] = source_episode
            for observed in doc["episode_index"]:
                if observed["source_episode_id"] in episodes or len(episodes) < 200:
                    episodes[observed["source_episode_id"]] = observed
            observation.update(
                provider=provider,
                source_id=entry["source_id"],
                observed_at=now,
                episodes=sorted(episodes.values(), key=lambda e: e["source_episode_id"]),
            )
            record = await catalogue.ingest(
                ObservationInput.model_validate(observation), current.user.id, transaction=session
            )
            if not old_mapping:
                mapping = await catalogue.set_mapping(
                    record.id,
                    MappingSet(
                        state="confirmed",
                        title_id=title.id,
                        part_id=part.id,
                        observation_revision=record.revision,
                        reason="User reviewed the exact provider title and episode selection.",
                    ),
                    current.user.id,
                    transaction=session,
                )
            else:
                mapping = old_mapping
                resolution = await catalogue._resolve(session, record.id)
                if resolution.status != "confirmed":
                    raise conflict("manual_identity_review_required")
            existing = await session.get(EpisodeMapping, (record.id, selection.source_episode_id))
            if existing and existing.episode_id != episode.id:
                raise conflict("existing_episode_mapping_must_be_preserved")
            bound = (
                existing
                if (
                    existing
                    and existing.mapping_version == mapping.version
                    and existing.episode_fingerprint
                    == episode_fingerprint(SourceEpisode.model_validate(source_episode))
                )
                else await catalogue.set_episode_mapping(
                    record.id,
                    selection.source_episode_id,
                    EpisodeMappingSet(
                        episode_id=episode.id,
                        version=existing.version if existing else 0,
                        mapping_version=mapping.version,
                        observation_revision=record.revision,
                        reason="User reviewed this exact episode and torrent file.",
                    ),
                    current.user.id,
                    transaction=session,
                )
            )
            file = doc["file"]
            release_id = f"torrent-{selection.torrent_id}-file-{file['index']}"
            previous = await session.scalar(
                select(ReleaseCandidate).where(
                    ReleaseCandidate.record_id == record.id,
                    ReleaseCandidate.source_episode_id == selection.source_episode_id,
                    ReleaseCandidate.release_id == release_id,
                )
            )
            release = ReleaseInput(
                record_id=record.id,
                source_episode_id=selection.source_episode_id,
                release_id=release_id,
                observation_revision=record.revision,
                mapping_version=mapping.version,
                episode_mapping_version=bound.version,
                version=previous.version if previous else 0,
                observed_at=now,
                valid_until=now + timedelta(hours=1),
                availability="available",
                protocol="torrent",
                verification_mode="torrent_probe",
                torrent_info_hash=doc["info_hash"],
                torrent_file_index=file["index"],
                container=file["container"],
                size_bytes=file["size_bytes"],
                audio=[
                    AudioTrack.model_validate(
                        {
                            "track_id": "publisher-voice",
                            "language": "ru",
                            "language_evidence": "trusted_metadata",
                            "kind": "dub",
                            "kind_evidence": "trusted_metadata",
                            "group_label": LABELS[provider],
                            "group_evidence": "trusted_metadata",
                        }
                    )
                ],
            )
            if (
                previous
                and previous.valid_until > now
                and ReleaseInput.model_validate(previous.payload).model_dump(
                    exclude={"version", "observed_at", "valid_until"}
                )
                == release.model_dump(exclude={"version", "observed_at", "valid_until"})
            ):
                candidate = previous
            else:
                candidate = await planning.ingest_release(
                    release, current.user.id, transaction=session
                )
            await torrents.add_resource(
                TorrentResourceCreate(
                    candidate_id=candidate.id,
                    candidate_version=candidate.version,
                    metainfo_base64=SecretStr(private["metainfo_base64"]),
                    https_seed=SecretStr(private["https_seed"])
                    if private.get("https_seed")
                    else None,
                    use_trackers=private["use_trackers"],
                    expires_at=now + timedelta(hours=1),
                ),
                current.user.id,
                transaction=session,
            )
            result = {
                "episode_id": str(episode.id),
                "candidate_id": str(candidate.id),
                "title_id": str(title.id),
            }
            row.document = {**doc, "result": result}
            return result
