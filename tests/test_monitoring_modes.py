import asyncio
import copy
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from test_planning import REASON
from test_torrents import seed as seed
from test_tracking import count, poll, reconcile, state
from test_tracking import feed_server as feed_server
from test_tracking import media as media
from test_tracking import server as server
from test_tracking import setup as setup
from test_tracking import tracker as tracker

from media_platform.batch_schemas import BatchCreate, BatchExecute
from media_platform.batches import Batches
from media_platform.catalogue_schemas import EpisodeCreate, EpisodeMappingSet, PartCreate
from media_platform.jobs import Queue
from media_platform.models import TorrentResource, TorrentTask, Transfer, Watch
from media_platform.planning_schemas import (
    ConfirmPlan,
    PlanVersion,
    PolicyRules,
    PolicySet,
    SourcePermissionSet,
)
from media_platform.tracking_schemas import WatchSet
from media_platform.worker import Worker


async def mode(t, value, **updates):
    async with t.db.sessions() as session:
        watch = await session.get(Watch, t.watch.id)
    t.watch = await t.t.set_watch(
        t.s.profile,
        WatchSet(
            feed_id=t.feed.id,
            title_id=t.s.title.id,
            version=watch.version,
            automatic=True,
            monitoring_mode=value,
            **updates,
        ),
        t.s.current,
    )
    return t.watch


@pytest.mark.parametrize(
    "value,expected", [("future_only", 0), ("existing_only", 1), ("existing_and_future", 1)]
)
async def test_first_successful_poll_establishes_availability_cutoff(
    tracker, client, value, expected
):
    t = tracker
    watch = await mode(t, value)
    assert watch.cutoff_at is None and watch.baseline["pending"]
    await poll(t)
    await reconcile(t)
    assert await count(t, Transfer) == expected
    async with t.db.sessions() as session:
        watch = await session.get(Watch, watch.id)
        assert watch.cutoff_at is not None and not watch.baseline["pending"]
        assert str(t.s.episode.id) in watch.baseline["episodes"]
    response = await client.get(f"/api/v1/tracking/watches/{watch.id}/status", headers=t.s.headers)
    assert response.status_code == 200
    if value == "future_only":
        assert response.json()["missing_episode_ids"] == []
        assert (await state(t)).status == "outside_monitoring_scope"


@pytest.mark.parametrize("value,expected", [("future_only", 1), ("existing_only", 0)])
async def test_announced_episode_known_before_cutoff_can_be_future_release(
    tracker, value, expected
):
    t = tracker
    release = t.server.body["releases"][0]
    url, expiry = release.pop("url"), release.pop("url_expires_at")
    release["availability"] = "announced"
    await poll(t)
    watch = await mode(t, value)
    assert watch.cutoff_at and not watch.baseline["episodes"]
    await reconcile(t)
    assert await count(t, Transfer) == 0
    release.update(
        availability="available",
        url=url,
        url_expires_at=expiry,
        observed_at=(datetime.now(UTC) + timedelta(seconds=2)).isoformat(),
    )
    t.server.etag = '"released-after-cutoff"'
    await poll(t)
    await reconcile(t)
    assert await count(t, Transfer) == expected
    assert (await state(t)).details["monitored"] == (value == "future_only")


async def test_future_only_waits_for_healthy_baseline_and_keeps_cutoff_when_muted(tracker):
    t = tracker
    await mode(t, "future_only")
    t.server.status = 503
    await poll(t)
    await reconcile(t)
    assert await count(t, Transfer) == 0
    async with t.db.sessions() as session:
        assert (await session.get(Watch, t.watch.id)).baseline["pending"]
    t.server.status = 200
    await poll(t)
    await reconcile(t)
    async with t.db.sessions() as session:
        old = await session.get(Watch, t.watch.id)
    changed = await mode(t, "future_only", notifications=False)
    assert changed.cutoff_at == old.cutoff_at and changed.baseline == old.baseline
    unchanged = await t.t.set_watch(
        t.s.profile,
        WatchSet(
            feed_id=t.feed.id,
            title_id=t.s.title.id,
            version=changed.version,
            automatic=True,
            notifications=True,
        ),
        t.s.current,
    )
    assert unchanged.monitoring_mode == "future_only" and unchanged.cutoff_at == old.cutoff_at
    assert await count(t, Transfer) == 0


async def test_late_mapping_cannot_turn_available_backlog_into_future_release(tracker):
    t = tracker
    late = copy.deepcopy(t.server.body["releases"][0])
    late["source_episode_id"], late["release_id"] = "bonus-a", "late-mapping"
    t.server.body["releases"].append(late)
    await poll(t)
    watch = await mode(t, "future_only")
    assert "bonus-a" in watch.baseline["source_episodes"]
    episode = await t.s.cat.create_episode(t.s.part.id, EpisodeCreate(number=2), None)
    await t.s.cat.set_episode_mapping(
        t.s.record.id,
        "bonus-a",
        EpisodeMappingSet(
            episode_id=episode.id, observation_revision=1, mapping_version=1, reason=REASON
        ),
        None,
    )
    await poll(t)
    await reconcile(t)
    assert await count(t, Transfer) == 0
    async with t.db.sessions() as session:
        watch = await session.get(Watch, t.watch.id)
        assert not await t.t.monitored(session, watch, episode)
        # A wholly new, unreviewed part is not silently added to either cutoff scope.
    newpart = await t.s.cat.create_part(
        t.s.title.id, PartCreate(name="Next season", kind="season", season=2, number=1), None
    )
    newep = await t.s.cat.create_episode(newpart.id, EpisodeCreate(number=1), None)
    async with t.db.sessions() as session:
        assert not await t.t.monitored(session, watch, newep)


async def test_existing_only_stops_at_available_number_and_mode_change_resets_cutoff(tracker):
    t = tracker
    await poll(t)
    watch = await mode(t, "existing_only", notifications=False)
    future = await t.s.cat.create_episode(t.s.part.id, EpisodeCreate(number=2), None)
    async with t.db.sessions() as session:
        assert await t.t.monitored(session, watch, t.s.episode)
        assert not await t.t.monitored(session, watch, future)
    changed = await mode(t, "future_only")
    assert changed.cutoff_at >= watch.cutoff_at
    async with t.db.sessions() as session:
        assert not await t.t.monitored(session, changed, t.s.episode)
        assert await t.t.monitored(session, changed, future)


async def test_batch_and_tracker_overlap_creates_one_transfer(tracker):
    t = tracker
    await poll(t)
    batches = Batches(t.db, t.settings)
    row = await batches.create(
        BatchCreate(
            profile_id=t.s.profile,
            title_id=t.s.title.id,
            scope="episodes",
            episode_ids=[t.s.episode.id],
        ),
        "tracker-overlap",
        t.s.current,
    )
    challenge = await batches.challenge(row["id"], PlanVersion(version=row["version"]), t.s.current)
    row = await batches.confirm(
        row["id"], ConfirmPlan(version=challenge["version"], token=challenge["token"]), t.s.current
    )
    await asyncio.gather(
        reconcile(t), batches.execute(row["id"], BatchExecute(version=row["version"]), t.s.current)
    )
    assert await count(t, Transfer) == 1


async def test_manifest_resolves_torrent_and_tracker_imports_selected_generated_video(
    tracker, seed
):
    import uuid

    t = tracker
    t.settings.torrent_enabled = t.settings.torrent_allow_loopback_peers = True
    t.settings.torrent_attempt_timeout, t.settings.torrent_stall_timeout = 60, 15
    await t.s.p.set_source(
        t.s.record.provider, SourcePermissionSet(version=1, allow_torrent=True, reason=REASON), None
    )
    await t.s.p.set_policy(
        t.s.profile,
        "anime",
        PolicySet(
            version=1,
            rules=PolicyRules(
                audio_mode="any_voice", protocols=["torrent"], automatic_enabled=True
            ),
        ),
        t.s.current,
    )
    release = t.server.body["releases"][0]
    release.pop("url")
    expiry = release.pop("url_expires_at")
    release.update(
        protocol="torrent",
        torrent_info_hash=seed.meta.info_hash,
        torrent_file_index=1,
        torrent_metainfo_base64=seed.raw,
        torrent_peers=[{"host": "127.0.0.1", "port": seed.port}],
        torrent_expires_at=expiry,
    )
    await poll(t)
    assert await count(t, TorrentResource) == 1
    await poll(t)
    assert await count(t, TorrentResource) == 1
    await reconcile(t)
    claim = await Queue(t.db, t.settings).claim(uuid.uuid4())
    assert claim.kind == "torrent.download"
    await Worker(t.db, t.settings).execute(claim)
    await reconcile(t)
    assert (await state(t)).status == "downloaded"
    async with t.db.sessions() as session:
        task = await session.scalar(select(TorrentTask))
        assert task.network_complete and task.cleaned_at
