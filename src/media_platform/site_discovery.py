"""Isolated, paced on-demand adapters for the three optional publisher sites."""

import asyncio
import base64
import contextlib
import json
import os
import re
import sys
import time
from datetime import timedelta
from typing import Any
from urllib.parse import urlencode

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from media_platform import anime_sites as sites
from media_platform.acquisition_schemas import DiscoverySearch
from media_platform.child_exec import parent_death
from media_platform.config import Settings
from media_platform.db import Database
from media_platform.errors import AppError
from media_platform.models import ProviderBudget, StorageRoot
from media_platform.provider_http import ProviderError, fetch
from media_platform.security import digest
from media_platform.storage import DownloadError, Storage, file_lock


def request(settings: Settings, provider: str, action: dict[str, Any]) -> dict[str, Any]:
    origin = sites.ORIGINS[provider]
    last_request = 0.0

    def get(path: str, *, binary: bool = False, html: bool = True) -> bytes:
        nonlocal last_request
        if last_request:
            time.sleep(max(0, 1 - (time.monotonic() - last_request)))
        last_request = time.monotonic()
        result = fetch(
            path if path.startswith("https://") else origin + path,
            settings,
            None,
            None,
            binary=binary,
            html=html and not binary,
            allow_chunked=True,
        )
        assert result.body
        return result.body

    if action["operation"] == "search":
        query = DiscoverySearch(query=action["query"]).query
        raw = get(
            "/index.php?" + urlencode({"do": "search", "subaction": "search", "story": query})
        )
        entries = sites.search_page(provider, sites.decode_page(raw))
        return {
            "provider": provider,
            "results": entries,
            "state": "ready",
            "truncated": len(entries) == 20,
        }
    source_id = action.get("source_id", "")
    if not re.fullmatch(r"[0-9]{1,10}", source_id):
        raise ProviderError("provider_invalid_selection")
    if provider == "animevost":
        result = sites.vost_details(
            json.loads(
                get(f"https://api.animevost.org/animevost/api/v0.2/GetInfo/{source_id}", html=False)
            ),
            source_id,
        )
    else:
        path = sites.article_path(provider, action.get("path", ""))
        if not path or path[0] != source_id:
            raise ProviderError("provider_invalid_selection")
        document = sites.decode_page(get(path[1]))
        torrents, voice = sites.torrent_links(provider, document)
        result = {
            "provider": provider,
            "source_id": source_id,
            "torrents": torrents,
            "truncated": len(torrents) == 1000,
            "voice_attested": voice,
            "episodes": [
                {
                    "source_episode_id": f"torrent-{t['id']}",
                    "number": t["episode"],
                    "torrent_id": t["id"],
                }
                for t in torrents
                if t.get("episode")
            ],
        }
    torrent_id = action.get("torrent_id")
    if torrent_id is None:
        if provider == "anidub" and action.get("enumerate_files"):
            result["episodes"] = []
            for torrent in result["torrents"][:8]:
                raw = get(f"/engine/download.php?id={torrent['id']}", binary=True)
                files = sites.torrent_files(raw)["files"]
                result["episodes"].extend(
                    {
                        "source_episode_id": f"torrent-{torrent['id']}-file-{f['index']}",
                        "number": f["episode_hint"],
                        "file_index": f["index"],
                        "torrent_id": torrent["id"],
                    }
                    for f in files
                    if f["episode_hint"]
                )
            result["truncated"] = len(result["torrents"]) > 8 or len(result["episodes"]) > 1000
            result["episodes"] = result["episodes"][:1000]
        return result
    if not re.fullmatch(r"[0-9]{1,15}", str(torrent_id)):
        raise ProviderError("provider_invalid_selection")
    if provider == "animevost":
        episode = next(
            (e for e in result["episodes"] if e["source_episode_id"] == torrent_id), None
        )
        if not episode:
            raise ProviderError("provider_episode_changed")
        raw = get(f"/torrent.php?id={torrent_id}", binary=True)
    else:
        if not any(t["id"] == torrent_id for t in result["torrents"]):
            raise ProviderError("provider_torrent_changed")
        endpoint = "download" if provider == "anidub" else "gettorrent"
        raw = get(f"/engine/{endpoint}.php?id={torrent_id}", binary=True)
    result.update(sites.torrent_files(raw))
    result["torrent_id"] = torrent_id
    # Only the parent service receives metainfo/private transport hints, never the browser.
    result["metainfo_base64"] = base64.b64encode(raw).decode("ascii")
    if provider == "animevost":
        if len(result["files"]) != 1:
            raise ProviderError("provider_file_selection_changed")
        frame = sites.decode_page(get(f"/frame5.php?play={torrent_id}"))
        result["https_seed"] = sites.vost_seed(frame, torrent_id, result["info_hash"])
        assert episode
        result["files"][0].update(episode_hint=episode["number"], resolution=720)
    return result


async def run(
    db: Database, settings: Settings, provider: str, action: dict[str, Any]
) -> dict[str, Any]:
    if provider not in settings.anime_sites or provider not in sites.ORIGINS:
        raise ProviderError("provider_not_configured")
    async with db.sessions() as session:
        root = await session.scalar(select(StorageRoot).where(StorageRoot.kind == "staging"))
    if not root:
        raise ProviderError("provider_storage_unavailable")
    with (
        Storage(settings).root(root) as fd,
        file_lock(fd, "provider-" + digest(provider) + ".lock"),
    ):
        async with db.sessions.begin() as session:
            now = await session.scalar(select(func.clock_timestamp()))
            assert now
            budget = await session.get(ProviderBudget, provider, with_for_update=True)
            if budget and budget.next_allowed_at > now:
                raise ProviderError("provider_cooldown")
            await session.execute(
                insert(ProviderBudget)
                .values(provider=provider, next_allowed_at=now + timedelta(seconds=3))
                .on_conflict_do_update(
                    index_elements=[ProviderBudget.provider],
                    set_={"next_allowed_at": now + timedelta(seconds=3)},
                )
            )
        try:
            return request(settings, provider, action)
        except DownloadError as error:
            async with db.sessions.begin() as session:
                budget = await session.get(ProviderBudget, provider, with_for_update=True)
                assert budget
                budget.next_allowed_at = now + timedelta(
                    seconds=max(60, min(86400, getattr(error, "retry_after", 0)))
                )
            raise


async def discover_site(
    settings: Settings, provider: str, action: dict[str, Any]
) -> dict[str, Any]:
    if provider not in settings.anime_sites:
        raise AppError(503, "provider_not_configured", "This provider is not configured.")
    value = settings.model_dump(mode="json")
    value["database_url"] = settings.database_url.get_secret_value()
    child = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        __name__,
        str(os.getpid()),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        async with asyncio.timeout(settings.provider_timeout_seconds * 4 + 10):
            assert child.stdin and child.stdout
            child.stdin.write(
                json.dumps({"settings": value, "provider": provider, "action": action}).encode()
            )
            await child.stdin.drain()
            child.stdin.close()
            raw = bytearray()
            while chunk := await child.stdout.read(min(65536, 524289 - len(raw))):
                raw.extend(chunk)
                if len(raw) > 524288:
                    raise ValueError
            await child.wait()
            result = json.loads(raw)
        if child.returncode or "error" in result:
            code = result.get("error")
            safe = {
                "provider_not_configured",
                "provider_cooldown",
                "provider_backoff",
                "provider_http_rejected",
                "provider_episode_changed",
                "provider_torrent_changed",
                "provider_seed_unavailable",
            }
            raise AppError(
                503,
                code if code in safe else "provider_unavailable",
                "This provider is temporarily unavailable. Other providers remain available.",
            )
        return dict(result)
    except ValueError, TypeError, TimeoutError:
        raise AppError(
            503, "provider_unavailable", "This provider is temporarily unavailable."
        ) from None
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
        result = await run(db, settings, value["provider"], value["action"])
        print(json.dumps(result))
        return 0
    except Exception as error:
        print(
            json.dumps(
                {
                    "error": error.code
                    if isinstance(error, DownloadError)
                    else "provider_unavailable"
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
