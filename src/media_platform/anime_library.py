"""Persistent, owner-authorized anime strategies using the existing verified download pipeline."""

import asyncio
import uuid
from copy import deepcopy
from datetime import timedelta
from typing import Any, Literal

from fastapi import Depends, FastAPI
from fastapi.responses import Response
from pydantic import Field
from sqlalchemy import func, or_, select

from media_platform.anime_grouping import display_name, signature
from media_platform.anime_presentation import presentation
from media_platform.anime_sites import LABELS
from media_platform.audit import audit
from media_platform.batches import Batches
from media_platform.catalogue import conflict, fingerprint, lock_key
from media_platform.catalogue_schemas import AliasInput, TitleCreate
from media_platform.download_schemas import ExecutePlan, TransferAction
from media_platform.errors import AppError
from media_platform.grouped_search import GroupedSearch
from media_platform.jobs import Claim
from media_platform.models import (
    AcquisitionSource,
    AnimeReleaseReview,
    AnimeStrategy,
    CatalogueEpisode,
    CataloguePart,
    CatalogueTitle,
    DownloadPlan,
    Job,
    MetadataSnapshot,
    Profile,
    ProfilePolicy,
    ReleaseCandidate,
    SourceRecord,
    Transfer,
    User,
)
from media_platform.planning_schemas import PlanCreate, PolicyRules
from media_platform.provider_http import image_media_type
from media_platform.schemas import Input
from media_platform.site_acquisition import (
    SiteReview,
    apply_selection,
    episode_index,
    store_resource,
    validate_selection,
)
from media_platform.storage import DownloadError
from media_platform.tracking import Tracking


class StrategyReview(Input):
    snapshot: uuid.UUID | None = None
    group: int = Field(default=0, ge=0, le=1000)
    strategy_id: uuid.UUID | None = None
    version: int = Field(default=0, ge=0)
    provider: Literal["animevost", "anistar", "anidub", "aniliberty"]
    mode: Literal["full", "from", "watch", "single"]
    start_season: int = Field(default=1, ge=1, le=1000)
    start_cour: int = Field(default=1, ge=1, le=1000)
    start_episode: int = Field(default=1, ge=1, le=100000)


class StrategyConfirm(Input):
    review_id: uuid.UUID


class StrategyChange(Input):
    version: int = Field(ge=1)
    enabled: bool


class EpisodeStop(Input):
    version: int = Field(ge=1)
    transfer_id: uuid.UUID
    transfer_version: int = Field(ge=1)


def episode_key(source: dict[str, Any], number: int) -> str:
    return f"{source['season']}:{source.get('cour') or 1}:{number}"


def included(row: Any, key: str) -> bool:
    season, cour, number = map(int, key.split(":"))
    if key in row.skipped:
        return False
    if key in row.requested:
        return True
    if not row.enabled:
        return False
    if row.mode == "watch":
        part = ":".join(key.split(":")[:2])
        return number > row.baseline.get(part, 100000)
    if row.mode == "from":
        return (season, cour, number) >= (row.start_season, row.start_cour, row.start_episode)
    if row.mode == "single":
        return (season, cour, number) == (row.start_season, row.start_cour, row.start_episode)
    return True


class AnimeLibrary:
    def __init__(self, db: Any, settings: Any, search: Any = None):
        self.db, self.settings = db, settings
        self.batches = Batches(db, settings)
        self.downloads = self.batches.downloads
        self.planning = self.batches.planning
        self.catalogue = self.planning.catalogue
        self.search = search or GroupedSearch(self.planning, None, settings)

    async def owned(self, session: Any, strategy_id: uuid.UUID, current: Any) -> Any:
        row = await session.get(AnimeStrategy, strategy_id)
        if row is None:
            raise AppError(404, "not_found", "Anime strategy not found.")
        await self.planning.profile(session, row.profile_id, current, owner=True)
        return await session.get(
            AnimeStrategy, strategy_id, with_for_update=True, populate_existing=True
        )

    async def scan(self, sources: list[dict[str, Any]]) -> dict[str, Any]:
        episodes: dict[str, Any] = {}
        for index, source in enumerate(sources):
            if index:
                await asyncio.sleep(3)
            preview = await self.search.preview(source)
            source["metadata"] = preview.get("metadata", {})
            if preview.get("truncated") or len(preview.get("episodes", [])) > 200:
                raise AppError(
                    409,
                    "episode_listing_incomplete",
                    "The provider returned a partial episode list. Choose a more specific release.",
                )
            for episode in preview.get("episodes", []):
                number = episode.get("number")
                if type(number) is not int or not 1 <= number <= 100000:
                    continue
                key = episode_key(source, number)
                item = episodes.setdefault(
                    key,
                    {
                        "number": number,
                        "season": source["season"],
                        "cour": source.get("cour"),
                        "source": index,
                        "choices": [],
                        "name": episode.get("name"),
                        "air_at": episode.get("air_at"),
                    },
                )
                if item["source"] != index:
                    raise conflict("overlapping_provider_releases")
                item["choices"].append(
                    {
                        k: episode[k]
                        for k in ("source_episode_id", "torrent_id", "file_index")
                        if k in episode
                    }
                )
            if len(episodes) > 1000:
                raise conflict("episode_listing_limit")
        return episodes

    async def review(
        self, profile_id: uuid.UUID, data: StrategyReview, current: Any
    ) -> dict[str, Any]:
        async with self.catalogue.write() as session:
            await self.planning.profile(session, profile_id, current, owner=True)
            if current.user.role != "admin":
                raise AppError(
                    403, "admin_required", "An administrator must set up a new download strategy."
                )
            old = await self.owned(session, data.strategy_id, current) if data.strategy_id else None
            if old and (old.profile_id != profile_id or old.version != data.version):
                raise conflict()
            old_sources = deepcopy(old.sources) if old else None
        entries = (
            old_sources
            if old_sources is not None and data.snapshot is None
            else await self.search.load(profile_id, current, str(data.snapshot), data.group)
        )
        sources = []
        for entry in entries:
            if entry["provider"] != data.provider:
                continue
            sig = signature(entry)
            sources.append(
                {
                    **{
                        k: entry[k]
                        for k in (
                            "provider",
                            "source_id",
                            "path",
                            "titles",
                            "year",
                            "format",
                            "poster",
                        )
                        if k in entry
                    },
                    "season": entry.get("season") or sig["season"] or 1,
                    "cour": entry.get("cour") or sig["cour"],
                }
            )
        if not sources or len(sources) > 8:
            raise AppError(
                409,
                "provider_selection_required",
                "Choose a provider with up to eight listed seasons.",
            )
        episodes = await self.scan(sources)
        if data.mode in {"from", "single"} and not any(
            (e["season"], e.get("cour") or 1, e["number"])
            == (data.start_season, data.start_cour, data.start_episode)
            for e in episodes.values()
        ):
            raise AppError(
                409, "episode_not_available", "Choose an episode listed by this provider."
            )
        if not episodes and data.mode != "watch":
            raise AppError(
                409,
                "episodes_unavailable",
                "This provider has no available episodes yet. Watch can monitor future releases.",
            )
        async with self.catalogue.write() as session:
            await self.planning.profile(session, profile_id, current, owner=True)
            if data.strategy_id:
                old = await self.owned(session, data.strategy_id, current)
                if old.version != data.version:
                    raise conflict()
            title_ids = set()
            revisions = []
            for source in sources:
                record = await session.scalar(
                    select(SourceRecord).where(
                        SourceRecord.provider == source["provider"],
                        SourceRecord.source_id == source["source_id"],
                    )
                )
                if record:
                    mapping = await self.catalogue._resolve(session, record.id)
                    if mapping.status == "confirmed":
                        title_ids.add(str(mapping.title_id))
                    elif mapping.status not in {"unmatched", "suggested", "external_id"}:
                        raise conflict("manual_identity_review_required")
                revisions.append(
                    [record.revision if record else 0, mapping.mapping_version if record else 0]
                )
            if old:
                title_ids.add(str(old.title_id))
            if len(title_ids) > 1:
                raise conflict("existing_mapping_must_be_preserved")
            title_id = next(iter(title_ids), None)
            existing = (
                await session.scalar(
                    select(AnimeStrategy).where(
                        AnimeStrategy.profile_id == profile_id,
                        AnimeStrategy.title_id == uuid.UUID(title_id),
                    )
                )
                if title_id
                else None
            )
            if existing and not old:
                raise AppError(
                    409,
                    "strategy_exists",
                    "This anime already has a strategy. Open it from your Watchlist to change it.",
                )
            baseline = {
                f"{s['season']}:{s.get('cour') or 1}": max(
                    (
                        e["number"]
                        for e in episodes.values()
                        if e["season"] == s["season"] and e.get("cour") == s.get("cour")
                    ),
                    default=0,
                )
                for s in sources
            }
            document = {
                "provider": "anime_strategy",
                "profile_id": str(profile_id),
                "request": data.model_dump(mode="json"),
                "sources": sources,
                "episodes": episodes,
                "baseline": baseline,
                "title_id": title_id,
                "name": display_name(sources),
                "source_revisions": revisions,
            }
            now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
            row = MetadataSnapshot(
                actor_id=current.user.id,
                session_id=current.session_id,
                expires_at=now + timedelta(minutes=10),
                document=document,
            )
            session.add(row)
            await session.flush()
            return {
                "review_id": row.id,
                "name": document["name"],
                "provider": LABELS[data.provider],
                "mode": data.mode,
                "seasons": len(sources),
                "available": len(episodes),
                "start_episode": data.start_episode,
                "start_season": data.start_season,
                "message": "Downloads follow your saved audio and quality preferences. Future episodes use this provider. Existing downloads are preserved.",
            }

    async def confirm(
        self, profile_id: uuid.UUID, review_id: uuid.UUID, current: Any
    ) -> dict[str, Any]:
        async with self.catalogue.write() as session:
            profile = await self.planning.profile(session, profile_id, current, owner=True)
            if current.user.role != "admin":
                raise AppError(
                    403, "admin_required", "An administrator must configure this strategy."
                )
            receipt = await session.get(MetadataSnapshot, review_id, with_for_update=True)
            now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
            if (
                not receipt
                or receipt.actor_id != current.user.id
                or receipt.session_id != current.session_id
                or receipt.expires_at <= now
                or receipt.document.get("provider") != "anime_strategy"
                or receipt.document.get("profile_id") != str(profile_id)
            ):
                raise conflict("strategy_review_expired")
            doc = receipt.document
            if doc.get("result"):
                return doc["result"]
            data = StrategyReview.model_validate(doc["request"])
            old = await self.owned(session, data.strategy_id, current) if data.strategy_id else None
            if old and old.version != data.version:
                raise conflict()
            await lock_key(session, "dub-registry")
            selected_sources = {(s["provider"], s["source_id"]) for s in doc["sources"]}
            for other in (
                await session.scalars(
                    select(AnimeStrategy).where(AnimeStrategy.profile_id == profile_id)
                )
            ).all():
                if (not old or other.id != old.id) and selected_sources.intersection(
                    (s["provider"], s["source_id"]) for s in other.sources
                ):
                    raise conflict("strategy_exists")
            for source, revision in zip(doc["sources"], doc["source_revisions"], strict=True):
                await lock_key(session, f"source|{source['provider']}|{source['source_id']}")
                record = await session.scalar(
                    select(SourceRecord)
                    .where(
                        SourceRecord.provider == source["provider"],
                        SourceRecord.source_id == source["source_id"],
                    )
                    .with_for_update()
                )
                mapping = await self.catalogue._resolve(session, record.id) if record else None
                if [
                    record.revision if record else 0,
                    mapping.mapping_version if mapping else 0,
                ] != revision:
                    raise conflict("source_changed")
            title = (
                await self.catalogue.title(session, uuid.UUID(doc["title_id"]))
                if doc["title_id"]
                else await self.catalogue.create_title(
                    TitleCreate(
                        name=doc["name"],
                        kind="anime",
                        format=doc["sources"][0].get("format") or "series",
                        year=doc["sources"][0].get("year"),
                        aliases=[AliasInput(text=t) for t in doc["sources"][0]["titles"]],
                    ),
                    current.user.id,
                    transaction=session,
                )
            )
            if not old and await session.scalar(
                select(AnimeStrategy.id).where(
                    AnimeStrategy.profile_id == profile_id, AnimeStrategy.title_id == title.id
                )
            ):
                raise conflict("strategy_exists")
            await lock_key(session, "dub-registry")
            effective = await self.planning.effective_policy(session, profile, title)
            # The chosen strategy is an explicit title-scoped automatic grant. Audio,
            # resolution, protocol and deferred-verification choices are not relaxed.
            if data.mode != "single":
                rules = PolicyRules.model_validate(
                    {**effective["rules"], "automatic_enabled": True}
                )
                policy = await session.get(ProfilePolicy, (profile_id, "title:" + str(title.id)))
                if not policy:
                    policy = ProfilePolicy(
                        profile_id=profile_id,
                        scope="title:" + str(title.id),
                        title_id=title.id,
                        version=0,
                    )
                    session.add(policy)
                policy.rules = rules.model_dump(mode="json")
                policy.version += 1
            row = old or AnimeStrategy(
                profile_id=profile_id, owner_id=current.user.id, title_id=title.id, version=0
            )
            if not old:
                session.add(row)
            row.mode = data.mode
            row.start_season = data.start_season
            row.start_cour = data.start_cour
            row.start_episode = data.start_episode
            row.sources = doc["sources"]
            row.baseline = doc["baseline"]
            row.episodes = doc["episodes"]
            row.skipped = old.skipped if old else []
            row.requested = old.requested if old else []
            row.version += 1
            row.enabled = True
            row.next_check_at = now
            row.last_checked_at = now
            row.error_code = None
            await session.flush()
            audit(
                session,
                "anime.strategy_saved",
                current.user.id,
                row.id,
                mode=row.mode,
                version=row.version,
            )
            result = {"id": str(row.id), "title_id": str(title.id)}
            receipt.document = {**doc, "result": result}
            return result

    async def status(self, session: Any, row: Any) -> dict[str, Any]:
        history = (
            await session.execute(
                select(Transfer, DownloadPlan, CatalogueEpisode, CataloguePart)
                .join(DownloadPlan, DownloadPlan.id == Transfer.plan_id)
                .join(CatalogueEpisode, CatalogueEpisode.id == DownloadPlan.episode_id)
                .join(CataloguePart, CataloguePart.id == CatalogueEpisode.part_id)
                .where(
                    Transfer.profile_id == row.profile_id, CatalogueEpisode.title_id == row.title_id
                )
                .order_by(Transfer.created_at.desc())
            )
        ).all()
        by_key = {}
        for transfer, plan, episode, part in history:
            key = f"{part.season or 1}:{part.number}:{episode.number}"
            if key not in by_key or transfer.state == "completed":
                job = await session.get(Job, transfer.job_id) if transfer.job_id else None
                state = (
                    "failed"
                    if job
                    and job.state == "failed"
                    and transfer.state not in {"completed", "cancelled", "paused"}
                    else transfer.state
                )
                by_key[key] = {
                    "id": str(transfer.id),
                    "version": transfer.version,
                    "state": state,
                    "bytes_done": transfer.bytes_downloaded,
                    "size_bytes": transfer.size_bytes,
                    "error_code": transfer.error_code,
                    "episode_id": str(episode.id),
                }
        items = []
        for key, episode in sorted(
            row.episodes.items(), key=lambda item: tuple(map(int, item[0].split(":")))
        ):
            transfer = by_key.get(key)
            items.append(
                {
                    **{k: v for k, v in episode.items() if k != "choices"},
                    "key": key,
                    "included": included(row, key),
                    "skipped": key in row.skipped,
                    "transfer": transfer,
                }
            )
        title = await session.get(CatalogueTitle, row.title_id)
        return {
            "id": str(row.id),
            "title_id": str(row.title_id),
            "name": title.name,
            "version": row.version,
            "enabled": row.enabled,
            "mode": row.mode,
            "start_season": row.start_season,
            "start_cour": row.start_cour,
            "start_episode": row.start_episode,
            "provider": row.sources[0]["provider"],
            "provider_label": LABELS[row.sources[0]["provider"]],
            "last_checked_at": row.last_checked_at,
            "next_check_at": row.next_check_at,
            "error_code": row.error_code,
            "episodes": items,
            "sources": row.sources,
            "completed": sum(
                e["transfer"] is not None and e["transfer"]["state"] == "completed" for e in items
            ),
        }

    async def schedule(self) -> None:
        async with self.db.sessions.begin() as session:
            await lock_key(session, "anime-strategy-scheduler")
            now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
            rows = (
                await session.scalars(
                    select(AnimeStrategy)
                    .where(
                        or_(
                            AnimeStrategy.enabled,
                            func.jsonb_array_length(AnimeStrategy.requested) > 0,
                        ),
                        AnimeStrategy.next_check_at <= now,
                    )
                    .order_by(AnimeStrategy.next_check_at)
                    .limit(50)
                    .with_for_update()
                )
            ).all()
            for row in rows:
                job = await session.get(Job, row.job_id) if row.job_id else None
                if job and job.state in {"queued", "running"}:
                    continue
                payload = {"strategy_id": str(row.id), "version": row.version}
                job = Job(
                    kind="anime.reconcile",
                    payload=payload,
                    scope="anime:" + str(row.id),
                    idempotency_key=str(uuid.uuid4()),
                    fingerprint=fingerprint(payload),
                    priority=-5,
                    max_attempts=3,
                )
                session.add(job)
                await session.flush()
                row.job_id = job.id
                row.next_check_at = now + timedelta(seconds=30)

    async def authority(
        self, session: Any, strategy_id: uuid.UUID, claim: Claim
    ) -> tuple[Any, Any]:
        initial = await session.get(AnimeStrategy, strategy_id)
        if not initial:
            raise DownloadError("strategy_missing")
        user = await session.get(User, initial.owner_id, with_for_update={"read": True})
        profile = await session.get(Profile, initial.profile_id, with_for_update=True)
        row = await session.get(
            AnimeStrategy, strategy_id, with_for_update=True, populate_existing=True
        )
        if (
            (not row.enabled and not row.requested)
            or row.error_code == "restore_review_required"
            or row.version != claim.payload["version"]
            or row.job_id != claim.id
            or not user
            or not user.active
            or user.role != "admin"
            or not profile
            or profile.owner_id != row.owner_id
        ):
            raise DownloadError("strategy_inactive")
        return row, profile

    async def reconcile(self, strategy_id: uuid.UUID, claim: Claim) -> dict[str, Any]:
        try:
            return await self._reconcile(strategy_id, claim)
        except (AppError, DownloadError) as error:
            async with self.catalogue.write() as session:
                try:
                    row, _ = await self.authority(session, strategy_id, claim)
                    await Tracking(self.db, self.settings).fence(session, claim)
                except DownloadError:
                    return {"status": "inactive"}
                row.error_code = error.code
                row.next_check_at = (
                    await session.execute(select(func.clock_timestamp()))
                ).scalar_one() + timedelta(seconds=300)
            return {"status": "waiting", "code": error.code}

    async def _reconcile(self, strategy_id: uuid.UUID, claim: Claim) -> dict[str, Any]:
        async with self.catalogue.write() as session:
            row, _ = await self.authority(session, strategy_id, claim)
            await Tracking(self.db, self.settings).fence(session, claim)
            sources = deepcopy(row.sources)
            episodes = deepcopy(row.episodes)
            now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
            scan_needed = not row.last_checked_at or now - row.last_checked_at >= timedelta(
                minutes=5
            )
        if scan_needed:
            episodes = await self.scan(sources)
        async with self.catalogue.write() as session:
            row, profile = await self.authority(session, strategy_id, claim)
            if scan_needed:
                row.episodes = {
                    **{key: {**value, "available": False} for key, value in row.episodes.items()},
                    **{key: {**value, "available": True} for key, value in episodes.items()},
                }
                row.sources = sources
                row.last_checked_at = (
                    await session.execute(select(func.clock_timestamp()))
                ).scalar_one()
            status = await self.status(session, row)
            row.requested = [
                key
                for key in row.requested
                if not any(
                    e["key"] == key and e["transfer"] and e["transfer"]["state"] == "completed"
                    for e in status["episodes"]
                )
            ]
            pending = next(
                (
                    e
                    for e in status["episodes"]
                    if e["included"]
                    and (not e["transfer"] or e["transfer"]["state"] != "completed")
                ),
                None,
            )
            await Tracking(self.db, self.settings).fence(session, claim)
            row.error_code = None
            if not pending:
                row.next_check_at = (
                    await session.execute(select(func.clock_timestamp()))
                ).scalar_one() + timedelta(minutes=5)
                if row.mode == "single":
                    row.enabled = False
                elif (
                    row.mode == "full"
                    and row.sources
                    and all(
                        source.get("metadata", {}).get("airing_status") == "completed"
                        for source in row.sources
                    )
                    and all(
                        e["transfer"] and e["transfer"]["state"] == "completed" or e["skipped"]
                        for e in status["episodes"]
                    )
                ):
                    row.enabled = False
                    row.error_code = "series_complete"
                return {"status": "monitoring"}
            if pending["transfer"]:
                row.error_code = (
                    "episode_" + pending["transfer"]["state"]
                    if pending["transfer"]["state"] in {"paused", "cancelled", "failed"}
                    else None
                )
                return {"status": "downloading"}
            selected = deepcopy(row.episodes[pending["key"]])
            source = sources[selected["source"]]
        # All network calls are outside DB transactions and run in the bounded
        # existing discovery child. Authority and the queue lease are rechecked below.
        overview = await self.search.preview(source)
        choices = selected["choices"]
        choice = choices[0]
        torrent_id = str(
            choice.get("torrent_id")
            or (
                choice["source_episode_id"]
                if source["provider"] == "animevost"
                else (overview.get("torrents") or [{}])[0].get("id", "")
            )
        )
        if not torrent_id:
            raise DownloadError("episode_file_unavailable")
        await asyncio.sleep(3)
        if source["provider"] == "aniliberty":
            from media_platform.discovery import discover

            preview = await discover(
                self.settings,
                "",
                browse={
                    "operation": "strategy",
                    "release_id": int(source["source_id"]),
                    "torrent_id": int(torrent_id),
                },
            )
            preview["episodes"] = [
                {"source_episode_id": e["source_episode_id"], "number": int(e["number"])}
                for e in preview["observation"]["episodes"]
                if str(e["number"]).isdigit()
            ]
        else:
            preview = await self.search.preview(source, torrent_id)
        matching = [
            f
            for f in preview.get("files", [])
            if f.get("episode_hint") == selected["number"]
            and f.get("season_hint") in {None, source["season"]}
        ]
        if (
            not matching
            and source["provider"] in {"animevost", "anistar"}
            and len(preview.get("files", [])) == 1
        ):
            matching = preview["files"]
        if len(matching) != 1:
            raise DownloadError("episode_file_ambiguous")
        file = matching[0]
        source_episode_id = choice["source_episode_id"]
        selection = SiteReview(
            snapshot=uuid.UUID(int=0),
            group=0,
            entry=0,
            torrent_id=torrent_id,
            file_index=file["index"],
            episode=selected["number"],
            source_episode_id=source_episode_id,
            format=source.get("format") or "series",
            season=source["season"],
            cour=source.get("cour"),
            trust_publisher_voice=True,
        )
        from media_platform.torrents import Torrents

        file, private = validate_selection(
            Torrents(self.db, self.settings), source, preview, selection
        )
        async with self.catalogue.write() as session:
            row, profile = await self.authority(session, strategy_id, claim)
            if not included(row, pending["key"]):
                return {"status": "selection_changed"}
            await lock_key(session, "dub-registry")
            title = await self.catalogue.title(session, row.title_id)
            record = await session.scalar(
                select(SourceRecord)
                .where(
                    SourceRecord.provider == source["provider"],
                    SourceRecord.source_id == source["source_id"],
                )
                .with_for_update()
            )
            mapping = await self.catalogue._resolve(session, record.id) if record else None
            if mapping and (
                mapping.status not in {"confirmed", "unmatched", "suggested", "external_id"}
                or mapping.status == "confirmed"
                and mapping.title_id != title.id
            ):
                raise DownloadError("manual_identity_review_required")
            permission = await session.get(AcquisitionSource, source["provider"])
            # Revoking an established source grant must stop future work; a saved
            # strategy may establish first-use permission but never revive revocation.
            if permission and (not permission.allow_torrent or permission.requires_seeding):
                raise DownloadError("source_permission_revoked")
            selection.title_id = title.id
            doc = {
                "selection": selection.model_dump(mode="json"),
                "entry": source,
                "file": file,
                "episode_index": episode_index(preview, selection, source["provider"]),
                "info_hash": preview["info_hash"],
                "record_revision": record.revision if record else 0,
                "mapping_version": mapping.mapping_version if mapping else 0,
                "permission_version": permission.version if permission else 0,
                "name": title.name,
                "title_version": title.version,
            }
            result = await apply_selection(
                self.planning,
                self.settings,
                session,
                doc,
                private,
                row.owner_id,
                create_resource=False,
            )
            episode_id = uuid.UUID(result["episode_id"])
            if source["provider"] == "aniliberty":
                # Direct inspection passed the same publisher, block, metainfo,
                # voice and exact-file checks. This immutable fingerprint receipt
                # never substitutes for a disabled/unhealthy existing native feed.
                candidate = await session.get(ReleaseCandidate, uuid.UUID(result["candidate_id"]))
                assert candidate is not None
                direct_review = await session.get(AnimeReleaseReview, candidate.id)
                if direct_review is None:
                    direct_review = AnimeReleaseReview(
                        candidate_id=candidate.id, strategy_id=row.id
                    )
                    session.add(direct_review)
                direct_review.candidate_fingerprint = candidate.fingerprint
                await session.flush()
            existing = await self.batches.existing(session, profile.id, episode_id)
            if not existing:
                manual = row.mode == "single" or pending["key"] in row.requested
                plan = await self.planning.build_plan(
                    session,
                    profile,
                    PlanCreate(
                        profile_id=profile.id,
                        episode_id=episode_id,
                        mode="manual" if manual else "automatic",
                        candidate_id=uuid.UUID(result["candidate_id"]) if manual else None,
                    ),
                    "anime:"
                    + fingerprint(
                        {
                            "id": str(row.id),
                            "version": row.version,
                            "key": pending["key"],
                            "candidate": result["candidate_id"],
                            "time": str(row.next_check_at),
                        }
                    ),
                    row.owner_id,
                    selected_candidate=uuid.UUID(result["candidate_id"]),
                )
                if manual and plan.state == "proposed":
                    # An explicit durable per-episode request authorizes this exact
                    # eligible candidate, without enabling unrelated automatic watches.
                    plan.state = "authorized"
                    plan.authorized_at = (
                        await session.execute(select(func.clock_timestamp()))
                    ).scalar_one()
                if plan.state != "authorized":
                    raise DownloadError("saved_policy_blocks_download")
                if str(plan.candidate_id) != result["candidate_id"]:
                    raise DownloadError("preferred_provider_differs")
                candidate = await session.get(ReleaseCandidate, plan.candidate_id)
                resource_row = await store_resource(
                    Torrents(self.db, self.settings),
                    session,
                    candidate,
                    private,
                    row.owner_id,
                    (await session.execute(select(func.clock_timestamp()))).scalar_one(),
                )
                resource = resource_row.id
                existing = await self.downloads.enqueue(
                    session,
                    plan,
                    profile,
                    ExecutePlan(plan_id=plan.id, version=plan.version, resource_id=resource),
                )
            row.error_code = None
            await Tracking(self.db, self.settings).fence(session, claim)
            return {"status": "queued", "transfer_id": str(existing.id)}


def add_anime_library(app: FastAPI, principal: Any, admin: Any, search: Any) -> None:
    service = AnimeLibrary(search.planning.db, search.settings, search)
    app.state.anime_library = service

    @app.post("/api/v1/web/anime-strategies/{strategy_id}/cancel/{episode_key}")
    async def cancel_episode(
        strategy_id: uuid.UUID,
        episode_key: str,
        data: EpisodeStop,
        current: Any = Depends(principal),
    ) -> Any:
        async with service.catalogue.write() as session:
            row = await service.owned(session, strategy_id, current)
            if row.version != data.version or episode_key not in row.episodes:
                raise conflict()
            view = await service.status(session, row)
            episode = next(e for e in view["episodes"] if e["key"] == episode_key)
            if not episode["transfer"] or episode["transfer"]["id"] != str(data.transfer_id):
                raise conflict("episode_transfer_changed")
            await service.downloads.action(
                data.transfer_id,
                TransferAction(version=data.transfer_version, action="cancel"),
                current,
                existing=session,
            )
            row.skipped = list(set(row.skipped) | {episode_key})
            row.version += 1
            row.next_check_at = (await session.execute(select(func.clock_timestamp()))).scalar_one()
            audit(session, "anime.episode_cancelled", current.user.id, row.id, episode=episode_key)
            return await service.status(session, row)

    @app.post("/api/v1/web/profiles/{profile_id}/anime-strategies/review")
    async def review(
        profile_id: uuid.UUID, data: StrategyReview, current: Any = Depends(admin)
    ) -> Any:
        return await service.review(profile_id, data, current)

    @app.post("/api/v1/web/profiles/{profile_id}/anime-strategies/confirm")
    async def confirm(
        profile_id: uuid.UUID, data: StrategyConfirm, current: Any = Depends(admin)
    ) -> Any:
        return await service.confirm(profile_id, data.review_id, current)

    @app.get("/api/v1/web/profiles/{profile_id}/anime-strategies")
    async def listing(profile_id: uuid.UUID, current: Any = Depends(principal)) -> Any:
        async with service.catalogue.write() as session:
            await service.planning.profile(session, profile_id, current, owner=True)
            rows = (
                await session.scalars(
                    select(AnimeStrategy)
                    .where(AnimeStrategy.profile_id == profile_id)
                    .order_by(AnimeStrategy.created_at.desc())
                    .limit(100)
                )
            ).all()
            return {"items": [await service.status(session, row) for row in rows]}

    @app.get("/api/v1/web/anime-strategies/{strategy_id}")
    async def get(strategy_id: uuid.UUID, current: Any = Depends(principal)) -> Any:
        async with service.catalogue.write() as session:
            row = await service.owned(session, strategy_id, current)
            result = await service.status(session, row)
        result["metadata"] = await presentation(
            service.planning, result["sources"], uuid.UUID(result["title_id"])
        )
        result["poster_url"] = (
            f"/api/v1/web/anime-strategies/{strategy_id}/poster"
            if search.artwork.sources(result["sources"])
            else None
        )
        return result

    @app.get("/api/v1/web/anime-strategies/{strategy_id}/poster")
    async def poster(strategy_id: uuid.UUID, current: Any = Depends(principal)) -> Response:
        async with service.catalogue.write() as session:
            row = await service.owned(session, strategy_id, current)
            sources = deepcopy(row.sources)
        body = await search.artwork.get(sources)
        async with service.catalogue.write() as session:
            await service.owned(session, strategy_id, current)
        return Response(
            body,
            media_type=image_media_type(body),
            headers={
                "Cache-Control": "private, no-store",
                "Cross-Origin-Resource-Policy": "same-origin",
            },
        )

    @app.patch("/api/v1/web/anime-strategies/{strategy_id}")
    async def change(
        strategy_id: uuid.UUID, data: StrategyChange, current: Any = Depends(principal)
    ) -> Any:
        async with service.catalogue.write() as session:
            row = await service.owned(session, strategy_id, current)
            if row.version != data.version:
                raise conflict()
            if data.enabled:
                raise AppError(
                    409,
                    "strategy_review_required",
                    "Choose a download strategy to review and restart monitoring.",
                )
            row.enabled = False
            row.requested = []
            row.version += 1
            audit(session, "anime.strategy_stopped", current.user.id, row.id)
            return await service.status(session, row)

    @app.post("/api/v1/web/anime-strategies/{strategy_id}/skip/{episode_key}")
    async def skip(
        strategy_id: uuid.UUID,
        episode_key: str,
        data: StrategyChange,
        current: Any = Depends(principal),
    ) -> Any:
        async with service.catalogue.write() as session:
            row = await service.owned(session, strategy_id, current)
            if row.version != data.version or episode_key not in row.episodes:
                raise conflict()
            row.skipped = list(set(row.skipped) | {episode_key})
            row.version += 1
            row.next_check_at = (await session.execute(select(func.clock_timestamp()))).scalar_one()
            return await service.status(session, row)

    @app.post("/api/v1/web/anime-strategies/{strategy_id}/request/{episode_key}")
    async def request_episode(
        strategy_id: uuid.UUID,
        episode_key: str,
        data: StrategyChange,
        current: Any = Depends(principal),
    ) -> Any:
        async with service.catalogue.write() as session:
            row = await service.owned(session, strategy_id, current)
            if row.error_code == "restore_review_required":
                raise conflict("strategy_review_required")
            if row.version != data.version or episode_key not in row.episodes:
                raise conflict()
            row.requested = list(set(row.requested) | {episode_key})
            row.skipped = [k for k in row.skipped if k != episode_key]
            row.version += 1
            row.next_check_at = (await session.execute(select(func.clock_timestamp()))).scalar_one()
            audit(session, "anime.episode_requested", current.user.id, row.id, episode=episode_key)
            return await service.status(session, row)
