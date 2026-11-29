"""Public metadata fixtures only; no live providers, model calls or acquisition."""

import asyncio
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select
from test_api import account
from test_planning import setup as setup
from test_web_search import mapped

from media_platform.anime_discovery import Discovery, key, matches
from media_platform.anime_metadata import normalize
from media_platform.errors import AppError
from media_platform.models import AnimeStrategy, CatalogueTitle, DownloadPlan
from media_platform.search_artwork import artwork_url


def fixture_document(number=123):
    return normalize(
        {
            "id": number,
            "name": "Fixture no Tabi",
            "russian": "Вымышленное путешествие",
            "english": ["Fixture Journey"],
            "synonyms": ["The Fixture Journey"],
            "kind": "tv",
            "aired_on": "2026-01-02",
            "episodes": 12,
            "status": "ongoing",
            "score": "8.1",
        }
    )


@pytest.fixture
async def discovery(app, client, settings, monkeypatch):
    user, headers = await account(app, client)
    result = await client.post(
        "/api/v1/profiles", headers=headers, json={"name": "Discovery fixture"}
    )
    assert result.status_code == 201, result.text
    profile = uuid.UUID(result.json()["id"])
    settings.anime_catalogue_enabled = True
    settings.anime_sites = ["anidub", "anistar"]
    calls = []

    async def metadata(settings, operation, value):
        calls.append((operation, value))
        return {"items": [fixture_document()]}

    async def forbidden(*args, **kwargs):
        raise AssertionError("Search must never call acquisition providers or Gemini")

    monkeypatch.setattr("media_platform.anime_metadata.request", metadata)
    monkeypatch.setattr("media_platform.site_discovery.discover_site", forbidden)
    monkeypatch.setattr("media_platform.discovery.discover", forbidden)
    monkeypatch.setattr("media_platform.search_grouping.group_results", forbidden)
    return SimpleNamespace(
        app=app,
        client=client,
        settings=settings,
        headers=headers,
        profile=profile,
        user=user,
        service=app.state.anime_discovery,
        calls=calls,
        path=f"/api/v1/web/profiles/{profile}/anime-discovery",
    )


async def drain(service):
    if service.pending:
        await asyncio.gather(*list(service.pending.values()))


async def test_cold_search_returns_before_network_and_persists_aliases(discovery, monkeypatch):
    d = discovery
    release = asyncio.Event()

    async def slow(*args):
        await release.wait()
        return {"items": [fixture_document()]}

    monkeypatch.setattr("media_platform.anime_metadata.request", slow)
    first = await asyncio.wait_for(
        d.client.get(d.path, params={"q": "Fixture Journey"}, headers=d.headers), 1
    )
    assert first.status_code == 200, first.text
    assert first.json()["online"]["state"] == "checking"
    assert first.json()["items"] == []
    release.set()
    await drain(d.service)
    second = await d.client.get(d.path, params={"q": "Fixture Journey"}, headers=d.headers)
    assert second.json()["items"][0]["name"] == "Fixture Journey"
    restarted = Discovery(d.app.state.grouped_search)
    try:
        cached = await restarted.search("Fixture Journey")
        assert cached["state"] == "ready" and cached["items"][0]["id"] == 123
        assert not restarted.pending
    finally:
        await restarted.close()
    for query in ["Вымышленное путешествие", "Fixture no Tabi", "Fixtur Journey"]:
        response = await d.client.get(d.path, params={"q": query}, headers=d.headers)
        assert response.json()["items"][0]["name"] == "Fixture Journey", response.text
    await drain(d.service)
    async with d.service.db.sessions() as session:
        for model in (AnimeStrategy, DownloadPlan, CatalogueTitle):
            assert await session.scalar(select(func.count()).select_from(model)) == 0


async def test_queries_coalesce_without_serializing_unrelated_search(discovery, monkeypatch):
    d = discovery
    gate = asyncio.Event()
    calls = []

    async def metadata(settings, operation, value):
        calls.append(value)
        if value == "Slow title":
            await gate.wait()
        return {"items": [fixture_document()]}

    monkeypatch.setattr("media_platform.anime_metadata.request", metadata)
    await asyncio.gather(d.service.search("Slow title"), d.service.search("Slow title"))
    await d.service.search("Quick title")
    quick_key = key("query", "quick title")
    for _ in range(100):
        cached, fresh = await d.service.cached(quick_key)
        if fresh:
            break
        await asyncio.sleep(0.01)
    assert fresh and cached["state"] == "ready"
    assert calls.count("Slow title") == 1 and not gate.is_set()
    gate.set()
    await drain(d.service)


async def test_outage_preserves_cached_results(discovery, monkeypatch):
    d = discovery
    await d.service.store([fixture_document()])

    async def unavailable(*args):
        raise AppError(503, "catalogue_unavailable", "Unavailable")

    monkeypatch.setattr("media_platform.anime_metadata.request", unavailable)
    await d.service.search("Fixture")
    await drain(d.service)
    result = await d.service.search("Fixture")
    assert result["state"] == "unavailable" and len(result["items"]) == 1


async def test_provider_checks_finish_independently_and_selection_is_read_only(
    discovery, monkeypatch
):
    d = discovery
    await d.service.store([fixture_document()])
    gate = asyncio.Event()
    seen = []

    async def site(settings, provider, action):
        seen.append((provider, action["query"]))
        if provider == "anistar":
            await gate.wait()
            raise AppError(503, "provider_unavailable", "Unavailable")
        return {
            "results": [
                {
                    "provider": provider,
                    "source_id": "41",
                    "titles": ["Вымышленное путешествие"],
                    "format": "series",
                    "year": 2026,
                }
            ]
        }

    async def preview(*args):
        return {"episodes": [{"number": 1}], "voice_attested": True}

    monkeypatch.setattr("media_platform.site_discovery.discover_site", site)
    monkeypatch.setattr(d.service.grouped, "preview", preview)
    first = await d.client.get(d.path + "/123", headers=d.headers)
    assert first.status_code == 200, first.text
    assert first.json()["name"] == "Fixture Journey"
    for _ in range(100):
        cached, _ = await d.service.cached(key("provider", 123, "anidub"))
        if cached.get("entries"):
            break
        await asyncio.sleep(0.01)
    assert cached["state"] == "matched" and not gate.is_set()
    selected = await d.client.get(
        d.path + "/123/selection",
        params={"provider": "anidub", "source_id": "41"},
        headers=d.headers,
    )
    assert selected.status_code == 200, selected.text
    repeat = await d.client.get(
        d.path + "/123/selection",
        params={"provider": "anidub", "source_id": "41"},
        headers=d.headers,
    )
    assert selected.json() == repeat.json()
    assert ("anidub", "Вымышленное путешествие") in seen
    async with d.service.db.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(AnimeStrategy)) == 0
    gate.set()
    await drain(d.service)


async def test_preference_and_profile_isolation(discovery):
    d = discovery
    saved = await d.client.put(
        d.path + "/preference", headers=d.headers, json={"provider": "anidub"}
    )
    assert saved.status_code == 200, saved.text
    other, headers = await account(d.app, d.client, "another-user")
    result = await d.client.get(d.path, params={"q": "Fixture"}, headers=headers)
    assert result.status_code == 404
    result = await d.client.put(
        d.path + "/preference", headers=headers, json={"provider": "anistar"}
    )
    assert result.status_code == 404
    from media_platform.models import AnimeSearchPreference

    async with d.service.db.sessions() as session:
        preference = await session.get(AnimeSearchPreference, d.profile)
        assert preference.provider == "anidub"


def test_title_matching_preserves_edition_boundaries():
    document = fixture_document()
    entry = {"titles": ["Вымышленное путешествие"], "format": "series", "year": 2026}
    assert matches(document, entry)
    assert matches(document, {**entry, "titles": ["Вымышленное путешествие Season 1"]})
    assert not matches(document, {**entry, "titles": ["Вымышленное путешествие Season 2"]})
    assert not matches(document, {**entry, "format": "movie"})
    assert not matches(document, {**entry, "year": 1999})
    assert not matches(document, {**entry, "titles": ["Вымышленное путешествие: Продолжение"]})
    assert not matches(document, {**entry, "titles": ["Fixtur Journey"]})


def test_metadata_artwork_and_normalization_are_bounded():
    value = fixture_document()
    assert "Fixture Journey" in value["aliases"] and "Вымышленное путешествие" in value["aliases"]
    assert "synopsis" not in value
    assert artwork_url("shikimori", "https://shikimori.io/system/animes/original/123.jpg?123")
    for url in [
        "http://127.0.0.1/x",
        "https://shikimori.io.evil/x.jpg",
        "https://shikimori.io/api/animes/123",
        "https://shikimori.io/system/animes/original/../123.jpg",
    ]:
        assert artwork_url("shikimori", url) is None
    with pytest.raises(ValueError):
        normalize({"id": "../private", "name": "unsafe"})


async def test_current_confirmed_source_preserves_library_labels(setup, app, client, db):
    from media_platform.models import TitlePreference

    s = setup
    await mapped(s, 42)
    service = app.state.anime_discovery
    await service.store([fixture_document()])
    await service.put(key("query", "fixture journey"), {"state": "ready", "ids": [123]}, 3600)
    await service.put(
        key("provider", 123, "aniliberty"),
        {"entries": [{"provider": "aniliberty", "source_id": "42", "titles": ["Fixture no Tabi"]}]},
        3600,
    )
    async with db.sessions.begin() as session:
        session.add(
            TitlePreference(profile_id=s.profile, title_id=s.title.id, saved=True, watched=True)
        )
    response = await client.get(
        f"/api/v1/web/profiles/{s.profile}/anime-discovery",
        params={"q": "Fixture Journey"},
        headers=s.headers,
    )
    assert response.status_code == 200, response.text
    result = response.json()
    assert len(result["items"]) == 1
    assert result["items"][0]["id"] == str(s.title.id)
    assert result["items"][0]["saved"] and result["items"][0]["watched"]
    filtered = await client.get(
        f"/api/v1/web/profiles/{s.profile}/anime-discovery",
        params={"q": "Fixture Journey", "status": "saved"},
        headers=s.headers,
    )
    assert filtered.status_code == 200 and filtered.json()["total"] == 1
