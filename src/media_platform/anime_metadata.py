"""Bounded public Shikimori metadata. No credentials, synopsis publication or acquisition."""

import asyncio
import contextlib
import json
import os
import re
import sys
from datetime import timedelta
from typing import Any
from urllib.parse import urlencode

from sqlalchemy import func, select

from media_platform.catalogue import lock_key
from media_platform.child_exec import parent_death
from media_platform.config import Settings
from media_platform.db import Database
from media_platform.errors import AppError
from media_platform.models import ProviderBudget
from media_platform.provider_http import ProviderError, fetch

ORIGIN = "https://shikimori.io"
FORMATS = {
    "tv": "series",
    "movie": "movie",
    "ova": "ova",
    "ona": "ona",
    "special": "special",
    "tv_special": "special",
}


def clean(value: Any) -> str:
    return " ".join(str(value or "").split())[:300]


def normalize(value: Any) -> dict[str, Any]:
    if (
        not isinstance(value, dict)
        or type(value.get("id")) is not int
        or not 0 < value["id"] < 2147483647
    ):
        raise ValueError("Invalid metadata identity")
    aliases: list[Any] = [value.get("name"), value.get("russian")]
    for field in ("english", "japanese", "synonyms"):
        if isinstance(value.get(field), list):
            aliases.extend(value[field][:30])
    aliases = list(dict.fromkeys(clean(a) for a in aliases if clean(a)))[:40]
    if not aliases:
        raise ValueError("Missing title")
    english = next((clean(a) for a in value.get("english", []) if clean(a)), None)
    date = str(value.get("aired_on") or "")
    image = (value.get("image") or {}).get("original", "")
    poster = (
        ORIGIN + image
        if re.fullmatch(r"/system/animes/original/\d+\.(?:jpg|png|webp)(?:\?\d+)?", image)
        else None
    )
    try:
        rating = float(value.get("score", 0))
    except ValueError, TypeError:
        rating = 0
    return {
        "id": value["id"],
        "name": english or aliases[0],
        "aliases": aliases,
        "russian": clean(value.get("russian")),
        "romaji": clean(value.get("name")),
        "year": int(date[:4]) if re.match(r"^(19|20)\d{2}-", date) else None,
        "format": FORMATS.get(str(value.get("kind"))),
        "poster": poster,
        "rating": rating if 0 < rating <= 10 else None,
        "total_episodes": value.get("episodes")
        if type(value.get("episodes")) is int and 0 < value["episodes"] < 100000
        else None,
        "airing_status": {"released": "completed", "ongoing": "ongoing", "anons": "upcoming"}.get(
            str(value.get("status"))
        ),
        "genres": [
            clean(g.get("name")) for g in value.get("genres", [])[:20] if isinstance(g, dict)
        ],
        "next_episode_at": value.get("next_episode_at")
        if isinstance(value.get("next_episode_at"), str) and len(value["next_episode_at"]) < 40
        else None,
        "detailed": "english" in value,
        "attribution": f"Shikimori · https://shikimori.io/animes/{value['id']}",
    }


async def run(db: Database, settings: Settings, operation: str, value: Any) -> dict[str, Any]:
    if not settings.anime_catalogue_enabled:
        raise ProviderError("catalogue_disabled")
    async with db.sessions.begin() as session:
        await lock_key(session, "anime-metadata-budget")
        now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
        budget = await session.get(ProviderBudget, "metadata.shikimori")
        start = max(now, budget.next_allowed_at) if budget else now
        delay = (start - now).total_seconds()
        if delay > 8:
            raise ProviderError("provider_cooldown")
        if budget is None:
            budget = ProviderBudget(provider="metadata.shikimori")
            session.add(budget)
        budget.next_allowed_at = start + timedelta(seconds=2)
    await asyncio.sleep(delay)
    network = settings.model_copy(
        update={
            "provider_origins": [ORIGIN],
            "provider_timeout_seconds": 8,
            "provider_max_bytes": 524288,
        }
    )
    if operation == "search":
        if not isinstance(value, str) or not 2 <= len(value) <= 160:
            raise ValueError("Invalid query")
        path = "/api/animes?" + urlencode({"search": value, "limit": 30})
    elif operation == "detail" and type(value) is int and 0 < value < 2147483647:
        path = f"/api/animes/{value}"
    else:
        raise ValueError("Invalid operation")
    try:
        response = fetch(ORIGIN + path, network, None, None, allow_chunked=True)
        raw = json.loads(response.body or b"")
        if operation == "search":
            if not isinstance(raw, list) or len(raw) > 30:
                raise ValueError("Invalid results")
            return {"items": [normalize(item) for item in raw]}
        return {"items": [normalize(raw)]}
    except ProviderError as error:
        async with db.sessions.begin() as session:
            await lock_key(session, "anime-metadata-budget")
            budget = await session.get(ProviderBudget, "metadata.shikimori")
            assert budget
            budget.next_allowed_at = max(
                budget.next_allowed_at,
                now + timedelta(seconds=max(5, min(86400, error.retry_after))),
            )
        raise


async def request(settings: Settings, operation: str, value: Any) -> dict[str, Any]:
    data = settings.model_dump(mode="json")
    data["database_url"] = settings.database_url.get_secret_value()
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
        raw, _ = await asyncio.wait_for(
            child.communicate(
                json.dumps({"settings": data, "operation": operation, "value": value}).encode()
            ),
            20,
        )
        if child.returncode or len(raw) > 524288:
            raise ValueError("Unavailable")
        return dict(json.loads(raw))
    except ValueError, TypeError, TimeoutError:
        raise AppError(
            503, "catalogue_unavailable", "The anime catalogue is temporarily unavailable."
        ) from None
    finally:
        if child.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                child.kill()
        await child.wait()


async def main() -> int:
    db = None
    try:
        data = json.loads(sys.stdin.buffer.read(65537))
        settings = Settings(**data["settings"])
        db = Database(settings)
        print(json.dumps(await run(db, settings, data["operation"], data["value"])))
        return 0
    except Exception:
        return 1
    finally:
        if db:
            await db.close()


if __name__ == "__main__":
    parent_death(int(sys.argv[1]))
    raise SystemExit(asyncio.run(main()))
