"""Private, bounded search artwork cache with isolated pinned network requests."""

import asyncio
import contextlib
import json
import os
import re
import sys
from collections import OrderedDict
from time import monotonic
from typing import Any
from urllib.parse import urlsplit

from media_platform.anime_sites import poster_url
from media_platform.child_exec import parent_death
from media_platform.config import Settings
from media_platform.errors import AppError
from media_platform.provider_http import ProviderError, fetch, image_media_type

MAX_BYTES = 1024 * 1024
CACHE_BYTES = 32 * 1024 * 1024
CACHE_ENTRIES = 256
MAX_PENDING = 64


def artwork_url(provider: str, value: Any) -> str | None:
    if provider == "shikimori":
        return (
            value
            if isinstance(value, str)
            and re.fullmatch(
                r"https://shikimori\.io/system/animes/original/\d+\.(?:jpg|png|webp)(?:\?\d+)?",
                value,
            )
            else None
        )
    return poster_url(provider, value)


async def fetch_image(settings: Settings, provider: str, url: str) -> bytes:
    # No database credentials, provider credentials or source URLs in argv/logs.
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
        async with asyncio.timeout(15):
            assert child.stdin and child.stdout
            child.stdin.write(
                json.dumps(
                    {
                        "provider": provider,
                        "url": url,
                        "settings": {
                            "anime_sites": settings.anime_sites,
                            "anime_catalogue_enabled": settings.anime_catalogue_enabled,
                            "provider_origins": settings.provider_origins
                            + (
                                ["https://shikimori.io"]
                                if settings.anime_catalogue_enabled
                                else []
                            ),
                            "provider_timeout_seconds": min(settings.provider_timeout_seconds, 8),
                            "provider_max_bytes": min(settings.provider_max_bytes, MAX_BYTES),
                        },
                    }
                ).encode()
            )
            await child.stdin.drain()
            child.stdin.close()
            raw = bytearray()
            while chunk := await child.stdout.read(min(65536, MAX_BYTES + 1 - len(raw))):
                raw.extend(chunk)
                if len(raw) > MAX_BYTES:
                    raise ValueError
            await child.wait()
            if child.returncode or not raw:
                raise ValueError
            result = bytes(raw)
            image_media_type(result)
            return result
    finally:
        if child.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                child.kill()
        await child.wait()


class Artwork:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.cache: OrderedDict[str, tuple[float, bytes | None]] = OrderedDict()
        self.cache_bytes = 0
        self.slots = asyncio.Semaphore(6)
        self.origin_slots: dict[str, asyncio.Semaphore] = {}
        self.pending: dict[str, asyncio.Task[bytes | None]] = {}
        self.closing = False

    def remove(self, url: str) -> None:
        _, body = self.cache.pop(url)
        self.cache_bytes -= len(body) if body else 0

    def cached(self, url: str) -> tuple[bool, bytes | None]:
        value = self.cache.get(url)
        if value is not None:
            if value[0] > monotonic():
                self.cache.move_to_end(url)
                return True, value[1]
            self.remove(url)
        return False, None

    def remember(self, url: str, body: bytes | None) -> None:
        for old in list(self.cache):
            if self.cache[old][0] <= monotonic() or old == url:
                self.remove(old)
        self.cache[url] = (monotonic() + (21600 if body else 60), body)
        self.cache_bytes += len(body) if body else 0
        while len(self.cache) > CACHE_ENTRIES or self.cache_bytes > CACHE_BYTES:
            self.remove(next(iter(self.cache)))

    async def download(self, provider: str, url: str) -> bytes | None:
        origin = urlsplit(url).netloc
        limit = self.origin_slots.setdefault(origin, asyncio.Semaphore(4))
        try:
            # Artwork has its own bounded concurrency; metadata API pacing is unchanged.
            async with limit, self.slots:
                try:
                    body = await fetch_image(self.settings, provider, url)
                except OSError, ValueError, TimeoutError, ProviderError:
                    body = None
                self.remember(url, body)
                return body
        finally:
            self.pending.pop(url, None)

    async def image(self, provider: str, url: str) -> bytes | None:
        hit, body = self.cached(url)
        if hit:
            return body
        if self.closing:
            return None
        task = self.pending.get(url)
        if task is None:
            if len(self.pending) >= MAX_PENDING:
                return None
            task = asyncio.create_task(self.download(provider, url))
            self.pending[url] = task
        # Navigating away must not cancel a shared fetch for another card/request.
        return await asyncio.shield(task)

    async def close(self) -> None:
        self.closing = True
        tasks = list(self.pending.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.pending.clear()

    def sources(self, entries: list[dict[str, Any]]) -> list[tuple[str, str]]:
        sources = []
        for entry in entries:
            provider = entry["provider"]
            url = poster_url(provider, entry.get("poster"))
            if (
                provider in self.settings.anime_sites
                and url
                and "https://" + urlsplit(url).netloc in self.settings.provider_origins
                and (provider, url) not in sources
            ):
                sources.append((provider, url))
        return sources[:3]

    async def get(self, entries: list[dict[str, Any]]) -> bytes:
        sources = self.sources(entries)
        # Serve a cached group member immediately, even while this provider is busy.
        for _, url in sources:
            _, body = self.cached(url)
            if body:
                return body
        for provider, url in sources:
            body = await self.image(provider, url)
            if body:
                return body
        raise AppError(404, "poster_unavailable", "No poster is available for this result.")


def main() -> int:
    try:
        value = json.loads(sys.stdin.buffer.read(65537))
        settings = Settings(**value["settings"])
        provider = value["provider"]
        url = artwork_url(provider, value["url"])
        allowed = (
            settings.anime_catalogue_enabled
            if provider == "shikimori"
            else provider in settings.anime_sites
        )
        if not allowed or not url:
            return 1
        result = fetch(url, settings, None, None, image=True, allow_chunked=True)
        if result.body is None:
            return 1
        sys.stdout.buffer.write(result.body)
        return 0
    except Exception:
        return 1


if __name__ == "__main__":
    parent_death(int(sys.argv[1]))
    raise SystemExit(main())
