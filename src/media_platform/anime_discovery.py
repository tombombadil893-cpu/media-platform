"""Catalogue-first discovery. Cached public metadata never grants canonical identity."""

import asyncio
import hashlib
import json
import uuid
from collections import OrderedDict
from datetime import UTC, datetime, timedelta
from difflib import SequenceMatcher
from time import monotonic
from typing import Any, Literal

from fastapi import Depends, FastAPI, Query
from fastapi.responses import Response
from sqlalchemy import String, cast, delete, func, select, tuple_
from sqlalchemy.dialects.postgresql import insert

from media_platform import anime_metadata
from media_platform.anime_grouping import signature
from media_platform.anime_sites import LABELS
from media_platform.catalogue import normalize_title
from media_platform.errors import AppError
from media_platform.models import (
    AnimeDiscovery,
    AnimeSearchPreference,
    CatalogueTitle,
    DiscoveryCache,
    SourceRecord,
)
from media_platform.provider_http import image_media_type
from media_platform.schemas import Input


def key(*parts: Any) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, ensure_ascii=True).encode()).hexdigest()


def normalized(value: str) -> str:
    return normalize_title(value).replace("ё", "е")


def matches(document: dict[str, Any], entry: dict[str, Any]) -> bool:
    # Display only: require full aliases and the same edition, never fuzzy identity.
    if not document.get("format") or document["format"] != entry.get("format"):
        return False
    if document.get("year") and entry.get("year") and document["year"] != entry["year"]:
        return False
    a, b = signature({"titles": document["aliases"]}), signature(entry)
    if not {normalized(t) for t in a["aliases"]}.intersection(normalized(t) for t in b["aliases"]):
        return False
    return not b["conflict"] and (a["season"] or 1, a["cour"] or 1) == (
        b["season"] or 1,
        b["cour"] or 1,
    )


class PreferredProvider(Input):
    provider: Literal["aniliberty", "anidub", "anistar", "animevost"]


class Discovery:
    def __init__(self, grouped: Any):
        self.grouped = grouped
        self.planning = grouped.planning
        self.db = self.planning.db
        self.settings = grouped.settings
        self.pending: dict[str, asyncio.Task[None]] = {}
        self.snapshots: OrderedDict[str, str] = OrderedDict()
        self.slots = asyncio.Semaphore(4)
        self.metadata_slots = asyncio.Semaphore(2)
        self.closing = False

    def providers(self) -> list[str]:
        return (
            ["aniliberty"] if "https://api.anilibria.app" in self.settings.provider_origins else []
        ) + self.settings.anime_sites

    def start(self, task_key: str, operation: Any, *, provider: bool = False) -> bool:
        if task_key in self.pending:
            return True
        if self.closing or len(self.pending) >= 32:
            return False

        async def run() -> None:
            try:
                async with self.slots if provider else self.metadata_slots:
                    await operation()
            except asyncio.CancelledError:
                raise
            except Exception:
                previous, _ = await self.cached(task_key)
                await self.put(task_key, {**previous, "state": "unavailable"}, 60)
            finally:
                self.pending.pop(task_key, None)

        self.pending[task_key] = asyncio.create_task(run())
        return True

    async def close(self) -> None:
        self.closing = True
        tasks = list(self.pending.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def cached(self, cache_key: str) -> tuple[dict[str, Any], bool]:
        async with self.db.sessions() as session:
            row = await session.get(DiscoveryCache, cache_key)
            return (row.document, row.expires_at > datetime.now(UTC)) if row else ({}, False)

    async def put(self, cache_key: str, document: dict[str, Any], seconds: int) -> None:
        async with self.db.sessions.begin() as session:
            await session.execute(
                insert(DiscoveryCache)
                .values(
                    key=cache_key,
                    document=document,
                    expires_at=datetime.now(UTC) + timedelta(seconds=seconds),
                )
                .on_conflict_do_update(
                    index_elements=[DiscoveryCache.key],
                    set_={
                        "document": document,
                        "expires_at": datetime.now(UTC) + timedelta(seconds=seconds),
                    },
                )
            )
            await session.execute(
                delete(DiscoveryCache).where(
                    DiscoveryCache.expires_at < datetime.now(UTC) - timedelta(days=7),
                    DiscoveryCache.document["entries"].is_(None),
                )
            )

    async def store(self, documents: list[dict[str, Any]]) -> None:
        async with self.db.sessions.begin() as session:
            for document in documents:
                await session.execute(
                    insert(AnimeDiscovery)
                    .values(
                        id=document["id"],
                        document=document,
                        search_text="\n".join(normalized(a) for a in document["aliases"]),
                        updated_at=datetime.now(UTC),
                    )
                    .on_conflict_do_nothing()
                )
                row = await session.get(AnimeDiscovery, document["id"], with_for_update=True)
                assert row
                if document["detailed"] or not row.document.get("detailed"):
                    row.document = document
                    row.search_text = "\n".join(normalized(a) for a in document["aliases"])
                    row.updated_at = datetime.now(UTC)

    async def refresh(self, cache_key: str, operation: str, value: Any) -> None:
        try:
            response = await anime_metadata.request(self.settings, operation, value)
            await self.store(response["items"])
            await self.put(
                cache_key, {"state": "ready", "ids": [d["id"] for d in response["items"]]}, 86400
            )
        except AppError:
            old, _ = await self.cached(cache_key)
            await self.put(cache_key, {**old, "state": "unavailable"}, 60)

    async def search(self, query: str, *, refresh: bool = True) -> dict[str, Any]:
        term = normalized(query)
        if not term:
            raise AppError(422, "invalid_search", "Enter letters or numbers from an anime title.")
        cache_key = key("query", term)
        receipt, fresh = await self.cached(cache_key)
        checking = False
        if refresh and self.settings.anime_catalogue_enabled and not fresh:
            self.start(cache_key, lambda: self.refresh(cache_key, "search", query))
            checking = True
        async with self.db.sessions() as session:
            rows = list(
                (
                    await session.scalars(
                        select(AnimeDiscovery)
                        .where(AnimeDiscovery.search_text.contains(term, autoescape=True))
                        .limit(100)
                    )
                ).all()
            )
            if receipt.get("ids"):
                rows += list(
                    (
                        await session.scalars(
                            select(AnimeDiscovery).where(AnimeDiscovery.id.in_(receipt["ids"]))
                        )
                    ).all()
                )
            if not rows and len(term) >= 4:
                candidates = (
                    await session.scalars(
                        select(AnimeDiscovery)
                        .order_by(AnimeDiscovery.updated_at.desc())
                        .limit(5000)
                    )
                ).all()
                rows = [
                    r
                    for r in candidates
                    if max(
                        SequenceMatcher(None, term, normalized(a)).ratio()
                        for a in r.document["aliases"]
                    )
                    >= 0.8
                ]
        documents = {r.id: r.document for r in rows}
        result = sorted(
            documents.values(),
            key=lambda d: (
                -max(SequenceMatcher(None, term, normalized(a)).ratio() for a in d["aliases"]),
                d["name"],
            ),
        )[:100]
        return {
            "items": result,
            "state": "checking"
            if checking
            else receipt.get("state", "cached" if result else "disabled"),
            "cached": bool(result),
        }

    async def document(self, anime_id: int) -> dict[str, Any]:
        async with self.db.sessions() as session:
            row = await session.get(AnimeDiscovery, anime_id)
            if not row:
                raise AppError(404, "not_found", "Find this anime through search first.")
            return row.document

    async def check_provider(self, cache_key: str, anime_id: int, provider: str) -> None:
        from media_platform.discovery import discover
        from media_platform.site_discovery import discover_site

        document = await self.document(anime_id)
        old, _ = await self.cached(cache_key)
        entries = [e for e in old.get("entries", []) if matches(document, e)]
        state = "ready"
        if not entries:
            aliases = list(
                dict.fromkeys(
                    a
                    for a in [document.get("russian"), document.get("romaji"), document["name"]]
                    if a
                )
            )[:3]
            for index, alias in enumerate(aliases):
                if index:
                    await asyncio.sleep(3)
                try:
                    if provider == "aniliberty":
                        response = await discover(self.settings, alias)
                        found = [
                            {
                                "provider": provider,
                                "source_id": str(r["release_id"]),
                                "titles": r["titles"],
                                "year": r.get("year"),
                                "format": r.get("format"),
                            }
                            for r in response["results"]
                        ]
                    else:
                        response = await discover_site(
                            self.settings, provider, {"operation": "search", "query": alias}
                        )
                        found = response["results"]
                    entries = [
                        {
                            **entry,
                            "edition_review_required": bool(
                                document.get("year") and not entry.get("year")
                            ),
                        }
                        for entry in found
                        if matches(document, entry)
                    ]
                    if entries:
                        break
                except AppError:
                    state = "unavailable"
            if not entries:
                await self.put(
                    cache_key,
                    {
                        "state": "no_match" if state == "ready" else state,
                        "entries": [],
                        "checked_at": datetime.now(UTC).isoformat(),
                    },
                    3600 if state == "ready" else 60,
                )
                return
        entries = list({e["source_id"]: e for e in entries}.values())[:8]
        result: dict[str, Any] = {
            "state": "matched",
            "entries": entries,
            "checked_at": datetime.now(UTC).isoformat(),
        }
        await self.put(cache_key, result, 300)
        if len(entries) == 1:
            await asyncio.sleep(3)
            try:
                preview = await self.grouped.preview(entries[0])
                result.update(
                    state="ready" if preview.get("episodes") else "listed",
                    episodes=len({e["number"] for e in preview.get("episodes", [])}),
                    voice_attested=bool(preview.get("voice_attested")),
                    truncated=bool(preview.get("truncated")),
                    qualities=sorted(
                        {
                            t["quality"]
                            for t in preview.get("torrents", [])
                            if t.get("quality") in {"480p", "720p", "1080p", "2160p"}
                        }
                    ),
                )
                await self.put(cache_key, result, 300)
            except AppError:
                result["state"] = "availability_unavailable"
                await self.put(cache_key, result, 60)

    async def detail(self, profile_id: uuid.UUID, anime_id: int, current: Any) -> dict[str, Any]:
        document = await self.document(anime_id)
        detail_key = key("detail", anime_id)
        _, fresh = await self.cached(detail_key)
        if self.settings.anime_catalogue_enabled and not fresh:
            self.start(detail_key, lambda: self.refresh(detail_key, "detail", anime_id))
        providers, entries = [], []
        names = self.providers()
        for provider in names:
            cache_key = key("provider", anime_id, provider)
            cached, fresh = await self.cached(cache_key)
            checking = (
                self.start(
                    cache_key,
                    lambda p=provider, k=cache_key: self.check_provider(k, anime_id, p),
                    provider=True,
                )
                if not fresh
                else cache_key in self.pending
            )
            candidates = cached.get("entries", [])
            providers.append(
                {
                    "provider": provider,
                    "label": LABELS[provider],
                    **{k: v for k, v in cached.items() if k != "entries"},
                    "checking": checking,
                    "state": cached.get("state", "checking" if checking else "busy"),
                    "editions": candidates,
                }
            )
            entries.extend(candidates)
        async with self.db.sessions() as session:
            pref = await session.get(AnimeSearchPreference, profile_id)
            preferred = pref.provider if pref else None
        return {
            "id": anime_id,
            "name": document["name"],
            "entries": entries,
            "providers_status": providers,
            "preferred_provider": preferred,
            "poster_url": f"/api/v1/web/profiles/{profile_id}/anime-discovery/{anime_id}/poster"
            if document.get("poster")
            else None,
            "metadata": {
                **document,
                "synopsis": {"status": "missing_verified_english", "text": None},
                "schedule": [],
            },
            "catalogue_refreshing": detail_key in self.pending,
        }

    def snapshot(
        self, profile_id: uuid.UUID, current: Any, anime_id: int, entry: dict[str, Any]
    ) -> str:
        cache_key = key(str(profile_id), str(current.session_id), anime_id, entry)
        value = self.snapshots.get(cache_key)
        if (
            value
            and value in self.grouped.snapshots
            and self.grouped.snapshots[value][0] > monotonic()
        ):
            return value
        value = self.grouped.save(profile_id, current, [entry], [[0]])
        self.snapshots[cache_key] = value
        while len(self.snapshots) > 128:
            self.snapshots.popitem(last=False)
        return value


def add_discovery(app: FastAPI, principal: Any, grouped: Any, titles: Any, counts: Any) -> None:
    service = Discovery(grouped)
    app.state.anime_discovery = service
    prefix = "/api/v1/web/profiles/{profile_id}/anime-discovery"

    async def authorize(profile_id: uuid.UUID, current: Any, owner: bool = False) -> Any:
        async with service.db.sessions() as session:
            return await service.planning.profile(session, profile_id, current, owner=owner)

    @app.get(prefix)
    async def search(
        profile_id: uuid.UUID,
        q: str = Query(min_length=2, max_length=160),
        kind: Literal["anime", "movie", "tv"] | None = None,
        status: Literal["all", "downloaded", "watched", "saved"] = "all",
        sort: Literal["name", "newest", "year"] = "name",
        offset: int = Query(0, ge=0, le=100000),
        limit: int = Query(36, ge=1, le=72),
        current: Any = Depends(principal),
    ) -> Any:
        from pydantic import ValidationError

        from media_platform.acquisition_schemas import DiscoverySearch

        try:
            q = DiscoverySearch(query=q).query
        except ValidationError:
            raise AppError(422, "invalid_search", "Enter a title of 2–160 characters.") from None
        profile = await authorize(profile_id, current)
        local = await titles(
            profile_id,
            current,
            q=q,
            kind=kind,
            status=status,
            sort=sort,
            offset=0,
            limit=500,
            include_sources=False,
        )
        if kind in {"movie", "tv"} or profile.owner_id != current.user.id:
            return {
                **local,
                "items": local["items"][offset : offset + limit],
                "offset": offset,
                "limit": limit,
                "online": {"state": "local"},
            }
        found = await service.search(q, refresh=status == "all")
        items_by_id = {item["id"]: item for item in local["items"]}
        linked: dict[int, str] = {}
        async with service.db.sessions() as session:
            # Only current confirmed provider IDs establish library status.
            # Full-alias display suggestions alone never imply ownership.
            keys = {key("provider", d["id"], p): d["id"] for d in found["items"] for p in LABELS}
            receipts = (
                (
                    await session.scalars(
                        select(DiscoveryCache).where(DiscoveryCache.key.in_(keys))
                    )
                ).all()
                if keys
                else []
            )
            sources = {
                (e["provider"], e["source_id"]): keys[r.key]
                for r in receipts
                for e in r.document.get("entries", [])
            }
            records = (
                (
                    await session.scalars(
                        select(SourceRecord).where(
                            tuple_(SourceRecord.provider, SourceRecord.source_id).in_(sources)
                        )
                    )
                ).all()
                if sources
                else []
            )
            identities: dict[int, set[str]] = {}
            for record in records:
                resolution = await service.planning.catalogue._resolve(session, record.id)
                if resolution.status == "confirmed":
                    identities.setdefault(sources[(record.provider, record.source_id)], set()).add(
                        str(resolution.title_id)
                    )
            linked = {did: next(iter(ids)) for did, ids in identities.items() if len(ids) == 1}
            if linked:
                ep, downloaded, completed, saved, marked = counts(profile_id)
                rows = (
                    (
                        await session.execute(
                            select(
                                cast(CatalogueTitle.id, String).label("id"),
                                CatalogueTitle.name,
                                CatalogueTitle.kind,
                                CatalogueTitle.format,
                                CatalogueTitle.year,
                                ep.label("episodes"),
                                downloaded.label("downloaded"),
                                completed.label("completed"),
                                func.coalesce(saved, False).label("saved"),
                                (
                                    func.coalesce(marked, False) | ((ep > 0) & (completed == ep))
                                ).label("watched"),
                            ).where(
                                CatalogueTitle.id.in_([uuid.UUID(tid) for tid in linked.values()]),
                                CatalogueTitle.kind == "anime",
                            )
                        )
                    )
                    .mappings()
                    .all()
                )
                items_by_id.update({r["id"]: dict(r) for r in rows})
        items = list(items_by_id.values())
        for doc in found["items"]:
            if doc["id"] in linked and linked[doc["id"]] in items_by_id:
                item = items_by_id[linked[doc["id"]]]
                item["poster_url"] = (
                    f"/api/v1/web/profiles/{profile_id}/anime-discovery/{doc['id']}/poster"
                    if doc.get("poster")
                    else None
                )
                # Preserve the local player-led route; discovery remains available
                # by its permanent metadata URL.
                continue
            items.append(
                {
                    "id": "discovery:" + str(doc["id"]),
                    "name": doc["name"],
                    "kind": "anime",
                    "format": doc.get("format") or "unknown",
                    "year": doc["year"],
                    "episodes": doc["total_episodes"] or 0,
                    "downloaded": 0,
                    "completed": 0,
                    "saved": False,
                    "watched": False,
                    "group_path": f"/anime/discover/{doc['id']}",
                    "poster_url": f"/api/v1/web/profiles/{profile_id}/anime-discovery/{doc['id']}/poster"
                    if doc.get("poster")
                    else None,
                }
            )
        if status != "all":
            items = [item for item in items if bool(item[status])]
        if sort in {"year", "newest"}:
            items.sort(key=lambda item: -(item.get("year") or 0))
        elif sort == "name":
            items.sort(key=lambda item: item["name"].casefold())
        return {
            "items": items[offset : offset + limit],
            "total": len(items),
            "offset": offset,
            "limit": limit,
            "online": {"state": found["state"]},
            "providers": [],
        }

    @app.get(prefix + "/{anime_id}")
    async def detail(
        profile_id: uuid.UUID, anime_id: int, current: Any = Depends(principal)
    ) -> Any:
        await authorize(profile_id, current, owner=True)
        return await service.detail(profile_id, anime_id, current)

    @app.get(prefix + "/{anime_id}/selection")
    async def selection(
        profile_id: uuid.UUID,
        anime_id: int,
        provider: str,
        source_id: str,
        current: Any = Depends(principal),
    ) -> Any:
        await authorize(profile_id, current, owner=True)
        cached, _ = await service.cached(key("provider", anime_id, provider))
        if provider not in service.providers():
            raise AppError(409, "provider_disabled", "Provider is disabled.")
        entry = next((e for e in cached.get("entries", []) if e["source_id"] == source_id), None)
        if not entry:
            raise AppError(409, "selection_changed", "Refresh provider availability.")
        snapshot = service.snapshot(profile_id, current, anime_id, entry)
        return {"snapshot": snapshot, "group": 0}

    @app.put(prefix + "/preference")
    async def preference(
        profile_id: uuid.UUID, data: PreferredProvider, current: Any = Depends(principal)
    ) -> Any:
        async with service.planning.catalogue.write() as session:
            await service.planning.profile(session, profile_id, current, owner=True)
            await session.execute(
                insert(AnimeSearchPreference)
                .values(profile_id=profile_id, provider=data.provider)
                .on_conflict_do_update(
                    index_elements=[AnimeSearchPreference.profile_id],
                    set_={"provider": data.provider},
                )
            )
        return {"provider": data.provider}

    @app.get(prefix + "/{anime_id}/poster")
    async def poster(
        profile_id: uuid.UUID, anime_id: int, current: Any = Depends(principal)
    ) -> Response:
        await authorize(profile_id, current)
        document = await service.document(anime_id)
        if not document.get("poster") or not service.settings.anime_catalogue_enabled:
            raise AppError(404, "poster_unavailable", "Artwork is unavailable.")
        body = await grouped.artwork.image("shikimori", document["poster"])
        if not body:
            raise AppError(404, "poster_unavailable", "Artwork is unavailable.")
        await authorize(profile_id, current)
        return Response(
            body,
            media_type=image_media_type(body),
            headers={
                "Cache-Control": "private, max-age=3600",
                "Cross-Origin-Resource-Policy": "same-origin",
            },
        )
