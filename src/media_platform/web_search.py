"""Bounded, transient search metadata; never identity or acquisition authority."""

import asyncio
import uuid
from collections import OrderedDict
from copy import deepcopy
from time import monotonic
from typing import Any

from media_platform.config import Settings
from media_platform.errors import AppError


class WebSearch:
    """Reuse a short search snapshot when paging/filtering the same browser query.

    Keep only sanitized discovery metadata, scoped to the login and profile. All
    identity links and library flags are recomputed by the caller on every read.
    The lock coalesces concurrent requests, including browser effect replays.
    Discovery still owns provider pacing, permission checks and child isolation.
    """

    def __init__(self, settings: Settings):
        self.settings = settings
        self.lock = asyncio.Lock()
        self.cache: OrderedDict[tuple[uuid.UUID, uuid.UUID, str], tuple[float, dict[str, Any]]] = (
            OrderedDict()
        )

    async def search(
        self, profile_id: uuid.UUID, session_id: uuid.UUID, query: str
    ) -> dict[str, Any]:
        from media_platform.discovery import discover

        key = (profile_id, session_id, query)
        async with self.lock:
            now = monotonic()
            for old in list(self.cache):
                if self.cache[old][0] <= now:
                    del self.cache[old]
            if key in self.cache:
                self.cache.move_to_end(key)
                return deepcopy(self.cache[key][1])
            try:
                result = await discover(self.settings, query)
                result["state"] = "ready"
                ttl = 60
            except AppError as error:
                if error.status != 503:
                    raise
                result = {
                    "results": [],
                    "truncated": False,
                    "state": "not_configured"
                    if error.code == "provider_search_not_configured"
                    else "unavailable",
                }
                ttl = 5
            self.cache[key] = (monotonic() + ttl, deepcopy(result))
            while len(self.cache) > 64:
                self.cache.popitem(last=False)
            return result
