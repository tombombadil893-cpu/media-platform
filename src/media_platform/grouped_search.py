"""Browser search snapshots; grouping has no acquisition or catalogue authority."""

import asyncio
import uuid
from collections import OrderedDict
from copy import deepcopy
from time import monotonic
from typing import Any, Literal

from fastapi import Depends, FastAPI, Query
from fastapi.responses import Response
from pydantic import ValidationError
from sqlalchemy import String, cast, func, select

from media_platform import anime_grouping as grouping
from media_platform.anime_presentation import presentation
from media_platform.anime_sites import LABELS
from media_platform.errors import AppError
from media_platform.models import CataloguePart, CatalogueTitle, SourceRecord, TitleAlias
from media_platform.provider_http import image_media_type
from media_platform.search_artwork import Artwork
from media_platform.search_grouping import group_results
from media_platform.site_discovery import discover_site


class GroupedSearch:
    def __init__(self, planning: Any, search: Any, settings: Any):
        self.planning, self.search = planning, search
        self.settings = settings
        self.artwork = Artwork(settings)
        self.lock = asyncio.Lock()
        self.cache: OrderedDict[tuple[str, str, str], tuple[float, dict[str, Any]]] = OrderedDict()
        self.snapshots: OrderedDict[str, tuple[float, str, str, dict[str, Any]]] = OrderedDict()
        self.previews: OrderedDict[str, tuple[float, dict[str, Any]]] = OrderedDict()
        self.review_resources: OrderedDict[str, tuple[float, dict[str, Any]]] = OrderedDict()
        self.preview_locks = {name: asyncio.Lock() for name in LABELS}

    async def remote(self, profile_id: uuid.UUID, current: Any, query: str) -> dict[str, Any]:
        key = (str(profile_id), str(current.session_id), query)
        async with self.lock:
            now = monotonic()
            for old in list(self.cache):
                if self.cache[old][0] <= now:
                    del self.cache[old]
            if key in self.cache:
                self.cache.move_to_end(key)
                return deepcopy(self.cache[key][1])

            async def site(provider: str) -> dict[str, Any]:
                try:
                    return await discover_site(
                        self.settings, provider, {"operation": "search", "query": query}
                    )
                except AppError as error:
                    return {
                        "provider": provider,
                        "state": "unavailable",
                        "error": error.code,
                        "results": [],
                    }

            liberty, *others = await asyncio.gather(
                self.search.search(profile_id, current.session_id, query),
                *(site(p) for p in self.settings.anime_sites),
            )
            entries = [
                {
                    "provider": "aniliberty",
                    "source_id": str(r["release_id"]),
                    "titles": r["titles"],
                    "year": r["year"],
                    "format": r.get("format"),
                }
                for r in liberty["results"]
            ]
            states = [{"provider": "aniliberty", "state": liberty["state"]}]
            for result in others:
                states.append({"provider": result["provider"], "state": result["state"]})
                entries.extend(result["results"])
            result = {
                "entries": entries[:80],
                "providers": states,
                "truncated": len(entries) > 80
                or liberty.get("truncated", False)
                or any(r.get("truncated") for r in others),
            }
            self.cache[key] = (monotonic() + 60, deepcopy(result))
            while len(self.cache) > 64:
                self.cache.popitem(last=False)
            return result

    def save(
        self,
        profile_id: uuid.UUID,
        current: Any,
        entries: list[dict[str, Any]],
        groups: list[list[int]],
    ) -> str:
        now = monotonic()
        for old in list(self.snapshots):
            if self.snapshots[old][0] <= now:
                del self.snapshots[old]
        key = str(uuid.uuid4())
        self.snapshots[key] = (
            now + 900,
            str(profile_id),
            str(current.session_id),
            {"entries": deepcopy(entries), "groups": groups},
        )
        while len(self.snapshots) > 128:
            self.snapshots.popitem(last=False)
        return key

    async def load(
        self, profile_id: uuid.UUID, current: Any, snapshot: str, group: int
    ) -> list[dict[str, Any]]:
        async with self.planning.db.sessions() as session:
            await self.planning.profile(session, profile_id, current, owner=True)
        value = self.snapshots.get(snapshot)
        if (
            not value
            or value[0] <= monotonic()
            or value[1:3] != (str(profile_id), str(current.session_id))
            or not 0 <= group < len(value[3]["groups"])
        ):
            raise AppError(409, "search_expired", "Search again to refresh these results.")
        return deepcopy([value[3]["entries"][i] for i in value[3]["groups"][group]])

    async def preview(self, entry: dict[str, Any], torrent_id: str | None = None) -> dict[str, Any]:
        key = f"{entry['provider']}:{entry['source_id']}:{torrent_id}"
        async with self.preview_locks[entry["provider"]]:
            now = monotonic()
            for old in list(self.previews):
                if self.previews[old][0] <= now:
                    del self.previews[old]
            if key in self.previews:
                return deepcopy(self.previews[key][1])
            result = await self.fetch_preview(entry, torrent_id)
            self.previews[key] = (monotonic() + 45, deepcopy(result))
            while len(self.previews) > 128:
                self.previews.popitem(last=False)
            return result

    async def fetch_preview(
        self, entry: dict[str, Any], torrent_id: str | None = None
    ) -> dict[str, Any]:
        if entry["provider"] == "aniliberty":
            from media_platform.discovery import discover

            result = await discover(
                self.settings,
                "",
                browse={
                    "operation": "preview",
                    "release_id": int(entry["source_id"]),
                    "torrent_id": int(torrent_id) if torrent_id else None,
                },
            )
            observation = result["observation"]
            result["episodes"] = [
                {"source_episode_id": e["source_episode_id"], "number": int(e["number"])}
                for e in observation["episodes"]
                if str(e["number"]).isdigit()
            ]
            return result
        return await discover_site(
            self.settings,
            entry["provider"],
            {
                "operation": "preview",
                "source_id": entry["source_id"],
                "path": entry.get("path"),
                "torrent_id": torrent_id,
                "enumerate_files": torrent_id is None,
            },
        )


def season_key(entry: dict[str, Any]) -> str:
    signature = grouping.signature(entry)
    return f"{signature['season'] or 1}:{signature['cour'] or 1}"


def add_grouped_routes(
    app: FastAPI, principal: Any, planning: Any, search: Any, titles: Any, counts: Any
) -> GroupedSearch:
    service = GroupedSearch(planning, search, app.state.settings)

    @app.get("/api/v1/web/profiles/{profile_id}/anime-search")
    async def browse(
        profile_id: uuid.UUID,
        q: str = Query(min_length=2, max_length=160),
        kind: Literal["anime", "movie", "tv"] | None = None,
        status: Literal["all", "downloaded", "watched", "saved"] = "all",
        sort: Literal["name", "newest", "year"] = "name",
        offset: int = Query(0, ge=0),
        limit: int = Query(36, ge=1, le=72),
        current: Any = Depends(principal),
    ) -> Any:
        from media_platform.acquisition_schemas import DiscoverySearch

        try:
            query = DiscoverySearch(query=q).query
        except ValidationError:
            raise AppError(422, "invalid_search", "Enter a title of 2–160 characters.") from None
        async with planning.db.sessions() as session:
            profile = await planning.profile(session, profile_id, current)
            owner = profile.owner_id == current.user.id
        local = await titles(
            profile_id,
            current,
            q=query,
            kind=kind,
            status="all",
            sort="name",
            limit=500,
            offset=0,
            include_sources=False,
        )
        if not owner or kind in {"movie", "tv"}:
            local = await titles(
                profile_id,
                current,
                q=query,
                kind=kind,
                status=status,
                sort=sort,
                limit=limit,
                offset=offset,
                include_sources=False,
            )
            local["online"] = {
                "state": "owner_only" if not owner else "not_applicable",
                "truncated": False,
            }
            return local
        remote = await service.remote(profile_id, current, query)
        entries = remote["entries"]
        public_count = len(entries)
        async with planning.db.sessions() as session:
            await planning.profile(session, profile_id, current, owner=True)
            for entry in entries:
                record = await session.scalar(
                    select(SourceRecord).where(
                        SourceRecord.provider == entry["provider"],
                        SourceRecord.source_id == entry["source_id"],
                    )
                )
                resolution = (
                    await planning.catalogue._resolve(session, record.id) if record else None
                )
                if resolution and resolution.status == "confirmed":
                    entry["canonical_id"] = str(resolution.title_id)
                    if resolution.part_id:
                        part = await session.get(CataloguePart, resolution.part_id)
                        if part:
                            entry["season"] = part.season
                            if part.kind == "cour":
                                entry["cour"] = part.number
                elif resolution and resolution.status in {
                    "rejected",
                    "stale_mapping",
                    "ambiguous",
                    "conflict",
                }:
                    entry["blocked"] = True
            known_ids = {uuid.UUID(e["canonical_id"]) for e in entries if e.get("canonical_id")}
            missing_ids = known_ids - {uuid.UUID(t["id"]) for t in local["items"]}
            if missing_ids:
                ep_count, downloaded_count, completed_count, saved_count, marked = counts(
                    profile_id
                )
                rows = (
                    (
                        await session.execute(
                            select(
                                cast(CatalogueTitle.id, String).label("id"),
                                CatalogueTitle.name,
                                CatalogueTitle.kind,
                                CatalogueTitle.format,
                                CatalogueTitle.year,
                                ep_count.label("episodes"),
                                downloaded_count.label("downloaded"),
                                completed_count.label("completed"),
                                func.coalesce(saved_count, False).label("saved"),
                                (
                                    func.coalesce(marked, False)
                                    | ((ep_count > 0) & (completed_count == ep_count))
                                ).label("watched"),
                            ).where(
                                CatalogueTitle.id.in_(missing_ids), CatalogueTitle.kind == "anime"
                            )
                        )
                    )
                    .mappings()
                    .all()
                )
                local["items"].extend(dict(r) for r in rows)
            local_by_id = {t["id"]: t for t in local["items"]}
            for entry in entries:
                if entry.get("canonical_id") in local_by_id:
                    entry["format"] = local_by_id[entry["canonical_id"]]["format"]
            for title in local["items"]:
                aliases = list(
                    (
                        await session.scalars(
                            select(TitleAlias.text)
                            .where(TitleAlias.title_id == uuid.UUID(title["id"]))
                            .limit(40)
                        )
                    ).all()
                )
                entry = {
                    "provider": "local",
                    "source_id": title["id"],
                    "canonical_id": title["id"],
                    "titles": list(dict.fromkeys([title["name"], *aliases])),
                    "format": title["format"],
                    "year": title["year"],
                    "local": title,
                    "kind": title["kind"],
                }
                parts = list(
                    (
                        await session.scalars(
                            select(CataloguePart)
                            .where(CataloguePart.title_id == uuid.UUID(title["id"]))
                            .order_by(CataloguePart.season, CataloguePart.number)
                        )
                    ).all()
                )
                if parts:
                    entries.extend(
                        {
                            **entry,
                            "season": p.season,
                            "cour": p.number if p.kind == "cour" else None,
                        }
                        for p in parts
                        if p.kind in {"season", "cour"} or title["format"] != "series"
                    )
                else:
                    entries.append(entry)
        groups, method = await group_results(
            planning, app.state.settings, profile_id, current, entries[:public_count]
        )
        groups = grouping.fallback(entries, initial=groups, start=public_count)
        async with planning.db.sessions() as session:
            await planning.profile(session, profile_id, current, owner=True)
        snapshot = service.save(profile_id, current, entries, groups)
        cards = []
        for index, indices in enumerate(groups):
            members = [entries[i] for i in indices]
            local_titles = {m["source_id"]: m["local"] for m in members if m["provider"] == "local"}
            available = list(local_titles.values())
            downloaded = sum(t["downloaded"] for t in available)
            watched_ids = {t["id"] for t in available if t["watched"]}
            watched = bool(available) and all(m.get("canonical_id") in watched_ids for m in members)
            saved = any(t["saved"] for t in available)
            if status != "all" and not {
                "downloaded": downloaded,
                "watched": watched,
                "saved": saved,
            }.get(status):
                continue
            first = members[0]
            cards.append(
                {
                    "id": first["source_id"]
                    if first.get("kind") in {"movie", "tv"}
                    else f"{snapshot}/{index}",
                    "group_path": None
                    if first.get("kind") in {"movie", "tv"}
                    else f"/anime/groups/{snapshot}/{index}",
                    "name": grouping.display_name(members),
                    "poster_url": (
                        f"/api/v1/web/profiles/{profile_id}/anime-groups/{snapshot}/{index}/poster"
                        if service.artwork.sources(members)
                        else None
                    ),
                    "kind": first.get("kind", "anime"),
                    "format": first.get("format") or "unknown",
                    "year": min((m["year"] for m in members if m.get("year")), default=None),
                    "episodes": sum(t["episodes"] for t in available),
                    "downloaded": downloaded,
                    "completed": sum(t["completed"] for t in available),
                    "saved": saved,
                    "watched": watched,
                    "seasons": len({season_key(m) for m in members}),
                    "providers": list(
                        dict.fromkeys(
                            LABELS[m["provider"]] for m in members if m["provider"] != "local"
                        )
                    ),
                }
            )
        cards.sort(
            key=lambda c: (
                -(c["year"] or 0) if sort in {"year", "newest"} else 0,
                c["name"].casefold(),
                c["id"],
            )
        )
        return {
            "items": cards[offset : offset + limit],
            "total": len(cards),
            "offset": offset,
            "limit": limit,
            "grouping": method,
            "providers": remote["providers"],
            "online": {
                "state": "unavailable"
                if any(p["state"] == "unavailable" for p in remote["providers"])
                else "ready",
                "truncated": remote["truncated"] or local["total"] > 500,
            },
        }

    @app.get("/api/v1/web/profiles/{profile_id}/anime-groups/{snapshot}/{group}/poster")
    async def poster(
        profile_id: uuid.UUID, snapshot: str, group: int, current: Any = Depends(principal)
    ) -> Response:
        entries = await service.load(profile_id, current, snapshot, group)
        body = await service.artwork.get(entries)
        # A request may have waited for another image; recheck current authority.
        await service.load(profile_id, current, snapshot, group)
        return Response(
            body,
            media_type=image_media_type(body),
            headers={
                "Cache-Control": "private, no-store",
                "Cross-Origin-Resource-Policy": "same-origin",
            },
        )

    @app.get("/api/v1/web/profiles/{profile_id}/anime-groups/{snapshot}/{group}")
    async def details(
        profile_id: uuid.UUID, snapshot: str, group: int, current: Any = Depends(principal)
    ) -> Any:
        entries = await service.load(profile_id, current, snapshot, group)
        seasons: dict[str, dict[str, Any]] = {}
        for entry in entries:
            key = season_key(entry)
            sig = grouping.signature(entry)
            label = (
                (f"Season {sig['season']}" if sig["season"] else "Unnumbered season")
                if entry.get("format") == "series"
                else str(entry.get("format") or "Release").title()
            )
            if sig["cour"]:
                label += f" · Part {sig['cour']}"
            season = seasons.setdefault(
                key,
                {
                    "id": key,
                    "label": label,
                    "format": entry.get("format"),
                    "season": sig["season"] or 1,
                    "cour": sig["cour"],
                    "providers": [],
                    "local_titles": [],
                },
            )
            if sig["cour"]:
                season["cour"] = sig["cour"]
                season["label"] = label
            if entry["provider"] == "local":
                season["local_titles"].append(
                    {"id": entry["source_id"], "name": entry["titles"][0]}
                )
            elif LABELS[entry["provider"]] not in season["providers"]:
                season["providers"].append(LABELS[entry["provider"]])
        return {
            "name": grouping.display_name(entries),
            "entries": entries,
            "poster_url": f"/api/v1/web/profiles/{profile_id}/anime-groups/{snapshot}/{group}/poster"
            if service.artwork.sources(entries)
            else None,
            "seasons": sorted(seasons.values(), key=lambda s: tuple(map(int, s["id"].split(":")))),
            "metadata": await presentation(planning, entries),
        }

    @app.get("/api/v1/web/profiles/{profile_id}/anime-groups/{snapshot}/{group}/seasons/{season}")
    async def episodes(
        profile_id: uuid.UUID,
        snapshot: str,
        group: int,
        season: str,
        current: Any = Depends(principal),
    ) -> Any:
        entries = await service.load(profile_id, current, snapshot, group)
        selected = [
            (i, e)
            for i, e in enumerate(entries)
            if season_key(e) == season and e["provider"] != "local"
        ][:12]

        async def load(index: int, entry: dict[str, Any]) -> dict[str, Any]:
            try:
                preview = await service.preview(entry)
                # Inspect one pack when the site does not enumerate episodes separately.
                if not preview.get("episodes") and preview.get("torrents"):
                    await asyncio.sleep(3)
                    preview = await service.preview(entry, str(preview["torrents"][0]["id"]))
                    preview["episodes"] = [
                        {
                            "source_episode_id": f"torrent-{preview['torrent_id']}-file-{f['index']}",
                            "number": f["episode_hint"],
                            "file_index": f["index"],
                        }
                        for f in preview.get("files", [])
                        if f["episode_hint"]
                    ]
                return {
                    "entry": index,
                    "source_id": entry["source_id"],
                    "provider": entry["provider"],
                    "label": LABELS[entry["provider"]],
                    "state": "ready",
                    "episodes": preview.get("episodes", []),
                    "torrents": preview.get("torrents", []),
                    "torrent_id": preview.get("torrent_id"),
                    "voice_attested": preview.get("voice_attested", False),
                    "metadata": preview.get("metadata", {}),
                    "truncated": preview.get("truncated", False),
                }
            except AppError:
                return {
                    "entry": index,
                    "provider": entry["provider"],
                    "label": LABELS[entry["provider"]],
                    "state": "unavailable",
                    "episodes": [],
                }

        providers = await asyncio.gather(*(load(i, e) for i, e in selected))
        await service.load(profile_id, current, snapshot, group)
        return {
            "providers": providers,
            "episodes": sorted({e["number"] for p in providers for e in p["episodes"]}),
            "truncated": any(p.get("truncated") for p in providers)
            or sum(season_key(e) == season and e["provider"] != "local" for e in entries) > 12,
        }

    return service
