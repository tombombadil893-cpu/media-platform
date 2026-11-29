"""Isolated strategy acceptance: no live publishers or household downloads."""

import base64
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from test_api import account
from test_grouped_search import (
    media as media,
)
from test_grouped_search import (
    media_format as media_format,
)
from test_grouped_search import (
    playable as playable,
)
from test_grouped_search import (
    server as server,
)
from test_grouped_search import (
    setup as setup,
)
from test_torrents import metainfo

from media_platform.anime_library import AnimeLibrary
from media_platform.anime_sites import torrent_files
from media_platform.grouped_search import GroupedSearch
from media_platform.jobs import Claim, Queue
from media_platform.models import (
    AnimeStrategy,
    Job,
    MetadataSnapshot,
    User,
)
from media_platform.planning_schemas import PolicyRules, PolicySet
from media_platform.torrent_runner import TorrentRunner


@pytest.fixture
async def anime(playable, app, client, db, settings, monkeypatch):
    s = playable.s
    async with db.sessions.begin() as session:
        user = await session.get(User, s.current.user.id)
        user.role = "admin"
    s.current.user.role = "admin"
    settings.anime_sites = ["animevost"]
    settings.torrent_enabled = settings.torrent_https_seed_enabled = True
    settings.download_origins = [playable.settings.download_origins[0]]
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
                resolutions=[1080],
            ),
        ),
        s.current,
    )
    entry = {
        "provider": "animevost",
        "source_id": "123",
        "titles": ["Generated strategy series"],
        "format": "series",
        "year": 2026,
    }
    snapshot = app.state.grouped_search.save(s.profile, s.current, [entry], [[0]])
    context = SimpleNamespace(
        s=s,
        app=app,
        client=client,
        db=db,
        settings=settings,
        snapshot=snapshot,
        numbers=[1, 2],
        calls=[],
        ambiguous=False,
        media=playable.media,
    )

    async def preview(self, source, torrent_id=None):
        context.calls.append(torrent_id)
        episodes = [{"source_episode_id": str(900 + n), "number": n} for n in context.numbers]
        value = {
            "provider": "animevost",
            "source_id": "123",
            "episodes": episodes,
            "torrents": [],
            "voice_attested": True,
        }
        if torrent_id:
            number = int(torrent_id) - 900
            files = [(f"fixture.s01e{number:02d}.mp4", playable.media)]
            if context.ambiguous:
                files.append((f"other.s01e{number:02d}.mp4", playable.media))
            raw = metainfo(files)
            value.update(
                torrent_files(base64.b64decode(raw)),
                metainfo_base64=raw,
                https_seed=settings.download_origins[0] + "/generated?private=synthetic",
            )
        return value

    monkeypatch.setattr(GroupedSearch, "preview", preview)
    return context


async def save(a, mode="full", **extra):
    prefix = f"/api/v1/web/profiles/{a.s.profile}/anime-strategies"
    review = await a.client.post(
        prefix + "/review",
        headers=a.s.headers,
        json={"snapshot": a.snapshot, "provider": "animevost", "mode": mode, **extra},
    )
    assert review.status_code == 200, review.text
    response = await a.client.post(
        prefix + "/confirm", headers=a.s.headers, json={"review_id": review.json()["review_id"]}
    )
    assert response.status_code == 200, response.text
    return uuid.UUID(response.json()["id"]), review.json()["review_id"]


async def poll(a, strategy_id, expire=False):
    service = AnimeLibrary(a.db, a.settings)
    async with a.db.sessions.begin() as session:
        row = await session.get(AnimeStrategy, strategy_id)
        row.next_check_at = datetime.now(UTC) - timedelta(seconds=1)
        if expire:
            row.last_checked_at = datetime.now(UTC) - timedelta(minutes=6)
    await service.schedule()
    async with a.db.sessions.begin() as session:
        row = await session.get(AnimeStrategy, strategy_id)
        job = await session.get(Job, row.job_id)
        token = uuid.uuid4()
        job.state = "running"
        job.lease_token = token
        job.lease_until = datetime.now(UTC) + timedelta(minutes=5)
        claim = Claim(job.id, token, job.kind, job.payload)
    result = await service.reconcile(strategy_id, claim)
    await Queue(a.db, a.settings).finish(claim, result=result)
    return result


async def status(a, strategy_id):
    result = await a.client.get(f"/api/v1/web/anime-strategies/{strategy_id}", headers=a.s.headers)
    assert result.status_code == 200, result.text
    return result.json()


async def test_full_strategy_imports_sequentially_and_continues_with_future_episode(anime):
    a = anime
    sid, receipt = await save(a)
    prefix = f"/api/v1/web/profiles/{a.s.profile}/anime-strategies"
    replay = await a.client.post(
        prefix + "/confirm", headers=a.s.headers, json={"review_id": receipt}
    )
    assert replay.status_code == 200 and replay.json()["id"] == str(sid)
    first = await poll(a, sid)
    assert first["status"] == "queued", first
    current = await status(a, sid)
    assert (
        current["episodes"][0]["transfer"]["state"] == "queued"
        and current["episodes"][1]["transfer"] is None
    )
    assert (await poll(a, sid))["status"] == "downloading"
    # Real generated media passes the unchanged piece/hash/decode/import pipeline.
    claim = await Queue(a.db, a.settings).claim(uuid.uuid4())
    assert claim.kind == "torrent.download"
    await TorrentRunner(a.db, a.settings).run(uuid.UUID(first["transfer_id"]), claim)
    await Queue(a.db, a.settings).finish(claim, result={"status": "completed"})
    current = await status(a, sid)
    assert current["completed"] == 1
    second = await poll(a, sid)
    assert second["status"] == "queued" and second["transfer_id"] != first["transfer_id"]
    claim = await Queue(a.db, a.settings).claim(uuid.uuid4())
    await TorrentRunner(a.db, a.settings).run(uuid.UUID(second["transfer_id"]), claim)
    await Queue(a.db, a.settings).finish(claim, result={"status": "completed"})
    assert (await poll(a, sid))["status"] == "monitoring"
    a.numbers.append(3)
    future = await poll(a, sid, expire=True)
    assert future["status"] == "queued", future
    assert len([e for e in (await status(a, sid))["episodes"] if e["transfer"]]) == 3
    async with a.db.sessions() as session:
        row = await session.get(AnimeStrategy, sid)
        assert "private=synthetic" not in str(row.sources) + str(row.episodes)
        receipt_row = await session.get(MetadataSnapshot, uuid.UUID(receipt))
        assert "private=synthetic" not in str(receipt_row.document)


@pytest.mark.parametrize("mode,start,expected", [("from", 2, 2), ("watch", 1, None)])
async def test_cutoffs_do_not_download_backlog(anime, mode, start, expected):
    a = anime
    sid, _ = await save(a, mode, start_episode=start)
    result = await poll(a, sid)
    if expected:
        assert result["status"] == "queued", result
        rows = (await status(a, sid))["episodes"]
        assert rows[0]["transfer"] is None and rows[1]["transfer"]
    else:
        assert result["status"] == "monitoring"
        a.numbers = [1, 2, 3]
        result = await poll(a, sid, expire=True)
        assert result["status"] == "queued", result
        rows = (await status(a, sid))["episodes"]
        assert all(not e["transfer"] for e in rows[:2]) and rows[2]["transfer"]


async def test_cancelled_episode_is_not_recreated_and_skip_releases_successor(anime):
    a = anime
    sid, _ = await save(a)
    first = await poll(a, sid)
    state = await status(a, sid)
    transfer = state["episodes"][0]["transfer"]
    response = await a.client.post(
        f"/api/v1/downloads/{transfer['id']}/actions",
        headers=a.s.headers,
        json={"version": transfer["version"], "action": "cancel"},
    )
    assert response.status_code == 200, response.text
    assert (await poll(a, sid))["status"] == "downloading"
    assert (await status(a, sid))["error_code"] == "episode_cancelled"
    response = await a.client.post(
        f"/api/v1/web/anime-strategies/{sid}/skip/1:1:1",
        headers=a.s.headers,
        json={"version": state["version"], "enabled": False},
    )
    assert response.status_code == 200, response.text
    second = await poll(a, sid)
    assert second["status"] == "queued" and second["transfer_id"] != first["transfer_id"]


async def test_stopped_strategy_single_request_keeps_monitoring_stopped(anime):
    a = anime
    sid, _ = await save(a)
    state = await status(a, sid)
    stop = await a.client.patch(
        f"/api/v1/web/anime-strategies/{sid}",
        headers=a.s.headers,
        json={"version": state["version"], "enabled": False},
    )
    assert stop.status_code == 200
    request = await a.client.post(
        f"/api/v1/web/anime-strategies/{sid}/request/1:1:2",
        headers=a.s.headers,
        json={"version": stop.json()["version"], "enabled": True},
    )
    assert request.status_code == 200
    assert not request.json()["enabled"]
    assert (await poll(a, sid))["status"] == "queued"
    state = await status(a, sid)
    assert state["episodes"][0]["transfer"] is None and state["episodes"][1]["transfer"]


async def test_ambiguous_files_fail_without_creating_transfer(anime):
    a = anime
    sid, _ = await save(a)
    a.ambiguous = True
    result = await poll(a, sid)
    assert result == {"status": "waiting", "code": "episode_file_ambiguous"}
    assert all(e["transfer"] is None for e in (await status(a, sid))["episodes"])


async def test_duplicate_review_and_owner_boundaries(anime):
    a = anime
    prefix = f"/api/v1/web/profiles/{a.s.profile}/anime-strategies"
    first = await a.client.post(
        prefix + "/review",
        headers=a.s.headers,
        json={"snapshot": a.snapshot, "provider": "animevost", "mode": "full"},
    )
    second = await a.client.post(
        prefix + "/review",
        headers=a.s.headers,
        json={"snapshot": a.snapshot, "provider": "animevost", "mode": "watch"},
    )
    assert first.status_code == second.status_code == 200
    one = await a.client.post(
        prefix + "/confirm", headers=a.s.headers, json={"review_id": first.json()["review_id"]}
    )
    assert one.status_code == 200
    duplicate = await a.client.post(
        prefix + "/confirm", headers=a.s.headers, json={"review_id": second.json()["review_id"]}
    )
    assert duplicate.status_code == 409
    _, other = await account(a.app, a.client, "other-strategy-owner", "admin")
    assert (
        await a.client.get("/api/v1/web/anime-strategies/" + one.json()["id"], headers=other)
    ).status_code == 404
    assert (
        await a.client.post(
            prefix + "/confirm", headers=other, json={"review_id": first.json()["review_id"]}
        )
    ).status_code == 404
    stale = await a.client.patch(
        "/api/v1/web/anime-strategies/" + one.json()["id"],
        headers=a.s.headers,
        json={"version": 999, "enabled": False},
    )
    assert stale.status_code == 409


async def test_disabled_owner_prevents_background_work(anime):
    a = anime
    sid, _ = await save(a)
    async with a.db.sessions.begin() as session:
        user = await session.get(User, a.s.current.user.id)
        user.active = False
    assert (await poll(a, sid))["status"] == "inactive"
    assert not any(a.calls[i] for i in range(len(a.calls)))


async def test_individual_download_does_not_enable_automatic_policy(anime):
    from media_platform.models import ProfilePolicy

    a = anime
    sid, _ = await save(a, "single", start_episode=2)
    async with a.db.sessions() as session:
        row = await session.get(AnimeStrategy, sid)
        assert (
            await session.get(ProfilePolicy, (row.profile_id, "title:" + str(row.title_id))) is None
        )
    result = await poll(a, sid)
    assert result["status"] == "queued", result
    assert (await status(a, sid))["episodes"][0]["transfer"] is None


async def test_strategy_change_reenables_stopped_monitoring_without_backlog(anime):
    a = anime
    sid, _ = await save(a)
    stop = await a.client.patch(
        f"/api/v1/web/anime-strategies/{sid}",
        headers=a.s.headers,
        json={"version": 1, "enabled": False},
    )
    assert stop.status_code == 200
    same, _ = await save(a, "watch", strategy_id=str(sid), version=stop.json()["version"])
    assert same == sid and (await status(a, sid))["enabled"]
    assert (await poll(a, sid))["status"] == "monitoring"


async def test_atomic_episode_cancel_and_stale_version(anime):
    a = anime
    sid, _ = await save(a)
    await poll(a, sid)
    view = await status(a, sid)
    transfer = view["episodes"][0]["transfer"]
    path = f"/api/v1/web/anime-strategies/{sid}/cancel/1:1:1"
    body = {
        "version": view["version"],
        "transfer_id": transfer["id"],
        "transfer_version": transfer["version"] + 1,
    }
    assert (await a.client.post(path, headers=a.s.headers, json=body)).status_code == 409
    view = await status(a, sid)
    assert (
        not view["episodes"][0]["skipped"] and view["episodes"][0]["transfer"]["state"] == "queued"
    )
    body["transfer_version"] -= 1
    result = await a.client.post(path, headers=a.s.headers, json=body)
    assert result.status_code == 200, result.text
    assert (
        result.json()["episodes"][0]["skipped"]
        and result.json()["episodes"][0]["transfer"]["state"] == "cancelled"
    )


async def test_stopped_while_provider_responds_cannot_enqueue(anime, monkeypatch):
    a = anime
    sid, _ = await save(a)
    previous = GroupedSearch.preview

    async def preview(service, source, torrent_id=None):
        value = await previous(service, source, torrent_id)
        if torrent_id:
            result = await a.client.patch(
                f"/api/v1/web/anime-strategies/{sid}",
                headers=a.s.headers,
                json={"version": 1, "enabled": False},
            )
            assert result.status_code == 200
        return value

    monkeypatch.setattr(GroupedSearch, "preview", preview)
    assert (await poll(a, sid))["status"] == "inactive"
    assert all(not e["transfer"] for e in (await status(a, sid))["episodes"])


@pytest.mark.parametrize("provider", ["anidub", "anistar", "aniliberty"])
async def test_each_provider_uses_exact_episode_file_and_existing_pipeline(
    anime, monkeypatch, provider
):
    from sqlalchemy import select

    from media_platform.models import ReleaseCandidate, SourceRecord

    a = anime
    a.settings.anime_sites = ["anidub", "anistar"]
    entry = {
        "provider": provider,
        "source_id": "124",
        "titles": ["Generated adapter series"],
        "format": "series",
        "year": 2026,
    }
    a.snapshot = a.app.state.grouped_search.save(a.s.profile, a.s.current, [entry], [[0]])
    eid = (
        str(uuid.uuid5(uuid.NAMESPACE_DNS, "synthetic.episode"))
        if provider == "aniliberty"
        else "torrent-901"
        if provider == "anistar"
        else "torrent-901-file-0"
    )
    episodes = [{"source_episode_id": eid, "number": 1, "torrent_id": "901"}]
    encoded = metainfo([("generated.s01e01.mp4", a.media)])

    async def preview(service, source, torrent_id=None):
        value = {
            "episodes": episodes,
            "voice_attested": True,
            "torrents": [{"id": "901", "episode": 1}],
        }
        if torrent_id:
            value.update(
                torrent_files(base64.b64decode(encoded)),
                metainfo_base64=encoded,
                https_seed=a.settings.download_origins[0] + "/generated",
            )
        return value

    async def liberty(*args, **kwargs):
        value = await preview(None, entry, "901")
        value["observation"] = {"episodes": [{"source_episode_id": eid, "number": "1"}]}
        return value

    monkeypatch.setattr(GroupedSearch, "preview", preview)
    monkeypatch.setattr("media_platform.discovery.discover", liberty)
    prefix = f"/api/v1/web/profiles/{a.s.profile}/anime-strategies"
    review = await a.client.post(
        prefix + "/review",
        headers=a.s.headers,
        json={"snapshot": a.snapshot, "provider": provider, "mode": "full"},
    )
    assert review.status_code == 200, review.text
    confirmed = await a.client.post(
        prefix + "/confirm", headers=a.s.headers, json={"review_id": review.json()["review_id"]}
    )
    assert confirmed.status_code == 200, confirmed.text
    result = await poll(a, uuid.UUID(confirmed.json()["id"]))
    assert result["status"] == "queued", result
    async with a.db.sessions() as session:
        record = await session.scalar(
            select(SourceRecord).where(
                SourceRecord.provider == provider, SourceRecord.source_id == "124"
            )
        )
        candidate = await session.scalar(
            select(ReleaseCandidate).where(ReleaseCandidate.record_id == record.id)
        )
        assert candidate.payload["torrent_file_index"] == 0
        assert candidate.source_episode_id == eid
        if provider == "aniliberty":
            from media_platform.models import DownloadPlan, ProviderFeed, StorageRoot

            plan = await session.scalar(
                select(DownloadPlan).where(DownloadPlan.candidate_id == candidate.id)
            )
            root = await session.scalar(select(StorageRoot).where(StorageRoot.kind == "staging"))
            session.add(
                ProviderFeed(
                    record_id=record.id,
                    provider=provider,
                    adapter="aniliberty_v1",
                    enabled=False,
                    interval_seconds=300,
                    permission_basis="owned",
                    permission_reason="Generated fixture",
                    reviewed_at=datetime.now(UTC),
                    permission_expires_at=datetime.now(UTC) + timedelta(days=1),
                    trust_release_metadata=True,
                    staging_root_id=root.id,
                    endpoint_name="fixture.json",
                    endpoint_hash="0" * 64,
                    next_check_at=datetime.now(UTC),
                    last_success_at=datetime.now(UTC),
                )
            )
            await session.flush()
            assessment = await a.s.p._assess(
                session, candidate.id, candidate.episode_id, plan.snapshot["policy"]
            )
            assert not assessment["eligible"]
            assert "provider_review_or_health_required" in assessment["reasons"]


async def test_oversized_listing_rejected_before_saving_strategy(anime):
    a = anime
    a.numbers = list(range(1, 202))
    result = await a.client.post(
        f"/api/v1/web/profiles/{a.s.profile}/anime-strategies/review",
        headers=a.s.headers,
        json={"snapshot": a.snapshot, "provider": "animevost", "mode": "full"},
    )
    assert result.status_code == 409
    assert result.json()["error"]["code"] == "episode_listing_incomplete"


async def test_restore_suspension_rejects_one_episode_restart(anime):
    a = anime
    sid, _ = await save(a)
    async with a.db.sessions.begin() as session:
        row = await session.get(AnimeStrategy, sid)
        row.enabled = False
        row.error_code = "restore_review_required"
    result = await a.client.post(
        f"/api/v1/web/anime-strategies/{sid}/request/1:1:1",
        headers=a.s.headers,
        json={"version": 1, "enabled": True},
    )
    assert result.status_code == 409


def test_from_episode_respects_cour_order():
    from media_platform.anime_library import included

    row = SimpleNamespace(
        mode="from",
        start_season=1,
        start_cour=2,
        start_episode=3,
        enabled=True,
        skipped=[],
        requested=[],
    )
    assert not included(row, "1:1:12") and not included(row, "1:2:2")
    assert included(row, "1:2:3") and included(row, "2:1:1")


async def test_blocked_policy_creates_no_private_resource(anime, monkeypatch):
    from media_platform.torrents import Torrents

    a = anime
    await a.s.p.set_policy(
        a.s.profile,
        "anime",
        PolicySet(version=1, rules=PolicyRules(audio_mode="any_voice", protocols=["http"])),
        a.s.current,
    )
    sid, _ = await save(a)

    async def forbidden(*args, **kwargs):
        raise AssertionError("Blocked plans must not allocate private resources")

    monkeypatch.setattr(Torrents, "add_resource", forbidden)
    result = await poll(a, sid)
    assert result == {"status": "waiting", "code": "saved_policy_blocks_download"}
    assert all(e["transfer"] is None for e in (await status(a, sid))["episodes"])
