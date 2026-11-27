"""Browser authority, retained viewing state and real generated-byte playback."""

import hashlib
import os
import subprocess
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from pydantic import SecretStr
from sqlalchemy import select
from test_api import PASSWORD, account
from test_downloads import run_direct
from test_downloads import server as server
from test_planning import challenged
from test_planning import setup as setup

from media_platform.download_schemas import ExecutePlan, ResourceCreate
from media_platform.models import (
    ImportJournal,
    LibraryAsset,
)
from media_platform.planning_schemas import ConfirmPlan
from media_platform.web_api import byte_range, playback_compatibility

WEB = {"Origin": "http://localhost", "X-Media-Client": "web"}


async def test_profile_sharing_requires_owner_and_retains_access_boundary(app, client):
    owner, auth = await account(app, client, "sharing-owner", "member")
    member, member_auth = await account(app, client, "sharing-member", "member")
    profile = (
        await client.post("/api/v1/profiles", json={"name": "Shared fixture"}, headers=auth)
    ).json()
    path = f"/api/v1/profiles/{profile['id']}/members"
    assert (await client.get(path, headers=member_auth)).status_code == 404
    assert (
        await client.post(path, headers=member_auth, json={"username": "sharing-owner"})
    ).status_code == 404
    assert (
        await client.post(path, headers=auth, json={"username": "sharing-member"})
    ).status_code == 204
    rows = (await client.get(path, headers=auth)).json()
    assert {row["username"] for row in rows} == {"sharing-owner", "sharing-member"}
    assert (await client.get(path, headers=member_auth)).status_code == 404
    assert (
        await client.get(f"/api/v1/profiles/{profile['id']}", headers=member_auth)
    ).status_code == 200
    member_id = next(row["id"] for row in rows if row["username"] == "sharing-member")
    assert (await client.delete(path + "/" + member_id, headers=auth)).status_code == 204
    assert (
        await client.get(f"/api/v1/profiles/{profile['id']}", headers=member_auth)
    ).status_code == 404


@pytest.fixture(scope="session")
def media(tmp_path_factory):
    path = tmp_path_factory.mktemp("web-media") / "generated.mp4"
    subprocess.run(
        [
            "/usr/bin/ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=1920x1080:rate=24",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000",
            "-t",
            "1",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-threads",
            "2",
            "-color_trc",
            "bt709",
            "-colorspace",
            "bt709",
            "-color_primaries",
            "bt709",
            "-x264-params",
            "colorprim=bt709:transfer=bt709:colormatrix=bt709",
            "-c:a",
            "aac",
            "-metadata:s:a:0",
            "language=rus",
            "-movflags",
            "+faststart",
            str(path),
        ],
        check=True,
        timeout=45,
    )
    return path.read_bytes()


@pytest.fixture
def media_format():
    return "mp4", 1


@pytest.fixture
async def playable(setup, app, db, settings, tmp_path, server, media, media_format):
    s = setup
    settings.download_staging_dir, settings.download_library_dir = (
        tmp_path / "staging",
        tmp_path / "library",
    )
    settings.download_origins = [server.origin]
    settings.download_allow_loopback_http = True
    settings.download_free_margin_bytes = 0
    settings.worker_lease_seconds = 60
    d = app.state.downloads
    await d.init_storage()
    s.data = s.data.model_copy(
        update={
            "version": 1,
            "observed_at": s.data.observed_at + timedelta(seconds=1),
            "content_sha256": hashlib.sha256(media).hexdigest(),
            "container": media_format[0],
            "size_bytes": len(media),
            "audio": [
                s.data.audio[0].model_copy(
                    update={
                        "stream_index": media_format[1],
                        "codec": media_format[2] if len(media_format) > 2 else "aac",
                    }
                )
            ],
        }
    )
    s.candidate = await s.p.ingest_release(s.data, None)
    resource = await d.add_resource(
        ResourceCreate(
            candidate_id=s.candidate.id,
            candidate_version=s.candidate.version,
            url=SecretStr(server.origin + "/generated"),
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        ),
        None,
    )
    plan, challenge = await challenged(s)
    plan = await s.p.confirm(
        plan.id, ConfirmPlan(version=challenge.version, token=challenge.token), s.current
    )
    transfer = await d.execute(
        ExecutePlan(plan_id=plan.id, version=plan.version, resource_id=resource.id), s.current
    )
    result = SimpleNamespace(s=s, d=d, transfer=transfer, settings=settings, media=media)
    await run_direct(result, db)
    return result


async def test_cookie_login_requires_origin_and_never_returns_bearer(app, client):
    await account(app, client)
    payload = {"username": "administrator", "password": PASSWORD}
    for headers in (
        {},
        {**WEB, "Origin": "https://attacker.example"},
        {**WEB, "Sec-Fetch-Site": "cross-site"},
    ):
        assert (
            await client.post("/api/v1/web/login", json=payload, headers=headers)
        ).status_code == 403
    response = await client.post("/api/v1/web/login", json=payload, headers=WEB)
    assert response.status_code == 200, response.text
    assert "access_token" not in response.text
    cookie = response.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=strict" in cookie
    assert (await client.get("/api/v1/web/session")).status_code == 200
    assert (await client.post("/api/v1/profiles", json={"name": "No CSRF"})).status_code == 403
    assert (
        await client.post("/api/v1/profiles", json={"name": "Browser"}, headers=WEB)
    ).status_code == 201
    assert (await client.post("/api/v1/web/logout", headers=WEB)).status_code == 204
    assert (await client.get("/api/v1/web/session")).status_code == 401


async def test_playback_ranges_history_and_isolation(playable, app, client, db):
    d = playable
    login = await client.post(
        "/api/v1/web/login", headers=WEB, json={"username": "planowner", "password": PASSWORD}
    )
    assert login.status_code == 200
    root = f"/api/v1/web/profiles/{d.s.profile}"
    detail = (await client.get(root + f"/titles/{d.s.title.id}")).json()
    assert detail["episodes"][0]["versions"][0]["playable"] is True
    started = await client.post(
        "/api/v1/web/playback", headers=WEB, json={"transfer_id": str(d.transfer.id)}
    )
    assert started.status_code == 200, started.text
    playing = started.json()
    url = playing["media_url"]
    for range_header, expected in [
        ("bytes=0-99", d.media[:100]),
        ("bytes=-50", d.media[-50:]),
        ("bytes=100-", d.media[100:]),
    ]:
        response = await client.get(url, headers={"Range": range_header})
        assert response.status_code == 206 and response.content == expected
        assert response.headers["accept-ranges"] == "bytes"
    assert (await client.head(url)).headers["content-length"] == str(len(d.media))
    assert (await client.get(url, headers={"Range": "bytes=999999999999-"})).status_code == 416
    assert (await client.get(url, headers={"Range": "bytes=0-10,20-30"})).status_code == 416
    assert (await client.get(url)).content == d.media
    conflict = await client.post(
        "/api/v1/web/playback", headers=WEB, json={"transfer_id": str(d.transfer.id)}
    )
    assert conflict.status_code == 409 and conflict.json()["error"]["code"] == "playback_active"
    update = await client.patch(
        "/api/v1/web/playback/" + playing["id"],
        headers=WEB,
        json={"version": 1, "position_ms": playing["duration_ms"], "state": "ended"},
    )
    assert update.status_code == 200, update.text
    assert (
        await client.patch(
            "/api/v1/web/playback/" + playing["id"],
            headers=WEB,
            json={"version": 1, "position_ms": 0, "state": "paused"},
        )
    ).status_code == 409
    _, outsider = await account(app, client, "outsider", "admin")
    assert (await client.get(url, headers=outsider)).status_code == 404
    assert (await client.get(root + "/titles", headers=outsider)).status_code == 404
    assert (
        await client.post(
            "/api/v1/web/playback", headers=outsider, json={"transfer_id": str(d.transfer.id)}
        )
    ).status_code == 404
    async with db.sessions.begin() as session:
        asset = await session.scalar(select(LibraryAsset))
        asset.integrity_state = "missing"
    listing = (await client.get(root + "/titles")).json()["items"][0]
    assert listing["downloaded"] == 0 and listing["watched"] is True
    assert (await client.get(url)).status_code == 409
    # Saving to a watchlist must not erase completion.
    saved = await client.put(
        root + f"/titles/{d.s.title.id}/preference",
        headers=WEB,
        json={"version": 0, "saved": True, "watched": False},
    )
    assert saved.status_code == 200
    assert (await client.get(root + "/titles")).json()["items"][0]["watched"] is True
    await client.post("/api/v1/web/logout", headers=WEB)
    assert (await client.get(url)).status_code == 401


async def test_media_links_ambiguous_audio_and_takeover(playable, client, db, app):
    d = playable
    headers = d.s.headers
    start = await client.post(
        "/api/v1/web/playback", headers=headers, json={"transfer_id": str(d.transfer.id)}
    )
    assert start.status_code == 200, start.text
    first = start.json()
    second = (
        await client.post(
            "/api/v1/web/playback",
            headers=headers,
            json={"transfer_id": str(d.transfer.id), "take_over": True},
        )
    ).json()
    assert (await client.get(first["media_url"], headers=headers)).status_code == 404
    async with db.sessions() as session:
        asset = await session.scalar(select(LibraryAsset))
        file = d.settings.download_library_dir / asset.relative_name
    extra = file.with_name("unsafe-link")
    os.link(file, extra)
    assert (await client.get(second["media_url"], headers=headers)).status_code == 409
    extra.unlink()
    # Do not play a different embedded DUB when the browser cannot choose it.
    async with db.sessions.begin() as session:
        journal = await session.get(ImportJournal, d.transfer.id)
        journal.media_report = {
            **journal.media_report,
            "selected_audio_index": None,
            "audio_streams": [*journal.media_report["audio_streams"], {"index": 2, "codec": "aac"}],
        }
    assert (await client.get(second["media_url"], headers=headers)).status_code == 409
    assert (
        await client.post(
            "/api/v1/web/playback",
            headers=headers,
            json={"transfer_id": str(d.transfer.id), "take_over": True},
        )
    ).status_code == 409


def test_ranges_and_compatibility():
    assert byte_range("bytes=-1000", 100) == (0, 99, 206)
    for value in ("bytes=-0", "bytes=-", "bytes=2-1", "nonsense", "bytes=100-101"):
        with pytest.raises(ValueError):
            byte_range(value, 100)
    assert (
        playback_compatibility(
            {
                "container": "mkv",
                "audio_streams": [{"index": 1, "codec": "aac"}],
                "video_codec": "h264",
            }
        )
        is None
    )


async def test_browser_provider_review_is_disabled_session_bound_and_versioned(
    playable, app, client, db, monkeypatch
):
    from urllib.parse import urlsplit

    from test_provider_onboarding import two_episodes

    from media_platform.aniliberty import API, browse_preview
    from media_platform.catalogue_schemas import EpisodeCreate
    from media_platform.models import ProviderFeed, User

    d = playable
    async with db.sessions.begin() as session:
        user = await session.get(User, d.s.user.id)
        user.role = "admin"
    details, raw, first, second = two_episodes()

    async def fake_discover(settings, query, *, browse=None):
        return browse_preview(details, raw, 456)

    monkeypatch.setattr("media_platform.provider_onboarding.discover", fake_discover)
    parsed = urlsplit(API)
    d.settings.provider_origins = [f"{parsed.scheme}://{parsed.netloc}"]
    headers = d.s.headers
    preview = await client.post(
        f"/api/v1/acquisition/profiles/{d.s.profile}/provider-preview",
        headers=headers,
        json={"release_id": 123, "torrent_id": 456},
    )
    assert preview.status_code == 200, preview.text
    sid = preview.json()["snapshot_id"]
    imported = await client.post(
        "/api/v1/web/provider-observations",
        headers=headers,
        json={"snapshot_id": sid, "confirm": True},
    )
    assert imported.status_code == 200, imported.text
    record = imported.json()["record_id"]
    reason = "Explicit synthetic source and file mapping review"
    mapping = await client.put(
        f"/api/v1/catalogue/sources/{record}/mapping",
        headers=headers,
        json={
            "state": "confirmed",
            "title_id": str(d.s.title.id),
            "part_id": str(d.s.part.id),
            "observation_revision": 1,
            "reason": reason,
        },
    )
    assert mapping.status_code == 200, mapping.text
    second_episode = await d.s.cat.create_episode(d.s.part.id, EpisodeCreate(number=2), None)
    for source, target in [(first, d.s.episode), (second, second_episode)]:
        result = await client.put(
            f"/api/v1/catalogue/sources/{record}/episodes/{source.episode_id}/mapping",
            headers=headers,
            json={
                "episode_id": str(target.id),
                "mapping_version": 1,
                "observation_revision": 1,
                "reason": reason,
            },
        )
        assert result.status_code == 200, result.text
    payload = {
        "profile_id": str(d.s.profile),
        "snapshot_id": sid,
        "choices": [{"file_index": first.file_index, "source_episode_id": str(first.episode_id)}],
        "permission_basis": "owned",
        "permission_reason": reason,
        "trust_release_metadata": True,
    }
    review = await client.post(
        "/api/v1/web/provider-enrollment/review", headers=headers, json=payload
    )
    assert review.status_code == 200, review.text
    receipt = {"snapshot_id": review.json()["review_id"], "confirm": True}
    other_login = await client.post(
        "/api/v1/auth/login", json={"username": "planowner", "password": PASSWORD}
    )
    other_headers = {"Authorization": "Bearer " + other_login.json()["access_token"]}
    assert (
        await client.post(
            "/api/v1/web/provider-enrollment/confirm", headers=other_headers, json=receipt
        )
    ).status_code == 409
    saved = await client.post(
        "/api/v1/web/provider-enrollment/confirm", headers=headers, json=receipt
    )
    assert saved.status_code == 200 and saved.json()["enabled"] is False, saved.text
    assert (
        await client.post("/api/v1/web/provider-enrollment/confirm", headers=headers, json=receipt)
    ).status_code == 409
    # Extend a feed: the earlier episode/file selection must survive.
    payload["choices"] = [
        {"file_index": second.file_index, "source_episode_id": str(second.episode_id)}
    ]
    review = await client.post(
        "/api/v1/web/provider-enrollment/review", headers=headers, json=payload
    )
    assert review.status_code == 200 and len(review.json()["items"]) == 2, review.text
    receipt = {"snapshot_id": review.json()["review_id"], "confirm": True}
    async with db.sessions.begin() as session:
        feed = await session.get(ProviderFeed, uuid.UUID(saved.json()["feed_id"]))
        feed.version += 1
    assert (
        await client.post("/api/v1/web/provider-enrollment/confirm", headers=headers, json=receipt)
    ).status_code == 409


async def test_shared_profile_playback_does_not_change_owner_history(playable, app, client, db):
    from media_platform.models import ProfileMembership, ViewingProgress

    d = playable
    user, headers = await account(app, client, "shared-viewer", "member")
    async with db.sessions.begin() as session:
        session.add(ProfileMembership(profile_id=d.s.profile, user_id=user.id))
    response = await client.post(
        "/api/v1/web/playback", headers=headers, json={"transfer_id": str(d.transfer.id)}
    )
    assert response.status_code == 200 and response.json()["saves_progress"] is False
    player = response.json()
    assert (await client.get(player["media_url"], headers=headers)).status_code == 200
    updated = await client.patch(
        "/api/v1/web/playback/" + player["id"],
        headers=headers,
        json={"version": 1, "position_ms": player["duration_ms"], "state": "ended"},
    )
    assert updated.status_code == 200
    async with db.sessions() as session:
        assert await session.get(ViewingProgress, (d.s.profile, d.s.episode.id)) is None
    assert (
        await client.put(
            f"/api/v1/web/profiles/{d.s.profile}/titles/{d.s.title.id}/preference",
            headers=headers,
            json={"version": 0, "saved": True, "watched": True},
        )
    ).status_code == 404


async def test_static_site_cannot_mask_api_errors(client):
    from pathlib import Path

    import media_platform

    directory = Path(media_platform.__file__).parent / "web_static"
    if not (directory / "index.html").exists():
        pytest.skip("Build the frontend before packaged-website acceptance")
    page = await client.get("/anime")
    assert page.status_code == 200 and "Mediahouse" in page.text
    assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
    assert (await client.get("/api/v1/no-such-endpoint")).status_code == 404
    assert (await client.get("/docs")).status_code == 404
