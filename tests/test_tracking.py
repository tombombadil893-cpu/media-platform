import asyncio
import hashlib
import json
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest
from pydantic import SecretStr
from sqlalchemy import func, select, update
from test_api import account
from test_downloads import media as media
from test_downloads import server as server
from test_planning import REASON
from test_planning import setup as setup

from media_platform.catalogue_schemas import EpisodeCreate, EpisodeMappingSet
from media_platform.download_schemas import TransferAction
from media_platform.jobs import Queue
from media_platform.models import (
    AuditEvent,
    DownloadPlan,
    HttpResource,
    Job,
    LibraryAsset,
    Notification,
    ProfileMembership,
    ProviderBudget,
    ProviderFeed,
    ReleaseCandidate,
    SourceRecord,
    TrackingEpisode,
    Transfer,
    Watch,
)
from media_platform.planning_schemas import PolicyRules, PolicySet, SourcePermissionSet
from media_platform.provider_http import retry_delay
from media_platform.provider_runner import ProviderRunner
from media_platform.storage import DownloadError
from media_platform.tracking_schemas import FeedSet, FeedState, WatchSet
from media_platform.worker import Worker

PREFIX = "/api/v1/tracking"


@pytest.fixture
def feed_server():
    state = SimpleNamespace(
        body={}, requests=[], status=200, etag='"v1"', retry="600", mode="normal"
    )

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            state.requests.append(dict(self.headers))
            if state.mode == "trickle":
                try:
                    self.connection.sendall(b"HTTP/1.1 200 OK\r\nX-Slow: ")
                    for _ in range(70):
                        self.connection.sendall(b"x")
                        time.sleep(0.1)
                except OSError:
                    pass
                return
            conditional = self.headers.get("If-None-Match") == state.etag and state.status == 200
            self.send_response(304 if conditional else state.status)
            body = json.dumps(state.body).encode()
            self.send_header("Content-Type", "application/json")
            self.send_header(
                "Content-Length", str(len(body) if state.mode != "oversized" else 9000000)
            )
            self.send_header("ETag", state.etag)
            self.send_header("Retry-After", state.retry)
            if state.status == 302:
                self.send_header("Location", "http://169.254.169.254/secret")
            self.end_headers()
            if not conditional:
                with __import__("contextlib").suppress(OSError):
                    self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    state.origin = f"http://127.0.0.1:{server.server_port}"
    yield state
    server.shutdown()
    server.server_close()
    thread.join(timeout=3)


@pytest.fixture
async def tracker(setup, app, db, settings, tmp_path, server, media, feed_server):
    s = setup
    settings.download_staging_dir = tmp_path / "staging"
    settings.download_library_dir = tmp_path / "library"
    settings.download_free_margin_bytes = 0
    settings.download_origins = [server.origin]
    settings.download_allow_loopback_http = True
    settings.provider_origins = [feed_server.origin]
    settings.provider_allow_loopback_http = True
    settings.worker_lease_seconds = 60
    settings.download_verify_timeout = 30
    settings.provider_timeout_seconds = 2
    tracking = app.state.tracking
    await tracking.downloads.init_storage()
    now = datetime.now(UTC)
    observation = s.observation.model_dump(mode="json")
    observation["observed_at"] = now.isoformat()
    release = s.data.model_dump(
        mode="json",
        exclude={
            "record_id",
            "observation_revision",
            "mapping_version",
            "episode_mapping_version",
            "version",
        },
    )
    release.update(
        observed_at=(now + timedelta(seconds=1)).isoformat(),
        valid_until=(now + timedelta(hours=1)).isoformat(),
        content_sha256=hashlib.sha256(media).hexdigest(),
        size_bytes=len(media),
        container="mkv",
        url=server.origin + "/fixture?secret=fixture-only",
        url_expires_at=(now + timedelta(minutes=50)).isoformat(),
    )
    release["audio"][0]["stream_index"] = 1
    feed_server.body = {"schema_version": 1, "observation": observation, "releases": [release]}
    data = FeedSet(
        record_id=s.record.id,
        endpoint=SecretStr(feed_server.origin + "/feed?token=private-fixture"),
        interval_seconds=60,
        permission_basis="owned",
        permission_reason=REASON,
        reviewed_at=now,
        permission_expires_at=now + timedelta(days=1),
        trust_release_metadata=True,
    )
    feed = await tracking.set_feed(data, None)
    watch = await tracking.set_watch(
        s.profile, WatchSet(feed_id=feed.id, title_id=s.title.id, automatic=True), s.current
    )
    await s.p.set_policy(
        s.profile,
        "anime",
        PolicySet(rules=PolicyRules(audio_mode="any_voice", automatic_enabled=True)),
        s.current,
    )
    return SimpleNamespace(
        s=s,
        t=tracking,
        feed=feed,
        watch=watch,
        data=data,
        settings=settings,
        db=db,
        server=feed_server,
        media_server=server,
        media=media,
    )


async def claim_for(t, kind, *, cooldown=True):
    model, oid, key = (
        (ProviderFeed, t.feed.id, "feed_id")
        if kind == "provider.poll"
        else (Watch, t.watch.id, "watch_id")
    )
    async with t.db.sessions.begin() as session:
        row = await session.get(model, oid, with_for_update=True)
        await t.t._job(session, row, kind, key)
        job = await session.get(Job, row.job_id)
        job.priority = 50
        if cooldown:
            await session.execute(
                update(ProviderBudget).values(
                    next_allowed_at=datetime.now(UTC) - timedelta(seconds=1)
                )
            )
    claim = await Queue(t.db, t.settings).claim(uuid.uuid4())
    assert claim.kind == kind
    return claim


async def poll(t):
    claim = await claim_for(t, "provider.poll")
    await Worker(t.db, t.settings).execute(claim)
    async with t.db.sessions() as session:
        job = await session.get(Job, claim.id)
        assert job.state == "succeeded", (job.error_code, job.state)
        return job.result


async def reconcile(t):
    claim = await claim_for(t, "tracker.reconcile", cooldown=False)
    await Worker(t.db, t.settings).execute(claim)
    async with t.db.sessions() as session:
        job = await session.get(Job, claim.id)
        assert job.state == "succeeded", (job.error_code, job.state)
        return job.result


async def count(t, model):
    async with t.db.sessions() as session:
        return await session.scalar(select(func.count()).select_from(model))


async def state(t):
    async with t.db.sessions() as session:
        return await session.get(TrackingEpisode, (t.watch.id, t.s.episode.id))


async def test_feed_to_automatic_verified_library_and_durable_inbox(tracker, client):
    t = tracker
    assert (await poll(t))["status"] == "updated"
    assert await count(t, HttpResource) == 1
    await reconcile(t)
    assert await count(t, Transfer) == 1
    claim = await Queue(t.db, t.settings).claim(uuid.uuid4())
    assert claim.kind == "http.download"
    await Worker(t.db, t.settings).execute(claim)
    await reconcile(t)
    row = await state(t)
    assert row.status == "downloaded", row.details
    assert not row.details["missing"]
    async with t.db.sessions() as session:
        asset = await session.scalar(select(LibraryAsset))
        assert (t.settings.download_library_dir / asset.relative_name).read_bytes() == t.media
    before = await count(t, Notification)
    await reconcile(t)
    assert await count(t, Transfer) == await count(t, LibraryAsset) == 1
    assert await count(t, Notification) == before
    response = await client.get(f"{PREFIX}/watches/{t.watch.id}/status", headers=t.s.headers)
    assert response.status_code == 200, response.text
    assert response.json()["missing_episode_ids"] == []
    inbox = await client.get(f"{PREFIX}/profiles/{t.s.profile}/notifications", headers=t.s.headers)
    kinds = [n["kind"] for n in inbox.json()]
    assert "download_completed" in kinds and "download_started" in kinds
    notification = inbox.json()[0]["id"]
    for _ in range(2):
        assert (
            await client.post(f"{PREFIX}/notifications/{notification}/read", headers=t.s.headers)
        ).status_code == 200
    unread = await client.get(
        f"{PREFIX}/profiles/{t.s.profile}/notifications?unread_only=true", headers=t.s.headers
    )
    assert notification not in [n["id"] for n in unread.json()]
    # No endpoint, signed resource, or raw manifest appears in durable SQL metadata.
    async with t.db.sessions() as session:
        for model in (Job, AuditEvent, DownloadPlan, ProviderFeed, Notification, ReleaseCandidate):
            rows = (await session.scalars(select(model))).all()
            dump = repr([r.__dict__ for r in rows])
            assert "private-fixture" not in dump and "fixture-only" not in dump


async def test_announced_is_not_available_then_published_and_304_deduplicates(tracker):
    t = tracker
    r = t.server.body["releases"][0]
    url, expiry = r.pop("url"), r.pop("url_expires_at")
    r["availability"] = "announced"
    await poll(t)
    await reconcile(t)
    assert (await state(t)).status == "announced"
    assert await count(t, Transfer) == 0
    r.update(
        availability="available",
        url=url,
        url_expires_at=expiry,
        observed_at=(datetime.now(UTC) + timedelta(seconds=2)).isoformat(),
    )
    t.server.etag = '"v2"'
    await poll(t)
    await reconcile(t)
    assert await count(t, Transfer) == 1
    async with t.db.sessions() as session:
        candidate = await session.scalar(select(ReleaseCandidate))
        version = candidate.version
    assert (await poll(t))["status"] == "not_modified"
    await reconcile(t)
    assert t.server.requests[-1]["If-None-Match"] == '"v2"'
    assert await count(t, Transfer) == await count(t, HttpResource) == 1
    async with t.db.sessions() as session:
        assert (await session.scalar(select(ReleaseCandidate))).version == version


@pytest.mark.parametrize("gate", ["watch", "policy", "permission", "evidence", "resource"])
async def test_automatic_download_gates(tracker, gate):
    t = tracker
    if gate == "watch":
        await t.t.set_watch(
            t.s.profile,
            WatchSet(feed_id=t.feed.id, title_id=t.s.title.id, version=1, automatic=False),
            t.s.current,
        )
    elif gate == "policy":
        await t.s.p.set_policy(
            t.s.profile,
            "anime",
            PolicySet(
                version=1, rules=PolicyRules(audio_mode="any_voice", automatic_enabled=False)
            ),
            t.s.current,
        )
    elif gate == "permission":
        await t.s.p.set_source(
            t.s.record.provider, SourcePermissionSet(version=1, reason=REASON), None
        )
    elif gate == "evidence":
        async with t.db.sessions.begin() as session:
            await session.execute(update(ProviderFeed).values(trust_release_metadata=False))
    else:
        t.server.body["releases"][0].pop("url")
        t.server.body["releases"][0].pop("url_expires_at")
    await poll(t)
    await reconcile(t)
    assert await count(t, Transfer) == 0


@pytest.mark.parametrize(
    "status,mode,code",
    [
        (429, "normal", "provider_backoff"),
        (503, "normal", "provider_backoff"),
        (302, "normal", "provider_http_rejected"),
        (200, "oversized", "provider_response_too_large"),
        (200, "trickle", "network_timeout"),
        (200, "invalid", "provider_invalid_manifest"),
    ],
)
async def test_provider_failure_is_bounded_and_isolated(tracker, status, mode, code):
    t = tracker
    t.server.status, t.server.mode = status, mode
    if mode == "invalid":
        t.server.body["unknown_secret"] = "never-log-this-secret"
    before = time.monotonic()
    result = await poll(t)
    assert time.monotonic() - before < 10
    assert result == {"status": "provider_unavailable", "error": code}
    await reconcile(t)
    assert await count(t, Transfer) == 0
    async with t.db.sessions() as session:
        feed = await session.get(ProviderFeed, t.feed.id)
        assert feed.failures == 1 and feed.error_code == code
        assert feed.next_check_at > datetime.now(UTC) + timedelta(seconds=100)
        if status in {429, 503}:
            assert feed.next_check_at >= feed.last_checked_at + timedelta(seconds=600)
        assert (await session.scalar(select(Notification.kind))) == "provider_unavailable"
    # Unrelated diagnostic work still executes in the same worker.
    from media_platform.schemas import JobCreate

    queue = Queue(t.db, t.settings)
    job = await queue.enqueue(
        JobCreate(kind="maintenance.ping", payload={}), "tracking-test", "isolated", t.s.user.id
    )
    await Worker(t.db, t.settings).execute(await queue.claim(uuid.uuid4()))
    async with t.db.sessions() as session:
        assert (await session.get(Job, job.id)).state == "succeeded"


async def test_identity_change_requires_review_and_unknown_episode_is_not_auto_mapped(tracker):
    t = tracker
    t.server.body["observation"]["titles"][0]["text"] = "A different original story"
    await poll(t)
    await reconcile(t)
    assert await count(t, Transfer) == await count(t, TrackingEpisode) == 0
    async with t.db.sessions() as session:
        assert (await session.get(ProviderFeed, t.feed.id)).pending_mappings == 1
        assert (await session.scalar(select(Notification.kind))) == "mapping_required"


async def test_new_episode_waits_for_manual_mapping_then_cached_feed_replays(tracker):
    t = tracker
    original = t.server.body["observation"]["episodes"][0]
    new = {**original, "source_episode_id": "new-episode", "number": "14"}
    t.server.body["observation"]["episodes"].append(new)
    release = t.server.body["releases"][0]
    release["source_episode_id"], release["release_id"] = "new-episode", "new-release"
    await poll(t)
    assert await count(t, HttpResource) == 0
    canonical = await t.s.cat.create_episode(
        t.s.part.id, EpisodeCreate(number=2, absolute_number=14), None
    )
    async with t.db.sessions() as session:
        record = await session.get(SourceRecord, t.s.record.id)
    await t.s.cat.set_episode_mapping(
        record.id,
        "new-episode",
        EpisodeMappingSet(
            episode_id=canonical.id,
            observation_revision=record.revision,
            mapping_version=1,
            reason=REASON,
        ),
        None,
    )
    assert (await poll(t))["status"] == "not_modified"
    assert await count(t, HttpResource) == 1
    await reconcile(t)
    assert await count(t, Transfer) == 1


async def test_expired_snapshot_is_rejected_and_conditional_cache_reset(tracker):
    t = tracker
    await poll(t)
    t.server.etag = '"v2"'
    r = t.server.body["releases"][0]
    r["observed_at"] = (datetime.now(UTC) - timedelta(hours=2)).isoformat()
    r["valid_until"] = r["url_expires_at"] = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    result = await poll(t)
    assert result["error"] == "provider_snapshot_expired"
    async with t.db.sessions() as session:
        feed = await session.get(ProviderFeed, t.feed.id)
        assert feed.etag is None


async def test_scheduler_concurrent_calls_do_not_duplicate_work(tracker):
    t = tracker
    totals = await asyncio.gather(*(t.t.schedule() for _ in range(4)))
    assert sum(totals) == 2
    assert await count(t, Job) == 2
    async with t.db.sessions() as session:
        assert set((await session.scalars(select(Job.kind))).all()) == {
            "provider.poll",
            "tracker.reconcile",
        }


async def test_committed_poll_replayed_after_worker_interruption_is_idempotent(tracker):
    t = tracker
    claim = await claim_for(t, "provider.poll")
    runner = ProviderRunner(t.db, t.settings)
    assert (await runner.run(t.feed.id, claim))["status"] == "updated"
    assert (await runner.run(t.feed.id, claim))["status"] == "already_applied"
    assert len(t.server.requests) == 1
    assert await count(t, HttpResource) == 1


async def test_expired_poll_lease_cannot_publish(tracker):
    t = tracker
    claim = await claim_for(t, "provider.poll")
    async with t.db.sessions.begin() as session:
        await session.execute(
            update(Job)
            .where(Job.id == claim.id)
            .values(lease_until=datetime.now(UTC) - timedelta(seconds=1))
        )
    with pytest.raises(DownloadError, match="lease_lost"):
        await ProviderRunner(t.db, t.settings).run(t.feed.id, claim)
    assert len(t.server.requests) == 0
    assert await count(t, HttpResource) == 0


async def test_disabled_feed_or_watch_fences_already_queued_jobs(tracker):
    t = tracker
    claim = await claim_for(t, "provider.poll")
    await t.t.feed_state(t.feed.id, FeedState(version=1, enabled=False), t.s.user.id)
    result = await ProviderRunner(t.db, t.settings).run(t.feed.id, claim)
    assert result["status"] == "inactive" and not t.server.requests
    watch_claim = await claim_for(t, "tracker.reconcile")
    await t.t.set_watch(
        t.s.profile,
        WatchSet(feed_id=t.feed.id, title_id=t.s.title.id, version=1, enabled=False),
        t.s.current,
    )
    assert (await t.t.reconcile(t.watch.id, watch_claim))["status"] == "inactive"


async def test_cancelled_transfer_is_not_recreated_by_tracking(tracker):
    t = tracker
    await poll(t)
    await reconcile(t)
    async with t.db.sessions() as session:
        transfer = await session.scalar(select(Transfer))
    await t.t.downloads.action(
        transfer.id, TransferAction(version=transfer.version, action="cancel"), t.s.current
    )
    await reconcile(t)
    assert await count(t, Transfer) == 1
    assert (await state(t)).status == "download_cancelled"


async def test_profile_isolation_and_shared_per_user_read_state(tracker, app, client):
    t = tracker
    await poll(t)
    await reconcile(t)
    other, headers = await account(app, client, "trackingreader", "admin")
    for suffix in (
        f"profiles/{t.s.profile}/watches",
        f"profiles/{t.s.profile}/notifications",
        f"watches/{t.watch.id}/status",
    ):
        assert (await client.get(f"{PREFIX}/{suffix}", headers=headers)).status_code == 404
        assert (await client.get(f"{PREFIX}/{suffix}")).status_code == 401
    async with t.db.sessions.begin() as session:
        session.add(ProfileMembership(profile_id=t.s.profile, user_id=other.id))
    inbox = await client.get(f"{PREFIX}/profiles/{t.s.profile}/notifications", headers=headers)
    nid = inbox.json()[0]["id"]
    assert (
        await client.post(f"{PREFIX}/notifications/{nid}/read", headers=headers)
    ).status_code == 200
    owner = await client.get(
        f"{PREFIX}/profiles/{t.s.profile}/notifications?unread_only=true", headers=t.s.headers
    )
    assert nid in [n["id"] for n in owner.json()]
    mutation = await client.put(
        f"{PREFIX}/profiles/{t.s.profile}/watches",
        headers=headers,
        json={
            "feed_id": str(t.feed.id),
            "title_id": str(t.s.title.id),
            "version": 1,
            "enabled": False,
        },
    )
    assert mutation.status_code == 404
    # Feed configuration is administrative and its returned representation omits private paths/URLs.
    assert (await client.get(PREFIX + "/feeds", headers=t.s.headers)).status_code == 403
    feeds = await client.get(PREFIX + "/feeds", headers=headers)
    assert feeds.status_code == 200 and "private-fixture" not in feeds.text
    assert "endpoint" not in feeds.text and "cache_name" not in feeds.text


def test_retry_after_date_and_delta():
    assert retry_delay("600") == 600
    assert retry_delay("bad") == retry_delay("-1") == 0
    assert retry_delay("Mon, 01 Jan 1990 00:00:00 GMT") == 0


async def test_new_source_episode_preserves_unchanged_release_evidence(tracker):
    t = tracker
    await poll(t)
    async with t.db.sessions() as session:
        old = await session.scalar(select(ReleaseCandidate))
        old_time, old_version = old.observed_at, old.version
    observation = t.server.body["observation"]
    observation["observed_at"] = (datetime.now(UTC) + timedelta(seconds=3)).isoformat()
    observation["episodes"].append(
        {**observation["episodes"][0], "source_episode_id": "next", "number": "14"}
    )
    t.server.etag = '"new-episode"'
    assert (await poll(t))["status"] == "updated"
    async with t.db.sessions() as session:
        candidate = await session.scalar(select(ReleaseCandidate))
        assert candidate.observed_at == old_time and candidate.version == old_version + 1
        record = await session.get(SourceRecord, t.s.record.id)
        assert candidate.binding["observation_revision"] == record.revision == 2
    await reconcile(t)
    assert await count(t, Transfer) == 1


async def test_partial_manifest_publication_rolls_back_on_later_invalid_release(tracker):
    t = tracker
    second = dict(t.server.body["releases"][0])
    second["release_id"], second["url"] = "second", "https://unconfigured.example/private"
    t.server.body["releases"].append(second)
    result = await poll(t)
    assert result["error"] == "origin_not_allowed"
    assert await count(t, HttpResource) == 0
    async with t.db.sessions() as session:
        candidate = await session.scalar(select(ReleaseCandidate))
        assert candidate.version == 1  # Original manual fixture, no partial publication.


async def test_provider_backoff_applies_to_other_feeds_and_configuration_changes(tracker):
    t = tracker
    t.server.status = 429
    await poll(t)
    observation = t.s.observation.model_copy(update={"source_id": "another-original-source"})
    record = await t.s.cat.ingest(observation, None)
    second = await t.t.set_feed(t.data.model_copy(update={"record_id": record.id}), None)
    await t.t.schedule()
    async with t.db.sessions() as session:
        assert (
            await session.scalar(
                select(func.count()).select_from(Job).where(Job.kind == "provider.poll")
            )
            == 1
        )
    t.feed = second
    claim = await claim_for(t, "provider.poll", cooldown=False)
    result = await ProviderRunner(t.db, t.settings).run(second.id, claim)
    assert result["status"] == "provider_cooldown" and len(t.server.requests) == 1
    # Reconfiguring the source does not reset the provider-wide deadline.
    await t.t.set_feed(t.data.model_copy(update={"record_id": record.id, "version": 1}), None)
    async with t.db.sessions() as session:
        budget = await session.get(ProviderBudget, t.s.record.provider)
        assert budget.next_allowed_at > datetime.now(UTC) + timedelta(seconds=550)


async def test_permission_expiry_and_owner_deactivation_stop_new_downloads(tracker):
    from media_platform.models import User

    t = tracker
    await poll(t)
    async with t.db.sessions.begin() as session:
        await session.execute(
            update(ProviderFeed).values(
                permission_expires_at=datetime.now(UTC) - timedelta(seconds=1)
            )
        )
    await reconcile(t)
    assert await count(t, Transfer) == 0
    async with t.db.sessions.begin() as session:
        await session.execute(
            update(ProviderFeed).values(permission_expires_at=datetime.now(UTC) + timedelta(days=1))
        )
        await session.execute(update(User).where(User.id == t.s.user.id).values(active=False))
    assert (await reconcile(t))["status"] == "inactive"
    assert await count(t, Transfer) == 0


async def test_low_storage_blocks_auto_queue_and_retries_without_partial_plan(tracker):
    t = tracker
    await poll(t)
    t.settings.download_free_margin_bytes = 10**18
    await reconcile(t)
    assert await count(t, Transfer) == await count(t, DownloadPlan) == 0
    assert (await state(t)).details["execution_blocked"] == "insufficient_storage"
    t.settings.download_free_margin_bytes = 0
    await reconcile(t)
    assert await count(t, Transfer) == await count(t, DownloadPlan) == 1


async def test_notification_mute_and_reconciliation_replay(tracker):
    t = tracker
    await t.t.set_watch(
        t.s.profile,
        WatchSet(
            feed_id=t.feed.id, title_id=t.s.title.id, version=1, automatic=True, notifications=False
        ),
        t.s.current,
    )
    await poll(t)
    claim = await claim_for(t, "tracker.reconcile", cooldown=False)
    await t.t.reconcile(t.watch.id, claim)
    await t.t.reconcile(t.watch.id, claim)
    assert await count(t, Transfer) == 1 and await count(t, Notification) == 0


async def test_poll_disabled_while_request_in_flight_cannot_publish(tracker, monkeypatch):
    t = tracker
    claim = await claim_for(t, "provider.poll")
    runner = ProviderRunner(t.db, t.settings)
    real_apply = runner.apply

    async def disable(*args):
        await t.t.feed_state(t.feed.id, FeedState(version=1, enabled=False), t.s.user.id)
        return await real_apply(*args)

    monkeypatch.setattr(runner, "apply", disable)
    assert (await runner.run(t.feed.id, claim))["status"] == "inactive"
    assert await count(t, HttpResource) == 0
