"""Reviewed release/episode/file enrollment; never guess torrent filename numbering."""

import hmac
import json
import uuid
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from media_platform.aniliberty import API
from media_platform.catalogue import conflict, fingerprint, lock_key
from media_platform.catalogue_schemas import ObservationInput
from media_platform.errors import AppError
from media_platform.models import (
    CatalogueEpisode,
    CataloguePart,
    ChatMenu,
    MetadataSnapshot,
    ProviderFeed,
    SourceRecord,
    StorageRoot,
    TelegramEvent,
    User,
)
from media_platform.security import Principal
from media_platform.tracking import Tracking
from media_platform.tracking_schemas import AnimeSelection, FeedSet, FeedState

if TYPE_CHECKING:
    from media_platform.guided_chat import GuidedChat
    from media_platform.models import TelegramBinding


class GuidedProvider:
    def __init__(self, guided: GuidedChat):
        self.guided, self.planning = guided, guided.planning

    @staticmethod
    async def lock_edit(
        session: AsyncSession, event_id: uuid.UUID, binding_id: uuid.UUID
    ) -> str | None:
        event = await session.get(TelegramEvent, event_id)
        if (
            not event
            or event.binding_id != binding_id
            or event.state != "pending"
            or event.kind != "guided_callback"
        ):
            return None
        request = event.payload
        menu = await session.get(ChatMenu, uuid.UUID(request["menu_id"]))
        now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
        index = request["index"]
        if (
            not menu
            or menu.binding_id != binding_id
            or not menu.token_hash
            or not hmac.compare_digest(menu.token_hash, request["token_hash"])
            or menu.expires_at <= now
            or not 0 <= index < len(menu.options)
            or str(index) in menu.results
        ):
            return None
        action = menu.options[index]
        if action["op"] not in {"anime_feed_save", "anime_enable_save"}:
            return None
        record_id = uuid.UUID(action["record_id"])
        # Match reconciliation's feed-before-profile lock order.
        await lock_key(session, "feed-config|" + str(record_id))
        await session.scalar(
            select(ProviderFeed).where(ProviderFeed.record_id == record_id).with_for_update()
        )
        return fingerprint(action)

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
                f"Provider request stopped: {action['fetched']['error']}. Wait for the shared provider cooldown, then retry. Local controls still work.",
                [("Retry provider request", {k: v for k, v in action.items() if k != "fetched"})],
                15,
            )
        if op == "anime_search":
            return (
                "AniLiberty release matches. Metadata and metainfo only; no media is downloaded by these screens.",
                [
                    (
                        f"{e['titles'][0]} ({e['year'] or '?'})",
                        {"op": "anime_preview", "release_id": e["release_id"]},
                    )
                    for e in action["fetched"]["results"]
                ],
                15,
            )
        user = await session.get(User, current.user.id)
        if not user or user.role != "admin":
            raise AppError(
                403,
                "forbidden",
                "Provider enrollment requires an administrator. Use /browse for already mapped titles.",
            )
        if op in {"anime_enable_review", "anime_enable_save"}:
            feed = await session.scalar(
                select(ProviderFeed).where(ProviderFeed.record_id == uuid.UUID(action["record_id"]))
            )
            if not feed or feed.version != action["version"]:
                raise conflict("feed_review_stale")
            if op == "anime_enable_save":
                await Tracking(self.guided.db, self.guided.settings).feed_state(
                    feed.id,
                    FeedState(version=feed.version, enabled=True),
                    current.user.id,
                    transaction=session,
                )
                return (
                    "Provider polling enabled. Current source permissions, mappings, profile policies and automatic watch grants still apply. Use /browse for a reviewed manual batch.",
                    [],
                    15,
                )
            return (
                "Review enabling provider polling. It may publish new eligible releases to every profile monitoring this source. Existing automatic watch and policy grants may then queue downloads. Torrent tasks stop after completion under the saved cleanup policy.",
                [("Enable reviewed provider polling", {**action, "op": "anime_enable_save"})],
                2,
            )
        snapshot_id = action.get("fetched", {}).get("snapshot_id") or action["snapshot_id"]
        snapshot = await session.get(MetadataSnapshot, uuid.UUID(snapshot_id))
        now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
        if (
            not snapshot
            or snapshot.actor_id != current.user.id
            or snapshot.session_id != current.session_id
            or snapshot.expires_at <= now
            or snapshot.document.get("provider") != "aniliberty"
        ):
            raise conflict("provider_preview_expired")
        preview = snapshot.document["preview"]
        observation = ObservationInput.model_validate(preview["observation"])
        record = await session.scalar(
            select(SourceRecord).where(
                SourceRecord.provider == "aniliberty",
                SourceRecord.source_id == observation.source_id,
            )
        )
        feed = (
            await session.scalar(select(ProviderFeed).where(ProviderFeed.record_id == record.id))
            if record
            else None
        )
        base = {"snapshot_id": str(snapshot.id), "choices": action.get("choices", [])}
        if "choices" not in action and feed:
            root = await session.get(StorageRoot, feed.staging_root_id)
            assert root
            saved = json.loads(
                self.guided.batches.downloads.storage.secret_read(
                    root, feed.endpoint_name, feed.endpoint_hash, 1048576
                )
            )
            base["choices"] = saved.get("selections") or [saved["selection"]]
        if op == "anime_import":
            record = await self.planning.catalogue.ingest(
                observation, current.user.id, transaction=session
            )
            snapshot.record_id = record.id
            return (
                "Source observations imported. Review the title and episode identities, then return to /anime for file selection.",
                [("Review source identity", {"op": "source", "record_id": str(record.id)})],
                15,
            )
        if op in {"anime_preview", "anime_torrents"} and not preview.get("files"):
            options = [
                (
                    f"Torrent {t['id']} · {t['quality']} {t['codec']}",
                    {
                        **base,
                        "op": "anime_preview",
                        "release_id": preview["release_id"],
                        "torrent_id": t["id"],
                    },
                )
                for t in preview["torrents"][offset : offset + 6]
            ]
            self.guided.pages(
                options, {**base, "op": "anime_torrents"}, offset, len(preview["torrents"])
            )
            options.append(("Import source observations", {**base, "op": "anime_import"}))
            if record:
                options.append(
                    ("Review identity mappings", {"op": "source", "record_id": str(record.id)})
                )
            return (
                f"{observation.titles[0].text[:120]}: {len(observation.episodes)} observed episodes. Choose a torrent to inspect its exact files. Publisher voice credits: {'present' if preview['voice_attested'] else 'unverified'}. No filename is treated as an episode mapping.",
                options,
                15,
            )
        if not preview.get("files"):
            raise conflict("torrent_file_preview_required")
        if op == "anime_files":
            files = preview["files"]
            options = [
                (
                    f"File {f['index']}: {f['name']}",
                    {
                        **base,
                        "op": "anime_file_review",
                        "episode_id": action["episode_id"],
                        "file_index": f["index"],
                    },
                )
                for f in files[offset : offset + 6]
                if f["name"].lower().endswith(".mkv")
            ]
            self.guided.pages(
                options, {**base, "op": op, "episode_id": action["episode_id"]}, offset, len(files)
            )
            return (
                "Choose the exact MKV file for this source episode. Review names and numbering yourself; the app does not infer the match.",
                options,
                15,
            )
        if op in {"anime_file_review", "anime_add_selection"}:
            episode = next(
                (e for e in observation.episodes if e.source_episode_id == action["episode_id"]),
                None,
            )
            file = next((f for f in preview["files"] if f["index"] == action["file_index"]), None)
            if not episode or not file:
                raise conflict("provider_selection_changed")
            if not episode.number.isascii() or not episode.number.isdigit():
                raise AppError(
                    422,
                    "provider_numbering_unsupported",
                    "This source number requires a separate special/numbering review.",
                )
            selection = AnimeSelection(
                release_id=preview["release_id"],
                torrent_id=preview["torrent_id"],
                episode_id=uuid.UUID(episode.source_episode_id),
                ordinal=int(episode.number),
                info_hash=preview["info_hash"],
                file_index=file["index"],
                file_name=file["name"],
                size_bytes=file["size_bytes"],
            )
            if op == "anime_file_review":
                return (
                    f"Review source episode {episode.number} ({episode.source_episode_id}) → file {file['index']}:\n{file['name']}\n{file['size_bytes']} bytes; torrent {preview['torrent_id']}; info hash {preview['info_hash']}.\nThis adds a draft selection only. Confirm only after checking this file belongs to this episode.",
                    [("Add reviewed episode/file match", {**action, "op": "anime_add_selection"})],
                    2,
                )
            base["choices"] = [
                s for s in base["choices"] if s["episode_id"] != episode.source_episode_id
            ] + [selection.model_dump(mode="json")]
            if len(base["choices"]) > 200:
                raise conflict("provider_selection_limit")
        if op == "anime_remove":
            base["choices"] = [
                s for s in base["choices"] if s["episode_id"] != action["episode_id"]
            ]
        if op in {"anime_review", "anime_feed_save"}:
            if not record or not base["choices"]:
                raise conflict("source_observations_required")
            selections = [AnimeSelection.model_validate(s) for s in base["choices"]]
            lines, dependencies = [], []
            await lock_key(session, "dub-registry")
            for selection in sorted(selections, key=lambda s: (s.ordinal, str(s.episode_id))):
                _, link = await self.planning._binding(
                    session, record.id, str(selection.episode_id)
                )
                canonical_episode = await session.get(
                    CatalogueEpisode, uuid.UUID(link["episode_id"])
                )
                assert canonical_episode
                part = await session.get(CataloguePart, canonical_episode.part_id)
                assert part
                lines.append(
                    f"Source episode {selection.ordinal} → {part.name[:50]} / episode {canonical_episode.number}; torrent {selection.torrent_id}, file {selection.file_index}, {selection.size_bytes} bytes."
                )
                dependencies.append(link)
            review_hash = fingerprint(
                {
                    "choices": base["choices"],
                    "bindings": dependencies,
                    "feed_version": feed.version if feed else 0,
                    "record_revision": record.revision,
                }
            )
            if action.get("review_hash") and action["review_hash"] != review_hash:
                raise conflict("provider_review_stale")
            if op == "anime_feed_save":
                data = FeedSet(
                    record_id=record.id,
                    version=feed.version if feed else 0,
                    adapter="aniliberty_v1",
                    anime_selections=selections,
                    endpoint=SecretStr(f"{API}/anime/releases/{preview['release_id']}"),
                    enabled=False,
                    trust_release_metadata=True,
                    permission_basis=action["permission_basis"],
                    permission_reason="Administrator explicitly confirmed this source permission basis during guided enrollment",
                    permission_reference="https://aniliberty.top/rules",
                    reviewed_at=now,
                    permission_expires_at=now + timedelta(days=30),
                )
                saved_feed = await Tracking(self.guided.db, self.guided.settings).set_feed(
                    data, current.user.id, transaction=session
                )
                return (
                    f"Saved {len(selections)} reviewed episode/file selections. Provider polling is disabled until you explicitly enable it. Permission review expires {saved_feed.permission_expires_at.isoformat()}. Acquisition source permission remains a separate setting.",
                    [
                        (
                            "Review enabling polling",
                            {
                                "op": "anime_enable_review",
                                "record_id": str(record.id),
                                "version": saved_feed.version,
                            },
                        )
                    ],
                    15,
                )
            action_base = {
                **base,
                "op": "anime_review",
                "record_id": str(record.id),
                "review_hash": review_hash,
            }
            if offset + 6 < len(lines):
                options.append(("Continue provider review", {**action_base, "offset": offset + 6}))
            else:
                for basis, title in [
                    ("owned", "I own this media"),
                    ("licensed", "My licence permits acquisition"),
                    ("provider_permission", "The provider permits this use"),
                ]:
                    options.append(
                        (
                            title + " — save configuration",
                            {**action_base, "op": "anime_feed_save", "permission_basis": basis},
                        )
                    )
            return (
                "Review provider configuration. Saved selections are replaced by this complete list; library files are preserved. Saving disables polling until a second review. Publisher Russian voice credits are trusted evidence; import still probes audio. Permission expires in 30 days; choose the basis that applies.\n"
                + "\n".join(lines[offset : offset + 6]),
                options,
                2,
            )
        if op == "anime_selected":
            choices = base["choices"]
            options = [
                (
                    f"Remove selections for episode {s['ordinal']}",
                    {**base, "op": "anime_remove", "episode_id": s["episode_id"]},
                )
                for s in choices[offset : offset + 6]
            ]
            self.guided.pages(options, {**base, "op": op}, offset, len(choices))
            options.append(("Back to file selection", {**base, "op": "anime_selections"}))
            return (
                "Remove draft selections only. No saved provider configuration or library file changes until the complete review is saved.",
                options,
                15,
            )
        episodes = observation.episodes
        for episode in episodes[offset : offset + 6]:
            options.append(
                (
                    f"Choose file for episode {episode.number}",
                    {**base, "op": "anime_files", "episode_id": episode.source_episode_id},
                )
            )
        self.guided.pages(options, {**base, "op": "anime_selections"}, offset, len(episodes))
        if base["choices"]:
            options.append(("Review complete provider selection", {**base, "op": "anime_review"}))
            options.append(("Remove draft selections", {**base, "op": "anime_selected"}))
        options.append(("Import source observations", {**base, "op": "anime_import"}))
        return (
            f"{len(base['choices'])} draft episode/file selections. Existing configured selections are retained until you replace that episode's file. Choose an episode, then its exact file. Identity and episode mappings must be reviewed before saving the provider.",
            options,
            15,
        )
