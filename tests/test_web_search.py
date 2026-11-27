"""Unified catalogue search uses transient metadata and current profile/identity state."""

import asyncio
from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select
from test_web import media as media
from test_web import media_format as media_format
from test_web import playable as playable
from test_web import server as server
from test_web import setup as setup

from media_platform.catalogue_schemas import MappingSet, TitleCreate
from media_platform.discovery import search_results
from media_platform.errors import AppError
from media_platform.models import AuthSession, LibraryAsset, TitlePreference, Transfer
from media_platform.web_search import WebSearch


async def mapped(s, release_id):
    record = await s.cat.ingest(
        s.observation.model_copy(update={"provider": "aniliberty", "source_id": str(release_id)}),
        None,
    )
    await s.cat.set_mapping(
        record.id,
        MappingSet(
            state="confirmed",
            title_id=s.title.id,
            part_id=s.part.id,
            observation_revision=1,
            version=0,
            reason="Reviewed generated search fixture",
        ),
        None,
    )
    return record


async def test_unified_search_pages_deduplicates_and_keeps_live_library_flags(
    playable, client, db, monkeypatch
):
    s = playable.s
    await mapped(s, 42)
    await mapped(s, 44)
    calls = []

    async def remote(*args):
        calls.append(args[1])
        return search_results(
            [
                {"id": 42, "name": {"main": "Different spelling"}, "year": 2020},
                {"id": 43, "name": {"main": s.title.name}, "year": 2024},
                {"id": 44, "name": {"main": "Another release of the same title"}},
                {"id": 45, "name": {"main": "A new story"}, "year": 2025},
            ]
        )

    monkeypatch.setattr("media_platform.discovery.discover", remote)
    root = f"/api/v1/web/profiles/{s.profile}/titles"
    params = {"q": "Different spelling", "include_sources": True, "limit": 1}
    pages = []
    for offset in range(3):
        response = await client.get(root, params={**params, "offset": offset}, headers=s.headers)
        assert response.status_code == 200, response.text
        page = response.json()
        assert page["total"] == 3 and page["online"]["state"] == "ready"
        pages.extend(page["items"])
    assert len({row["id"] for row in pages}) == 3
    assert pages[0]["name"] == "A new story"
    known = next(row for row in pages if row["id"] == str(s.title.id))
    assert known["downloaded"] == 1 and known["source_release_id"] is None
    homonym = next(row for row in pages if row["source_release_id"] == 43)
    assert homonym["downloaded"] == 0 and homonym["watched"] is False
    assert homonym["id"] == "aniliberty:43"
    # Filters apply to the combined identity set, including alternative spellings.
    filtered = await client.get(root, params={**params, "status": "downloaded"}, headers=s.headers)
    assert filtered.json()["total"] == 1
    assert filtered.json()["items"][0]["id"] == str(s.title.id)
    years = await client.get(
        root, params={**params, "sort": "year", "limit": 10}, headers=s.headers
    )
    assert [row["year"] for row in years.json()["items"]] == [2025, 2024, None]
    async with db.sessions.begin() as session:
        asset = await session.scalar(select(LibraryAsset))
        asset.integrity_state = "missing"
        session.add(
            TitlePreference(profile_id=s.profile, title_id=s.title.id, watched=True, saved=True)
        )
    watched = await client.get(root, params={**params, "status": "watched"}, headers=s.headers)
    assert watched.json()["total"] == 1
    assert watched.json()["items"][0]["downloaded"] == 0
    assert watched.json()["items"][0]["watched"] is True
    empty = await client.get(root, params={**params, "status": "downloaded"}, headers=s.headers)
    assert empty.json()["total"] == 0
    assert calls == ["Different spelling"]
    # The same public metadata must not borrow another profile's file ownership.
    other = (
        await client.post("/api/v1/profiles", headers=s.headers, json={"name": "Other"})
    ).json()
    other_page = await client.get(
        f"/api/v1/web/profiles/{other['id']}/titles",
        params={**params, "limit": 10},
        headers=s.headers,
    )
    assert all(row["downloaded"] == 0 and not row["watched"] for row in other_page.json()["items"])
    async with db.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(Transfer)) == 1


async def test_cached_search_rechecks_identity_and_merges_local_matches(setup, client, monkeypatch):
    s = setup
    record = await mapped(s, 42)
    local = await s.cat.create_title(
        TitleCreate(name="Fixture local story", kind="anime", format="series"),
        None,
    )
    calls = []

    async def remote(*args):
        calls.append(1)
        return search_results([{"id": 42, "name": {"main": "Fixture remote story"}}])

    monkeypatch.setattr("media_platform.discovery.discover", remote)
    root = f"/api/v1/web/profiles/{s.profile}/titles"
    params = {"q": "Fixture", "include_sources": True}
    before = (await client.get(root, params=params, headers=s.headers)).json()
    assert {row["id"] for row in before["items"]} == {str(s.title.id), str(local.id)}
    await s.cat.set_mapping(
        record.id,
        MappingSet(
            state="rejected", observation_revision=1, version=1, reason="Fixture review changed"
        ),
        None,
    )
    after = (await client.get(root, params=params, headers=s.headers)).json()
    assert {row["id"] for row in after["items"]} == {"aniliberty:42", str(local.id)}
    assert calls == [1]


@pytest.mark.parametrize(
    "code,state",
    [
        ("provider_cooldown", "unavailable"),
        ("provider_search_not_configured", "not_configured"),
    ],
)
async def test_search_failure_retains_local_matches(setup, client, monkeypatch, code, state):
    s = setup

    async def remote(*args):
        raise AppError(503, code, "Secret upstream error that must not be displayed")

    monkeypatch.setattr("media_platform.discovery.discover", remote)
    result = await client.get(
        f"/api/v1/web/profiles/{s.profile}/titles",
        params={"q": "Original", "include_sources": True},
        headers=s.headers,
    )
    assert result.status_code == 200
    assert result.json()["online"]["state"] == state
    assert result.json()["items"][0]["id"] == str(s.title.id)
    assert "Secret" not in result.text


async def test_search_authority_input_and_kind_boundaries(setup, client, app, monkeypatch):
    from test_api import account

    s = setup

    async def no_network(*args):
        raise AssertionError("This request must not access discovery")

    monkeypatch.setattr("media_platform.discovery.discover", no_network)
    root = f"/api/v1/web/profiles/{s.profile}/titles"
    for params in (
        {},
        {"q": "Original"},
        {"q": "", "include_sources": True},
        {"q": "Original", "kind": "movie", "include_sources": True},
        {"q": "O", "include_sources": True},
        {"q": "https://example.invalid/secret", "include_sources": True},
    ):
        response = await client.get(root, params=params, headers=s.headers)
        assert response.status_code == 200, response.text
    _, stranger = await account(app, client, "search-stranger", "member")
    params = {"q": "Original", "include_sources": True}
    assert (await client.get(root, params=params, headers=stranger)).status_code == 404
    await client.post(
        f"/api/v1/profiles/{s.profile}/members",
        headers=s.headers,
        json={"username": "search-stranger"},
    )
    shared = await client.get(root, params=params, headers=stranger)
    assert shared.status_code == 200 and shared.json()["online"]["state"] == "owner_only"


async def test_search_rechecks_session_after_network(setup, client, db, monkeypatch):
    s = setup

    async def revoke(*args):
        async with db.sessions.begin() as session:
            auth = await session.get(AuthSession, s.current.session_id)
            auth.revoked_at = datetime.now(UTC)
        return search_results([])

    monkeypatch.setattr("media_platform.discovery.discover", revoke)
    response = await client.get(
        f"/api/v1/web/profiles/{s.profile}/titles",
        params={"q": "Original", "include_sources": True},
        headers=s.headers,
    )
    assert response.status_code == 401


async def test_search_cache_coalesces_expires_and_bounds_metadata(settings, monkeypatch):
    import uuid

    now, calls = [0.0], []
    monkeypatch.setattr("media_platform.web_search.monotonic", lambda: now[0])

    async def remote(*args):
        calls.append(args[1])
        await asyncio.sleep(0)
        return search_results([{"id": 42, "name": {"main": "Original fixture"}}])

    monkeypatch.setattr("media_platform.discovery.discover", remote)
    search, profile, session = WebSearch(settings), uuid.uuid4(), uuid.uuid4()
    first, second = await asyncio.gather(
        search.search(profile, session, "Fixture"), search.search(profile, session, "Fixture")
    )
    first["results"][0]["title_id"] = "Never cache identity"
    assert "title_id" not in second["results"][0] and len(calls) == 1
    now[0] = 61
    await search.search(profile, session, "Fixture")
    assert len(calls) == 2
    for index in range(70):
        await search.search(profile, session, f"Fixture {index}")
    assert len(search.cache) == 64
