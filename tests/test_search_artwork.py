import asyncio
import base64
from email.message import Message
from types import SimpleNamespace

import pytest
from test_api import PASSWORD, account

from media_platform.anime_sites import poster_url, search_page
from media_platform.config import Settings
from media_platform.errors import AppError
from media_platform.provider_http import ProviderError, fetch, image_media_type
from media_platform.search_artwork import Artwork

# Generated one-pixel PNG, not a publisher fixture.
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aX1sAAAAASUVORK5CYII="
)
URL = "https://animevost.org/uploads/posts/2026-11/fixture.png"
ENTRY = {"provider": "animevost", "poster": URL}


def test_posters_follow_exact_article_links_and_publisher_cards():
    rows = search_page(
        "animevost",
        """
        <img src="/uploads/posts/advert.jpg">
        <h2><a href="/tip/tv/1-alpha.html">Alpha</a></h2>
        <h2><a href="/tip/tv/2-beta.html">Beta</a></h2>
        <a href="/tip/tv/2-beta.html"><img src="/uploads/posts/beta.jpg?v2"></a>
        <a href="/tip/tv/1-alpha.html"><img src="/uploads/posts/alpha.jpg"></a>
    """,
    )
    assert [r["poster"] for r in rows] == [
        "https://animevost.org/uploads/posts/alpha.jpg",
        "https://animevost.org/uploads/posts/beta.jpg?v2",
    ]
    rows = search_page(
        "anidub",
        """
        <div class="search_post"><div class="poster lcol">
        <img src="https://static2.statics.life/tracker/poster/alpha.jpg"></div>
        <h2><a href="/anime_tv/1-alpha.html">Alpha</a></h2></div>
        <div class="search_post"><h2><a href="/anime_tv/2-beta.html">Beta</a></h2></div>
    """,
    )
    assert rows[0]["poster"].endswith("/alpha.jpg") and rows[1]["poster"] is None
    rows = search_page(
        "anistar",
        """<div class="news_header">
        <a href="/1-alpha.html">Alpha</a></div><img src="/uploads/posters/1/original.jpg">
        <p>Тип: TV</p><div class="news_header"><a href="/2-beta.html">Beta</a></div>
        <p>Тип: TV</p>""",
    )
    assert rows[0]["poster"] == "https://anistar.org/uploads/posters/1/original.jpg"
    assert rows[1]["poster"] is None


@pytest.mark.parametrize(
    "value",
    [
        "https://127.0.0.1/uploads/posts/a.jpg",
        "//attacker.invalid/uploads/posts/a.jpg",
        "https://animevost.org@attacker.invalid/uploads/posts/a.jpg",
        "https://animevost.org:444/uploads/posts/a.jpg",
        "/uploads/posts/../a.jpg",
        "/uploads/posts/%2e%2e/a.jpg",
        "/uploads/posts/a.svg",
        "/uploads/posts/a.jpg?token=private",
        "data:image/png;base64,abc",
        "http://animevost.org/uploads/posts/a.jpg",
        "/uploads/posts/a.jpg#fragment",
        "/uploads/posts/a.jpg\n",
        None,
    ],
)
def test_artwork_url_is_not_an_arbitrary_proxy(value):
    assert poster_url("animevost", value) is None


@pytest.mark.parametrize(
    "body,mime",
    [
        (PNG, "image/png"),
        (b"<svg/>", "image/svg+xml"),
        (b"<html>blocked</html>", "image/jpeg"),
        (PNG, "image/jpeg"),
    ],
)
def test_image_transport_rejects_active_content_and_mismatched_types(monkeypatch, body, mime):
    headers = Message()
    headers["Content-Length"] = str(len(body))
    headers["Content-Type"] = mime
    closed = []
    response = SimpleNamespace(
        status=200, headers=headers, getheader=headers.get, read=lambda size: body[:size]
    )
    connection = SimpleNamespace(close=lambda: closed.append(True))
    monkeypatch.setattr("media_platform.provider_http._connect", lambda *a: (connection, response))
    if body == PNG and mime == "image/png":
        assert fetch(URL, Settings(), None, None, image=True).body == PNG
    else:
        with pytest.raises(ProviderError):
            fetch(URL, Settings(), None, None, image=True)
    assert closed == [True]


async def test_artwork_cache_coalesces_failures_and_requires_enabled_origin(monkeypatch):
    settings = Settings(anime_sites=["animevost"], provider_origins=["https://animevost.org"])
    artwork = Artwork(settings)
    calls = []

    async def image(*args):
        calls.append(args)
        await asyncio.sleep(0)
        return PNG

    monkeypatch.setattr("media_platform.search_artwork.fetch_image", image)
    assert await asyncio.gather(artwork.get([ENTRY]), artwork.get([ENTRY])) == [PNG, PNG]
    assert len(calls) == 1
    settings.provider_origins = []
    with pytest.raises(AppError):
        await artwork.get([ENTRY])
    settings.provider_origins = ["https://animevost.org"]
    settings.anime_sites = []
    with pytest.raises(AppError):
        await artwork.get([ENTRY])
    settings.anime_sites = ["animevost"]
    artwork = Artwork(settings)

    async def unavailable(*args):
        calls.append(args)
        raise ValueError

    monkeypatch.setattr("media_platform.search_artwork.fetch_image", unavailable)
    for _ in range(2):
        with pytest.raises(AppError):
            await artwork.get([ENTRY])
    assert len(calls) == 2  # failed fetch is also cached


async def test_poster_endpoint_checks_owner_session_expiry_and_revocation(
    app, client, settings, monkeypatch
):
    settings.anime_sites = ["animevost"]
    settings.provider_origins = ["https://animevost.org"]
    _, headers = await account(app, client, "poster-owner", "member")
    profile = (
        await client.post("/api/v1/profiles", json={"name": "Posters"}, headers=headers)
    ).json()
    service = app.state.grouped_search

    async def liberty(*args):
        return {"state": "not_configured", "results": []}

    async def site(*args):
        return {
            "provider": "animevost",
            "state": "ready",
            "results": [
                {
                    **ENTRY,
                    "source_id": "1",
                    "titles": ["Generated Story"],
                    "format": "series",
                    "year": 2026,
                }
            ],
        }

    monkeypatch.setattr(service.search, "search", liberty)
    monkeypatch.setattr("media_platform.grouped_search.discover_site", site)
    search = await client.get(
        f"/api/v1/web/profiles/{profile['id']}/anime-search?q=Generated", headers=headers
    )
    assert search.status_code == 200, search.text
    card = search.json()["items"][0]
    snapshot = card["id"].split("/")[0]
    path = card["poster_url"]
    assert path.startswith("/api/v1/web/profiles/") and URL not in search.text
    calls = []

    async def image(*args):
        calls.append(args)
        return PNG

    monkeypatch.setattr("media_platform.search_artwork.fetch_image", image)
    assert (await client.get(path)).status_code == 401
    response = await client.get(path, headers=headers)
    assert response.status_code == 200 and response.content == PNG
    assert image_media_type(response.content) == response.headers["content-type"]
    assert "no-store" in response.headers["cache-control"]
    assert response.headers["x-content-type-options"] == "nosniff"
    login = await client.post(
        "/api/v1/auth/login", json={"username": "poster-owner", "password": PASSWORD}
    )
    second = {"Authorization": "Bearer " + login.json()["access_token"]}
    assert (await client.get(path, headers=second)).status_code == 409
    _, other = await account(app, client, "poster-other", "member")
    assert (await client.get(path, headers=other)).status_code == 404
    old = service.snapshots[snapshot]
    service.snapshots[snapshot] = (0, *old[1:])
    assert (await client.get(path, headers=headers)).status_code == 409
    service.snapshots[snapshot] = old
    await client.post("/api/v1/auth/logout", headers=headers)
    assert (await client.get(path, headers=headers)).status_code == 401
    assert len(calls) == 1


async def test_cached_poster_does_not_wait_for_busy_provider(monkeypatch):
    settings = Settings(anime_sites=["animevost"], provider_origins=["https://animevost.org"])
    artwork = Artwork(settings)
    artwork.remember(URL, PNG)
    started, release = asyncio.Event(), asyncio.Event()

    async def image(*args):
        started.set()
        await release.wait()
        return PNG

    monkeypatch.setattr("media_platform.search_artwork.fetch_image", image)
    other = {**ENTRY, "poster": URL.replace("fixture", "other")}
    waiting = asyncio.create_task(artwork.get([other]))
    await started.wait()
    try:
        # Even a cached alternative wins over the first member's slow network fetch.
        assert await asyncio.wait_for(artwork.get([other, ENTRY]), 0.2) == PNG
    finally:
        release.set()
        await waiting
        await artwork.close()


async def test_parallel_posters_are_bounded_and_shutdown_reaps_pending_work(monkeypatch):
    settings = Settings(
        anime_sites=["animevost", "anistar"],
        provider_origins=[
            "https://animevost.org",
            "https://anistar.org",
        ],
    )
    artwork = Artwork(settings)
    active = {"animevost": 0, "anistar": 0}
    maximum = {"total": 0, "animevost": 0, "anistar": 0}
    full, release = asyncio.Event(), asyncio.Event()

    async def image(settings, provider, url):
        active[provider] += 1
        maximum[provider] = max(maximum[provider], active[provider])
        maximum["total"] = max(maximum["total"], sum(active.values()))
        if sum(active.values()) == 6:
            full.set()
        try:
            await release.wait()
            return PNG
        finally:
            active[provider] -= 1

    monkeypatch.setattr("media_platform.search_artwork.fetch_image", image)
    tasks = [
        asyncio.create_task(
            artwork.get(
                [
                    {
                        "provider": provider,
                        "poster": f"https://{provider}.org/uploads/posts/{i}.png",
                    }
                ]
            )
        )
        for provider in active
        for i in range(8)
    ]
    try:
        await asyncio.wait_for(full.wait(), 2)
        assert maximum["total"] == 6
        assert max(maximum["animevost"], maximum["anistar"]) <= 4
    finally:
        await artwork.close()
        await asyncio.gather(*tasks, return_exceptions=True)
    assert not artwork.pending and sum(active.values()) == 0


async def test_cancelled_image_waiter_keeps_shared_fetch_alive(monkeypatch):
    settings = Settings(anime_sites=["animevost"], provider_origins=["https://animevost.org"])
    artwork = Artwork(settings)
    started, release = asyncio.Event(), asyncio.Event()
    calls = []

    async def image(*args):
        calls.append(args)
        started.set()
        await release.wait()
        return PNG

    monkeypatch.setattr("media_platform.search_artwork.fetch_image", image)
    first = asyncio.create_task(artwork.get([ENTRY]))
    await started.wait()
    second = asyncio.create_task(artwork.get([ENTRY]))
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    release.set()
    assert await second == PNG
    assert len(calls) == 1 and not artwork.pending


def test_poster_cache_limits_bytes_entries_expiry_and_lru(monkeypatch):
    monkeypatch.setattr("media_platform.search_artwork.CACHE_BYTES", len(PNG) * 2)
    monkeypatch.setattr("media_platform.search_artwork.CACHE_ENTRIES", 3)
    artwork = Artwork(Settings())
    artwork.remember("one", PNG)
    artwork.remember("two", PNG)
    assert artwork.cached("one") == (True, PNG)
    artwork.remember("three", PNG)
    assert artwork.cached("two") == (False, None)
    assert artwork.cache_bytes == len(PNG) * 2
    artwork.remember("one", None)
    assert artwork.cache_bytes == len(PNG)
    artwork.remember("four", None)
    artwork.remember("five", None)
    assert len(artwork.cache) == 3 and artwork.cache_bytes == 0
    artwork.cache["five"] = (0, None)
    assert artwork.cached("five") == (False, None)
