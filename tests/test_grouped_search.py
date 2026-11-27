import base64
import uuid

from sqlalchemy import select
from test_torrents import metainfo
from test_web import (
    media as media,
)
from test_web import (
    media_format as media_format,
)
from test_web import (
    playable as playable,
)
from test_web import (
    server as server,
)
from test_web import (
    setup as setup,
)
from test_web_search import mapped

from media_platform.anime_sites import torrent_files
from media_platform.errors import AppError
from media_platform.models import DownloadPlan, MetadataSnapshot, ReleaseCandidate, Transfer, User
from media_platform.planning_schemas import PolicyRules, PolicySet


async def test_grouped_search_preserves_mapped_alternate_name_and_seasons(
    playable, app, client, db, settings, monkeypatch
):
    s = playable.s
    await mapped(s, 42)
    settings.anime_sites = ["anidub", "anistar", "animevost"]

    async def liberty(*args):
        return {
            "results": [
                {
                    "release_id": 42,
                    "titles": ["Alternate known spelling"],
                    "year": None,
                    "format": "series",
                }
            ],
            "state": "ready",
            "truncated": False,
        }

    async def site(settings, provider, action):
        if provider == "anistar":
            raise AppError(503, "provider_unavailable", "Unavailable")
        return {
            "provider": provider,
            "state": "ready",
            "results": [
                {
                    "provider": provider,
                    "source_id": "123",
                    "titles": [
                        "Generated Journey Season 1"
                        if provider == "anidub"
                        else "Generated Journey Season 2"
                    ],
                    "format": "series",
                    "year": 2020 if provider == "anidub" else 2022,
                }
            ],
        }

    monkeypatch.setattr(app.state.grouped_search.search, "search", liberty)
    monkeypatch.setattr("media_platform.grouped_search.discover_site", site)
    path = f"/api/v1/web/profiles/{s.profile}/anime-search"
    response = await client.get(path, params={"q": "Alternate known spelling"}, headers=s.headers)
    assert response.status_code == 200, response.text
    page = response.json()
    assert page["total"] == 2 and page["online"]["state"] == "unavailable"
    known = next(t for t in page["items"] if t["downloaded"])
    assert known["downloaded"] == 1
    journey = next(t for t in page["items"] if t["name"] == "Generated Journey")
    assert journey["seasons"] == 2 and journey["providers"] == ["AniDUB", "Animevost"]
    filtered = await client.get(
        path, params={"q": "Alternate known spelling", "status": "downloaded"}, headers=s.headers
    )
    assert filtered.json()["total"] == 1
    snapshot, group = journey["id"].split("/")
    details = await client.get(
        f"/api/v1/web/profiles/{s.profile}/anime-groups/{snapshot}/{group}", headers=s.headers
    )
    assert [s["label"] for s in details.json()["seasons"]] == ["Season 1", "Season 2"]
    app.state.grouped_search.snapshots.clear()
    assert (
        await client.get(
            f"/api/v1/web/profiles/{s.profile}/anime-groups/{snapshot}/{group}", headers=s.headers
        )
    ).status_code == 409


async def test_site_review_confirm_is_explicit_idempotent_and_keeps_private_resources(
    playable, app, client, db, settings, monkeypatch
):
    s = playable.s
    async with db.sessions.begin() as session:
        user = await session.get(User, s.current.user.id)
        user.role = "admin"
    settings.anime_sites = ["animevost"]
    settings.torrent_enabled = settings.torrent_https_seed_enabled = True
    settings.download_origins = ["https://fixture.example"]
    await s.p.set_policy(
        s.profile,
        "anime",
        PolicySet(
            version=0,
            rules=PolicyRules(
                audio_mode="any_voice",
                protocols=["torrent"],
                allow_deferred_probe=True,
                hdr="allow",
            ),
        ),
        s.current,
    )
    service = app.state.grouped_search
    entry = {
        "provider": "animevost",
        "source_id": "123",
        "titles": ["Generated site series"],
        "format": "series",
        "year": 2026,
    }
    snapshot = service.save(s.profile, s.current, [entry], [[0]])
    encoded = metainfo([("fixture.s01e01.mp4", b"generated fixture only")])
    preview = {
        **torrent_files(base64.b64decode(encoded)),
        "provider": "animevost",
        "source_id": "123",
        "episodes": [
            {"source_episode_id": "987", "number": 1},
            {"source_episode_id": "988", "number": 2},
        ],
        "voice_attested": True,
        "metainfo_base64": encoded,
        "https_seed": "https://fixture.example/video?secret=must-not-enter-sql",
    }

    async def fetch(*args):
        return preview

    monkeypatch.setattr(service, "preview", fetch)
    prefix = f"/api/v1/web/profiles/{s.profile}"
    selection = {
        "snapshot": snapshot,
        "group": 0,
        "entry": 0,
        "torrent_id": "987",
        "file_index": 0,
        "episode": 1,
        "source_episode_id": "987",
        "format": "series",
        "season": 1,
        "permission_reason": "Generated isolated fixture permission",
        "trust_publisher_voice": True,
    }
    response = await client.post(prefix + "/site-review", json=selection, headers=s.headers)
    assert response.status_code == 200, response.text
    receipt = response.json()["review_id"]
    async with db.sessions() as session:
        row = await session.get(MetadataSnapshot, uuid.UUID(receipt))
        assert "must-not-enter-sql" not in str(row.document)
        assert not await session.scalar(
            select(ReleaseCandidate.id).where(ReleaseCandidate.release_id == "torrent-987-file-0")
        )
    confirmed = await client.post(
        prefix + "/site-confirm", json={"review_id": receipt}, headers=s.headers
    )
    assert confirmed.status_code == 200, confirmed.text
    assert (
        await client.post(prefix + "/site-confirm", json={"review_id": receipt}, headers=s.headers)
    ).json() == confirmed.json()
    episode = confirmed.json()["episode_id"]
    options = await client.get(
        f"/api/v1/acquisition/profiles/{s.profile}/episodes/{episode}/options", headers=s.headers
    )
    assert options.status_code == 200, options.text
    assert options.json()["candidates"][0]["eligible"], options.text
    async with db.sessions() as session:
        assert not await session.scalar(
            select(Transfer.id)
            .join(DownloadPlan, Transfer.plan_id == DownloadPlan.id)
            .where(DownloadPlan.episode_id == uuid.UUID(episode))
        )
        candidate = await session.get(ReleaseCandidate, uuid.UUID(confirmed.json()["candidate_id"]))
        version = candidate.version
    # Reopening the same exact selection must not invalidate an accepted candidate.
    repeat = await client.post(
        prefix + "/site-review",
        json={**selection, "title_id": confirmed.json()["title_id"]},
        headers=s.headers,
    )
    assert repeat.status_code == 200, repeat.text
    again = await client.post(
        prefix + "/site-confirm", json={"review_id": repeat.json()["review_id"]}, headers=s.headers
    )
    assert again.status_code == 200, again.text
    assert again.json()["candidate_id"] == confirmed.json()["candidate_id"]
    async with db.sessions() as session:
        assert (
            await session.get(ReleaseCandidate, uuid.UUID(confirmed.json()["candidate_id"]))
        ).version == version
    acquisition = f"/api/v1/acquisition/profiles/{s.profile}"
    selected = await client.post(
        acquisition + "/selections",
        json={"episode_id": episode, "candidate_id": confirmed.json()["candidate_id"]},
        headers={**s.headers, "Idempotency-Key": str(uuid.uuid4())},
    )
    assert selected.status_code == 201, selected.text
    plan = selected.json()["plan"]
    challenge = await client.post(
        acquisition + f"/plans/{plan['id']}/challenge",
        json={"version": plan["version"]},
        headers=s.headers,
    )
    assert challenge.status_code == 200, challenge.text
    accepted = await client.post(
        acquisition + f"/plans/{plan['id']}/confirm",
        json={"version": challenge.json()["version"], "token": challenge.json()["token"]},
        headers=s.headers,
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["state"] == "queued"
    second_media = metainfo([("fixture.s01e02.mp4", b"second generated fixture only")])
    preview.update(
        **torrent_files(base64.b64decode(second_media)),
        metainfo_base64=second_media,
    )
    second = await client.post(
        prefix + "/site-review",
        headers=s.headers,
        json={
            **selection,
            "title_id": confirmed.json()["title_id"],
            "episode": 2,
            "torrent_id": "988",
            "source_episode_id": "988",
        },
    )
    assert second.status_code == 200, second.text
    result = await client.post(
        prefix + "/site-confirm",
        json={"review_id": second.json()["review_id"]},
        headers=s.headers,
    )
    assert result.status_code == 200, result.text
    # Reviewing another published episode must leave the accepted first plan current.
    async with db.sessions.begin() as session:
        profile = await s.p.profile(session, s.profile, s.current, owner=True)
        first_plan = await session.get(DownloadPlan, uuid.UUID(plan["id"]), with_for_update=True)
        await app.state.downloads.check_plan(session, first_plan, profile, accepted=True)


async def test_invalid_group_search_is_bounded_and_does_not_call_providers(
    playable, app, client, monkeypatch
):
    async def forbidden(*args):
        raise AssertionError("Must not contact provider")

    monkeypatch.setattr(app.state.grouped_search, "remote", forbidden)
    response = await client.get(
        f"/api/v1/web/profiles/{playable.s.profile}/anime-search",
        params={"q": "https://example.invalid"},
        headers=playable.s.headers,
    )
    assert response.status_code == 422
    local = await client.get(
        f"/api/v1/web/profiles/{playable.s.profile}/anime-search",
        params={"q": "Generated", "kind": "movie"},
        headers=playable.s.headers,
    )
    assert local.status_code == 200
    assert local.json()["online"]["state"] == "not_applicable"


async def test_first_cour_and_truncation_survive_episode_navigation(
    playable, app, client, monkeypatch
):
    s = playable.s
    service = app.state.grouped_search
    entry = {
        "provider": "anidub",
        "source_id": "123",
        "titles": ["Generated Story Season 2 Part 1"],
        "format": "series",
    }
    snapshot = service.save(s.profile, s.current, [entry], [[0]])
    prefix = f"/api/v1/web/profiles/{s.profile}/anime-groups/{snapshot}/0"
    details = await client.get(prefix, headers=s.headers)
    season = details.json()["seasons"][0]
    assert (season["season"], season["cour"], season["label"]) == (2, 1, "Season 2 · Part 1")

    async def preview(*args):
        return {
            "episodes": [{"number": 1, "source_episode_id": "generated"}],
            "truncated": True,
        }

    monkeypatch.setattr(service, "preview", preview)
    episodes = await client.get(prefix + "/seasons/2:1", headers=s.headers)
    assert episodes.status_code == 200
    assert episodes.json()["truncated"]
    assert episodes.json()["providers"][0]["truncated"]
