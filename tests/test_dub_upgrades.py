import copy
import hashlib
import subprocess
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from alembic import command
from pydantic import ValidationError
from sqlalchemy import select
from test_downloads import media as media
from test_downloads import server as server
from test_planning import REASON, release
from test_planning import setup as setup
from test_tracking import count, poll, reconcile, state
from test_tracking import feed_server as feed_server
from test_tracking import tracker as tracker

from media_platform.download_schemas import ExecutePlan
from media_platform.errors import AppError
from media_platform.jobs import Queue
from media_platform.migrate import migration_config
from media_platform.models import (
    Job,
    LibraryAsset,
    Notification,
    ReleaseCandidate,
    Transfer,
)
from media_platform.planning_schemas import (
    ConfirmPlan,
    DubAliasSet,
    DubTier,
    GroupCreate,
    PlanCreate,
    PlanVersion,
    PolicyRules,
    PolicySet,
)
from media_platform.policy import evaluate
from media_platform.tracking_schemas import WatchSet
from media_platform.worker import Worker


def assessment(rules, data, group=None, age=0):
    groups = {data.audio[0].track_id: {"group_id": str(group), "active": True}} if group else {}
    return evaluate(rules, data, "fixture", "ru", "en", groups, [], age)


def test_upgrade_later_prefers_attested_group_and_still_allows_russian_fallback():
    preferred = uuid.uuid4()
    rules = PolicyRules(audio_mode="upgrade_later", preferred_group_id=preferred)
    data = release()
    assert assessment(rules, data).eligible
    assert assessment(rules, data).score[0] == 1
    assert assessment(rules, data, preferred).score[0] == 0
    data.audio[0].group_evidence = "stream_tag"
    assert assessment(rules, data, preferred).score[0] == 1
    data.audio[0].language = "ja"
    assert not assessment(rules, data, preferred).eligible


def test_custom_priority_waits_for_lower_tiers_and_requires_real_voice_evidence():
    first, second = uuid.uuid4(), uuid.uuid4()
    rules = PolicyRules(
        audio_mode="custom_priority",
        dub_tiers=[
            DubTier(group_id=first),
            DubTier(group_id=second, wait_seconds=600),
            DubTier(fallback="multi_voice", wait_seconds=1800),
        ],
    )
    data = release()
    assert assessment(rules, data, first).score[0] == 0
    assert "dub_priority_wait" in assessment(rules, data, second, 599).reasons
    assert assessment(rules, data, second, 600).eligible
    data.audio[0].kind = "single_voice"
    assert not assessment(rules, data, None, 1800).eligible
    data.audio[0].kind = "multi_voice"
    assert not assessment(rules, data, None, 1799).eligible
    assert assessment(rules, data, None, 1800).eligible
    data.audio[0].language_evidence = "stream_tag"
    assert not assessment(rules, data, None, 1800).eligible


@pytest.mark.parametrize(
    "changes",
    [
        {"audio_mode": "upgrade_later"},
        {"audio_mode": "custom_priority"},
        {"audio_mode": "any_voice", "automatic_upgrades": True},
        {
            "audio_mode": "custom_priority",
            "dub_tiers": [{"fallback": "any_voice"}, {"group_id": str(uuid.uuid4())}],
        },
        {
            "audio_mode": "custom_priority",
            "dub_tiers": [{"group_id": str(uuid.uuid4()), "wait_seconds": 60}],
        },
        {"audio_mode": "any_voice", "download_priority": 101},
    ],
)
def test_invalid_or_unconsented_policy_combinations_are_rejected(changes):
    with pytest.raises(ValidationError):
        PolicyRules(**changes)


async def test_wait_uses_persisted_local_availability_and_refresh_does_not_reset_it(setup, db):
    s = setup
    preferred = await s.p.create_group(GroupCreate(name="Higher priority fixture"), None)
    await s.p.set_policy(
        s.profile,
        "anime",
        PolicySet(
            rules=PolicyRules(
                audio_mode="custom_priority",
                dub_tiers=[
                    DubTier(group_id=preferred.id),
                    DubTier(group_id=s.group.id, wait_seconds=600),
                ],
            )
        ),
        s.current,
    )
    preview = await s.p.preview(s.profile, s.episode.id, s.current)
    assert "dub_priority_wait" in preview["candidates"][0]["reasons"]
    async with db.sessions() as session:
        first = (await session.get(ReleaseCandidate, s.candidate.id)).first_available_at
    refreshed = s.data.model_copy(
        update={"version": 1, "observed_at": s.data.observed_at + timedelta(seconds=1)}
    )
    await s.p.ingest_release(refreshed, None)
    async with db.sessions.begin() as session:
        row = await session.get(ReleaseCandidate, s.candidate.id)
        assert row.first_available_at == first
        row.first_available_at = datetime.now(UTC) - timedelta(seconds=601)
    preview = await s.p.preview(s.profile, s.episode.id, s.current)
    assert preview["candidates"][0]["eligible"]
    assert preview["candidates"][0]["score"][0] == 1


async def test_priority_groups_must_exist_and_downgrade_preserves_upgrade_policies(setup, settings):
    s = setup
    with pytest.raises(AppError, match="active canonical"):
        await s.p.set_policy(
            s.profile,
            "anime",
            PolicySet(
                rules=PolicyRules(
                    audio_mode="custom_priority", dub_tiers=[DubTier(group_id=uuid.uuid4())]
                )
            ),
            s.current,
        )
    await s.p.set_policy(
        s.profile,
        "anime",
        PolicySet(rules=PolicyRules(audio_mode="upgrade_later", preferred_group_id=s.group.id)),
        s.current,
    )
    import asyncio

    with pytest.raises(RuntimeError, match="restore a compatible backup"):
        await asyncio.to_thread(command.downgrade, migration_config(settings), "0007_aniliberty")


async def download_queued(t):
    claim = await Queue(t.db, t.settings).claim(uuid.uuid4())
    assert claim.kind == "http.download"
    await Worker(t.db, t.settings).execute(claim)
    return claim


async def test_announcements_and_old_publisher_dates_cannot_start_fallback_clock(setup, db):
    s = setup
    now = datetime.now(UTC)
    data = s.data.model_copy(
        update={
            "release_id": "announced-original",
            "availability": "announced",
            "observed_at": now - timedelta(hours=2),
            "valid_until": now + timedelta(hours=1),
        }
    )
    candidate = await s.p.ingest_release(data, None)
    assert candidate.first_available_at is None
    data = data.model_copy(
        update={"version": 1, "availability": "available", "observed_at": now - timedelta(hours=1)}
    )
    candidate = await s.p.ingest_release(data, None)
    assert candidate.first_available_at >= now
    first = candidate.first_available_at
    for version, availability in [(2, "withdrawn"), (3, "available")]:
        data = data.model_copy(
            update={
                "version": version,
                "availability": availability,
                "observed_at": now + timedelta(seconds=version),
            }
        )
        candidate = await s.p.ingest_release(data, None)
        assert candidate.first_available_at == first


@pytest.mark.parametrize("mode", ["manual", "automatic", "corrupt", "watch_disabled", "same_id"])
async def test_better_dub_notifies_and_requires_upgrade_grant_while_retaining_original(
    tracker, tmp_path, mode
):
    t = tracker
    preferred = await t.s.p.create_group(
        GroupCreate(name="Preferred original fixture voices"), None
    )
    await t.s.p.set_alias(
        DubAliasSet(
            provider=t.s.record.provider,
            label="Preferred fixture",
            group_id=preferred.id,
            reason=REASON,
        ),
        None,
    )
    await t.s.p.set_policy(
        t.s.profile,
        "anime",
        PolicySet(
            version=1,
            rules=PolicyRules(
                audio_mode="upgrade_later",
                preferred_group_id=preferred.id,
                automatic_enabled=True,
                automatic_upgrades=mode != "manual",
                download_priority=25,
            ),
        ),
        t.s.current,
    )
    await poll(t)
    await reconcile(t)
    await download_queued(t)
    if mode == "watch_disabled":
        await t.t.set_watch(
            t.s.profile,
            WatchSet(feed_id=t.feed.id, title_id=t.s.title.id, version=1, automatic=False),
            t.s.current,
        )
    async with t.db.sessions() as session:
        original = await session.scalar(select(Transfer))
        original_asset = await session.get(LibraryAsset, original.asset_id)
        assert original.state == "completed"
    original_path = t.settings.download_library_dir / original_asset.relative_name
    assert original_path.read_bytes() == t.media
    # A distinct valid container, made entirely from the original generated fixture.
    upgraded_path = tmp_path / "upgrade.mkv"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-i",
            str(original_path),
            "-map",
            "0",
            "-c",
            "copy",
            "-metadata",
            "comment=original upgrade fixture",
            str(upgraded_path),
        ],
        check=True,
    )
    upgraded = upgraded_path.read_bytes()
    assert upgraded != t.media
    t.media_server.data, t.media_server.etag = upgraded, '"upgrade"'
    new_release = copy.deepcopy(t.server.body["releases"][0])
    new_release.update(
        release_id="preferred-release",
        content_sha256=hashlib.sha256(upgraded).hexdigest(),
        size_bytes=len(upgraded),
        observed_at=(datetime.now(UTC) + timedelta(seconds=1)).isoformat(),
    )
    new_release["audio"][0]["group_label"] = "Preferred fixture"
    if mode == "same_id":
        new_release["release_id"] = t.server.body["releases"][0]["release_id"]
        t.server.body["releases"] = [new_release]
    else:
        t.server.body["releases"].append(new_release)
    t.server.etag = '"upgrade"'
    await poll(t)
    await reconcile(t)
    await reconcile(t)
    async with t.db.sessions() as session:
        events = (
            await session.scalars(
                select(Notification).where(Notification.kind == "dub_upgrade_available")
            )
        ).all()
        assert len(events) == 1 and events[0].details["retained_asset_ids"] == [
            str(original_asset.id)
        ]
    if mode in {"manual", "watch_disabled"}:
        assert await count(t, Transfer) == 1
        preview = await t.s.p.preview(t.s.profile, t.s.episode.id, t.s.current)
        chosen = next(c for c in preview["candidates"] if c["eligible"])
        plan = await t.s.p.create_plan(
            PlanCreate(
                profile_id=t.s.profile,
                episode_id=t.s.episode.id,
                mode="manual",
                candidate_id=chosen["candidate_id"],
            ),
            "manual-upgrade",
            t.s.current,
        )
        challenge = await t.s.p.challenge(plan.id, PlanVersion(version=plan.version), t.s.current)
        plan = await t.s.p.confirm(
            plan.id, ConfirmPlan(version=challenge.version, token=challenge.token), t.s.current
        )
        async with t.db.sessions() as session:
            resource = await t.t.downloads.latest_resource(session, plan)
        await t.t.downloads.execute(
            ExecutePlan(plan_id=plan.id, version=plan.version, resource_id=resource), t.s.current
        )
    assert await count(t, Transfer) == 2
    if mode == "corrupt":
        t.media_server.data = bytes([upgraded[0] ^ 1]) + upgraded[1:]
    claim = await download_queued(t)
    async with t.db.sessions() as session:
        job = await session.get(Job, claim.id)
        assert job.priority == 25
        replacement = await session.scalar(select(Transfer).where(Transfer.id != original.id))
        assert replacement.state == ("failed" if mode == "corrupt" else "completed")
        assert (await session.get(Transfer, original.id)).asset_id == original_asset.id
    assert original_path.read_bytes() == t.media
    assert await count(t, LibraryAsset) == (1 if mode == "corrupt" else 2)
    await reconcile(t)
    await reconcile(t)
    assert await count(t, Transfer) == 2
    assert (await state(t)).status == "downloaded"
    if mode == "corrupt":
        assert (await state(t)).details["upgrade_state"] == "failed"
