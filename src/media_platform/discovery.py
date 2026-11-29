"""Bounded read-only AniLiberty title discovery, isolated from API/bot processes."""

import asyncio
import contextlib
import json
import os
import sys
from datetime import timedelta
from typing import Any
from urllib.parse import urlencode

from sqlalchemy import func, select

from media_platform.acquisition_schemas import DiscoverySearch
from media_platform.aniliberty import API
from media_platform.child_exec import parent_death
from media_platform.config import Settings
from media_platform.db import Database
from media_platform.errors import AppError
from media_platform.models import ProviderBudget, ProviderFeed, StorageRoot
from media_platform.provider_http import ProviderError, fetch
from media_platform.provider_runner import ProviderRunner
from media_platform.security import digest
from media_platform.storage import DownloadError, Storage, file_lock


def search_results(document: Any) -> dict[str, Any]:
    if not isinstance(document, list) or len(document) > 200:
        raise ProviderError("provider_invalid_search")
    results = []
    seen = set()
    for item in document[:10]:
        if not isinstance(item, dict):
            raise ProviderError("provider_invalid_search")
        release_id, names, year = item.get("id"), item.get("name"), item.get("year")
        if type(release_id) is not int or not 1 <= release_id <= 2147483647 or release_id in seen:
            raise ProviderError("provider_invalid_search")
        seen.add(release_id)
        if not isinstance(names, dict) or (
            year is not None and (type(year) is not int or not 1900 <= year <= 2200)
        ):
            raise ProviderError("provider_invalid_search")
        titles = []
        for key in ("main", "english", "alternative"):
            value = names.get(key)
            if value is None:
                continue
            if (
                not isinstance(value, str)
                or not 1 <= len(value) <= 300
                or any(ord(c) < 32 for c in value)
                or "://" in value
            ):
                raise ProviderError("provider_invalid_search")
            titles.append(value)
        if not titles:
            raise ProviderError("provider_invalid_search")
        results.append(
            {
                "release_id": release_id,
                "titles": titles,
                "year": year,
                "acquisition_ready": False,
                "format": {
                    "TV": "series",
                    "MOVIE": "movie",
                    "OVA": "ova",
                    "ONA": "ona",
                    "SPECIAL": "special",
                }.get(str((item.get("type") or {}).get("value", "")).upper()),
            }
        )
    return {
        "provider": "aniliberty",
        "results": results,
        "truncated": len(document) > 10,
        "automatic_match": False,
    }


async def run_search(
    db: Database, settings: Settings, query: str, browse: dict[str, Any] | None = None
) -> dict[str, Any]:
    if not browse or browse.get("operation") == "search":
        query = DiscoverySearch(query=query, provider="aniliberty").query
    else:
        if any(
            type(browse.get(k)) is not int or not 0 < browse[k] <= 2147483647
            for k in ["release_id"]
            + (["torrent_id"] if browse.get("torrent_id") is not None else [])
        ):
            raise ProviderError("provider_invalid_search")
    async with db.sessions() as session:
        feed = await session.scalar(
            select(ProviderFeed)
            .where(
                ProviderFeed.provider == "aniliberty",
                ProviderFeed.adapter == "aniliberty_v1",
                ProviderFeed.enabled,
                ProviderFeed.permission_expires_at > func.clock_timestamp(),
            )
            .order_by(ProviderFeed.id)
            .limit(1)
        )
        if not feed:
            raise ProviderError("provider_search_not_configured")
        root = await session.get(StorageRoot, feed.staging_root_id)
        assert root
    # Same cross-process lock and shared backoff as scheduled provider polling.
    with (
        Storage(settings).root(root) as fd,
        file_lock(fd, "provider-" + digest("aniliberty") + ".lock"),
    ):
        async with db.sessions.begin() as session:
            current = await session.get(ProviderFeed, feed.id, with_for_update=True)
            now = await session.scalar(select(func.clock_timestamp()))
            assert now
            if not current or not current.enabled or current.permission_expires_at <= now:
                raise ProviderError("provider_search_not_configured")
            budget = await session.get(ProviderBudget, "aniliberty")
            if budget and budget.next_allowed_at > now:
                raise ProviderError("provider_cooldown")
            # Reserve before network I/O so a crash still leaves a pacing fence.
            await ProviderRunner.budget(
                session, "aniliberty", now + timedelta(seconds=2 if browse else 60)
            )
        try:
            if browse and browse.get("operation") != "search":
                from media_platform.aniliberty import browse_preview

                response = fetch(
                    API + f"/anime/releases/{browse['release_id']}",
                    settings,
                    None,
                    None,
                    allow_chunked=True,
                )
                details = json.loads(response.body or b"")
                if details.get("id") != browse["release_id"]:
                    raise ProviderError("provider_identity_changed")
                if browse.get("torrent_id") is None:
                    return browse_preview(details)
                # Check blocks before requesting metainfo and keep provider pacing.
                browse_preview(details)
                await asyncio.sleep(1)
                metainfo = fetch(
                    API + f"/anime/torrents/{browse['torrent_id']}/file",
                    settings.model_copy(update={"provider_max_bytes": 262144}),
                    None,
                    None,
                    binary=True,
                    allow_chunked=True,
                )
                assert metainfo.body
                result = browse_preview(details, metainfo.body, browse["torrent_id"])
                if browse.get("operation") == "strategy":
                    # Internal worker-only evidence. Browser preview routes never request this.
                    import base64

                    from media_platform.anime_sites import torrent_files

                    result.update(torrent_files(metainfo.body))
                    result["metainfo_base64"] = base64.b64encode(metainfo.body).decode("ascii")
                return result
            response = fetch(
                API + "/app/search/releases?" + urlencode({"query": query}),
                settings,
                None,
                None,
                allow_chunked=True,
            )
            assert response.body
            return search_results(json.loads(response.body))
        except (ProviderError, ValueError, TypeError) as error:
            code = error.code if isinstance(error, ProviderError) else "provider_invalid_search"
            delay = (
                max(60, min(86400, error.retry_after)) if isinstance(error, ProviderError) else 60
            )
            async with db.sessions.begin() as session:
                now = await session.scalar(select(func.clock_timestamp()))
                assert now
                await ProviderRunner.budget(session, "aniliberty", now + timedelta(seconds=delay))
            raise ProviderError(code) from None


async def discover(
    settings: Settings, query: str, *, browse: dict[str, Any] | None = None
) -> dict[str, Any]:
    data = settings.model_dump(mode="json")
    data["database_url"] = settings.database_url.get_secret_value()
    child = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "media_platform.discovery",
        str(os.getpid()),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        output, _ = await asyncio.wait_for(
            child.communicate(
                json.dumps({"settings": data, "query": query, "browse": browse}).encode()
            ),
            timeout=settings.provider_timeout_seconds * (2 if browse else 1) + 15,
        )
        if len(output) > (524288 if browse else 65536):
            raise ValueError("bounded output")
        result = json.loads(output)
        if child.returncode or "error" in result:
            code = result.get("error", "provider_search_failed")
            if code not in {
                "provider_search_not_configured",
                "provider_cooldown",
                "provider_backoff",
                "provider_invalid_search",
                "transfer_busy",
            }:
                code = "provider_search_failed"
            raise AppError(503, code, "Provider search unavailable; local search still works.")
        return result
    except TimeoutError, ValueError, TypeError:
        raise AppError(503, "provider_search_failed", "Provider search unavailable.") from None
    finally:
        if child.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                child.kill()
        await child.wait()


async def main() -> int:
    db = None
    try:
        value = json.loads(sys.stdin.buffer.read(65537))
        settings = Settings(**value["settings"])
        db = Database(settings)
        result = await run_search(db, settings, value["query"], value.get("browse"))
        print(json.dumps(result))
        return 0
    except Exception as error:
        print(
            json.dumps(
                {
                    "error": error.code
                    if isinstance(error, DownloadError)
                    else "provider_search_failed"
                }
            )
        )
        return 1
    finally:
        if db:
            await db.close()


if __name__ == "__main__":
    parent_death(int(sys.argv[1]))
    raise SystemExit(asyncio.run(main()))
