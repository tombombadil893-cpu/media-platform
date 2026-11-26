"""Browser source enrollment with immutable, session-bound review receipts."""

import json
import uuid
from datetime import timedelta
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI
from pydantic import Field, SecretStr
from sqlalchemy import func, select

from media_platform.aniliberty import API
from media_platform.catalogue import conflict, fingerprint, lock_key
from media_platform.catalogue_schemas import ObservationInput, Reason
from media_platform.metadata_schemas import MetadataImport
from media_platform.models import (
    CatalogueEpisode,
    CataloguePart,
    MetadataSnapshot,
    ProviderFeed,
    SourceRecord,
    StorageRoot,
)
from media_platform.schemas import Input
from media_platform.security import Principal
from media_platform.tracking_schemas import AnimeSelection, FeedSet


class FileChoice(Input):
    file_index: int = Field(ge=0, le=1023)
    source_episode_id: uuid.UUID


class EnrollmentReview(Input):
    profile_id: uuid.UUID
    snapshot_id: uuid.UUID
    choices: list[FileChoice] = Field(min_length=1, max_length=200)
    permission_basis: Literal["owned", "licensed", "provider_permission"]
    permission_reason: Reason
    trust_release_metadata: Literal[True]


def add_web_provider_routes(app: FastAPI, admin: Any) -> None:
    planning, tracking = app.state.planning, app.state.tracking
    Admin = Annotated[Principal, Depends(admin)]

    async def snapshot(
        session: Any, snapshot_id: uuid.UUID, current: Principal, provider: str
    ) -> Any:
        row = await session.get(MetadataSnapshot, snapshot_id)
        now = await session.scalar(select(func.clock_timestamp()))
        if (
            not row
            or row.actor_id != current.user.id
            or row.session_id != current.session_id
            or row.expires_at <= now
            or row.document.get("provider") != provider
        ):
            raise conflict("provider_review_expired")
        return row

    @app.post("/api/v1/web/provider-observations")
    async def observations(data: MetadataImport, current: Admin) -> Any:
        async with planning.catalogue.write() as session:
            row = await snapshot(session, data.snapshot_id, current, "aniliberty")
            record = await planning.catalogue.ingest(
                ObservationInput.model_validate(row.document["preview"]["observation"]),
                current.user.id,
                transaction=session,
            )
            row.record_id = record.id
            return {"record_id": record.id, "revision": record.revision}

    async def enrollment_state(
        session: Any, record_id: uuid.UUID, choices: list[dict[str, Any]]
    ) -> Any:
        # Match provider configuration/reconciliation's feed-before-profile ordering.
        await lock_key(session, "feed-config|" + str(record_id))
        feed = await session.scalar(
            select(ProviderFeed).where(ProviderFeed.record_id == record_id).with_for_update()
        )
        record = await session.get(SourceRecord, record_id)
        if record is None:
            raise conflict("source_observations_required")
        dependencies, items = [], []
        await lock_key(session, "dub-registry")
        for value in choices:
            selection = AnimeSelection.model_validate(value)
            _, binding = await planning._binding(session, record_id, str(selection.episode_id))
            episode = await session.get(CatalogueEpisode, uuid.UUID(binding["episode_id"]))
            if episode is None:
                raise conflict("provider_identity_changed")
            part = await session.get(CataloguePart, episode.part_id)
            assert part
            dependencies.append(binding)
            items.append(
                {
                    "source_episode": selection.ordinal,
                    "part": part.name,
                    "episode": episode.number,
                    "file": selection.file_name,
                    "size_bytes": selection.size_bytes,
                    "torrent": selection.torrent_id,
                }
            )
        return (
            feed,
            fingerprint(
                {
                    "choices": choices,
                    "bindings": dependencies,
                    "feed_version": feed.version if feed else 0,
                    "record_revision": record.revision,
                }
            ),
            items,
        )

    @app.post("/api/v1/web/provider-enrollment/review")
    async def review(data: EnrollmentReview, current: Admin) -> Any:
        async with planning.catalogue.write() as session:
            source = await snapshot(session, data.snapshot_id, current, "aniliberty")
            preview = source.document["preview"]
            observation = ObservationInput.model_validate(preview["observation"])
            record = await session.scalar(
                select(SourceRecord).where(
                    SourceRecord.provider == "aniliberty",
                    SourceRecord.source_id == observation.source_id,
                )
            )
            if record is None:
                raise conflict("source_observations_required")
            # Lock feed before profile to avoid deadlocks with polling/configuration.
            await lock_key(session, "feed-config|" + str(record.id))
            feed = await session.scalar(
                select(ProviderFeed).where(ProviderFeed.record_id == record.id).with_for_update()
            )
            await planning.profile(session, data.profile_id, current, owner=True)
            choices: list[dict[str, Any]] = []
            if feed:
                root = await session.get(StorageRoot, feed.staging_root_id)
                assert root
                saved = json.loads(
                    tracking.downloads.storage.secret_read(
                        root, feed.endpoint_name, feed.endpoint_hash, 1048576
                    )
                )
                choices = saved.get("selections") or [saved["selection"]]
            seen = set()
            for choice in data.choices:
                episode = next(
                    (
                        e
                        for e in observation.episodes
                        if e.source_episode_id == str(choice.source_episode_id)
                    ),
                    None,
                )
                file = next(
                    (f for f in preview.get("files", []) if f["index"] == choice.file_index), None
                )
                if (
                    not episode
                    or not file
                    or not episode.number.isascii()
                    or not episode.number.isdigit()
                    or choice.source_episode_id in seen
                ):
                    raise conflict("provider_selection_changed")
                seen.add(choice.source_episode_id)
                selection = AnimeSelection(
                    release_id=preview["release_id"],
                    torrent_id=preview["torrent_id"],
                    episode_id=choice.source_episode_id,
                    ordinal=int(episode.number),
                    info_hash=preview["info_hash"],
                    file_index=file["index"],
                    file_name=file["name"],
                    size_bytes=file["size_bytes"],
                )
                choices = [
                    c for c in choices if c["episode_id"] != str(choice.source_episode_id)
                ] + [selection.model_dump(mode="json")]
            if len(choices) > 200:
                raise conflict("provider_selection_limit")
            feed, digest, items = await enrollment_state(session, record.id, choices)
            now = await session.scalar(select(func.clock_timestamp()))
            document = {
                "provider": "web_enrollment",
                "profile_id": str(data.profile_id),
                "record_id": str(record.id),
                "release_id": preview["release_id"],
                "choices": choices,
                "fingerprint": digest,
                "permission_basis": data.permission_basis,
                "permission_reason": data.permission_reason,
            }
            row = MetadataSnapshot(
                actor_id=current.user.id,
                session_id=current.session_id,
                record_id=record.id,
                expires_at=now + timedelta(minutes=10),
                document=document,
            )
            session.add(row)
            await session.flush()
            return {
                "review_id": row.id,
                "expires_at": row.expires_at,
                "items": items,
                "enabled": False,
            }

    @app.post("/api/v1/web/provider-enrollment/confirm")
    async def confirm(data: MetadataImport, current: Admin) -> Any:
        async with planning.catalogue.write() as session:
            row = await snapshot(session, data.snapshot_id, current, "web_enrollment")
            document = row.document
            record_id = uuid.UUID(document["record_id"])
            await lock_key(session, "feed-config|" + str(record_id))
            await session.scalar(
                select(ProviderFeed).where(ProviderFeed.record_id == record_id).with_for_update()
            )
            await planning.profile(session, uuid.UUID(document["profile_id"]), current, owner=True)
            feed, digest, _ = await enrollment_state(session, record_id, document["choices"])
            if digest != document["fingerprint"]:
                raise conflict("provider_review_stale")
            now = await session.scalar(select(func.clock_timestamp()))
            saved = await tracking.set_feed(
                FeedSet(
                    record_id=record_id,
                    version=feed.version if feed else 0,
                    adapter="aniliberty_v1",
                    anime_selections=[
                        AnimeSelection.model_validate(c) for c in document["choices"]
                    ],
                    endpoint=SecretStr(f"{API}/anime/releases/{document['release_id']}"),
                    enabled=False,
                    trust_release_metadata=True,
                    permission_basis=document["permission_basis"],
                    permission_reason=document["permission_reason"],
                    reviewed_at=now,
                    permission_expires_at=now + timedelta(days=30),
                ),
                current.user.id,
                transaction=session,
            )
            row.document = {"provider": "consumed_enrollment"}
            return {"feed_id": saved.id, "version": saved.version, "enabled": False}
