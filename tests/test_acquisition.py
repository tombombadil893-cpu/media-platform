import asyncio
import hashlib
import json
import re
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from pydantic import SecretStr
from sqlalchemy import func, select, update
from test_api import PASSWORD, account
from test_downloads import media as media
from test_downloads import server as server
from test_planning import setup as setup
from test_telegram import bot as bot
from test_telegram import configure, message, pair
from test_tracking import feed_server as feed_server
from test_tracking import tracker as tracker

from media_platform.acquisition import Acquisition
from media_platform.acquisition_chat import parse
from media_platform.acquisition_schemas import DiscoverySearch, Selection
from media_platform.catalogue_schemas import TitleCreate
from media_platform.discovery import discover, run_search, search_results
from media_platform.download_schemas import ResourceCreate, TransferAction
from media_platform.errors import AppError
from media_platform.models import (
    DownloadPlan,
    Job,
    ProviderFeed,
    TelegramEvent,
    Transfer,
    Watch,
)
from media_platform.planning_schemas import PolicyRules, PolicySet, SourcePermissionSet
from media_platform.provider_http import Fetch, ProviderError
from media_platform.security import digest
from media_platform.telegram_worker import TelegramWorker


@pytest.fixture
async def ready(setup, app, settings, tmp_path, media, server):
    s = setup
    settings.download_staging_dir = tmp_path / "staging"
    settings.download_library_dir = tmp_path / "library"
    settings.download_origins = [server.origin]
    settings.download_allow_loopback_http = True
    settings.download_free_margin_bytes = 0
    await app.state.downloads.init_storage()
    s.data = s.data.model_copy(
        update={
            "version": 1,
            "observed_at": s.data.observed_at + timedelta(seconds=1),
            "content_sha256": hashlib.sha256(media).hexdigest(),
            "container": "mkv",
            "size_bytes": len(media),
            "audio": [s.data.audio[0].model_copy(update={"stream_index": 1})],
        }
    )
    s.candidate = await s.p.ingest_release(s.data, None)
    resource = await app.state.downloads.add_resource(
        ResourceCreate(
            candidate_id=s.candidate.id,
            candidate_version=s.candidate.version,
            url=SecretStr(server.origin + "/fixture?signature=synthetic-secret"),
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        ),
        None,
    )
    return SimpleNamespace(
        s=s,
        resource=resource,
        service=Acquisition(app.state.db, settings),
        prefix=f"/api/v1/acquisition/profiles/{s.profile}",
    )


async def selected(r, key="test-selection"):
    value = await r.service.select(
        r.s.profile,
        Selection(episode_id=r.s.episode.id, candidate_id=r.s.candidate.id),
        key,
        r.s.current,
    )
    plan = value["plan"]
    challenge = await r.service.challenge(
        r.s.profile, uuid.UUID(plan["id"]), plan["version"], r.s.current
    )
    return challenge


async def test_search_keeps_ambiguity_and_parts_explicit(ready, client):
    r = ready
    other = await r.s.cat.create_title(
        TitleCreate(name=r.s.title.name, kind="anime", format="series", year=2000), None
    )
    result = await client.post(
        r.prefix + "/search", headers=r.s.headers, json={"query": r.s.title.name}
    )
    assert result.status_code == 200, result.text
    assert {c["title"]["id"] for c in result.json()["candidates"]} == {
        str(other.id),
        str(r.s.title.id),
    }
    assert result.json()["automatic_match"] is False
    detail = await client.get(r.prefix + f"/titles/{r.s.title.id}", headers=r.s.headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()["episodes"][0]["part"] == "Second cour"
    assert detail.json()["episodes"][0]["id"] == str(r.s.episode.id)
    options = await client.get(
        r.prefix + f"/episodes/{r.s.episode.id}/options", headers=r.s.headers
    )
    assert options.status_code == 200
    candidate = options.json()["candidates"][0]
    assert candidate["audio"]["group"]["name"] == "Original Fixture Voices"
    assert candidate["quality"]["resolution"] == 1080


async def test_api_confirmation_atomic_and_duplicate_safe(ready, client, db):
    r = ready
    response = await client.post(
        r.prefix + "/selections",
        headers={**r.s.headers, "Idempotency-Key": "chosen"},
        json={"episode_id": str(r.s.episode.id), "candidate_id": str(r.s.candidate.id)},
    )
    assert response.status_code == 201, response.text
    plan = response.json()["plan"]
    async with db.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(Transfer)) == 0
    path = r.prefix + f"/plans/{plan['id']}"
    response = await client.post(
        path + "/challenge", headers=r.s.headers, json={"version": plan["version"]}
    )
    assert response.status_code == 200, response.text
    challenge = response.json()
    payload = {"version": challenge["version"], "token": challenge["token"]}
    replies = await asyncio.gather(
        *(client.post(path + "/confirm", headers=r.s.headers, json=payload) for _ in range(2))
    )
    assert all(x.status_code == 200 for x in replies), [x.text for x in replies]
    assert replies[0].json()["id"] == replies[1].json()["id"]
    async with db.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(Transfer)) == 1
        assert await session.scalar(select(func.count()).select_from(Job)) == 1
        row = await session.get(DownloadPlan, uuid.UUID(plan["id"]))
        assert row.state == "authorized" and row.token_hash is None


async def test_missing_resource_does_not_consume_confirmation(ready, db):
    r = ready
    challenge = await selected(r)
    from media_platform.models import HttpResource

    async with db.sessions.begin() as session:
        await session.execute(
            update(HttpResource).values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
    with pytest.raises(AppError) as error:
        await r.service.confirm(
            r.s.profile, challenge.plan_id, challenge.version, digest(challenge.token), r.s.current
        )
    assert error.value.code == "resource_unavailable"
    async with db.sessions() as session:
        plan = await session.get(DownloadPlan, challenge.plan_id)
        assert plan.state == "proposed" and plan.token_hash
        assert await session.scalar(select(func.count()).select_from(Transfer)) == 0


@pytest.mark.parametrize(
    "change",
    [
        "policy",
        "permission",
        "expired",
        "other_user",
        "wrong_session",
        "wrong_profile",
        "wrong_token",
    ],
)
async def test_stale_or_unowned_confirmation_cannot_queue(ready, app, client, db, change):
    r = ready
    challenge = await selected(r)
    profile, current = r.s.profile, r.s.current
    token_hash = digest(challenge.token)
    if change == "policy":
        await r.s.p.set_policy(
            profile,
            "anime",
            PolicySet(rules=PolicyRules(audio_mode="any_voice", resolutions=[720])),
            current,
        )
    elif change == "permission":
        await r.s.p.set_source(
            r.s.record.provider,
            SourcePermissionSet(version=1, allow_http=False, reason="Revoked fixture permission"),
            None,
        )
    elif change == "expired":
        async with db.sessions.begin() as session:
            await session.execute(
                update(DownloadPlan).values(
                    token_expires_at=datetime.now(UTC) - timedelta(seconds=1)
                )
            )
    elif change == "other_user":
        _, headers = await account(app, client, "unrelated", "member")
        current = await app.state.security.authenticate(headers["Authorization"][7:])
    elif change == "wrong_session":
        login = await client.post(
            "/api/v1/auth/login", json={"username": "planowner", "password": PASSWORD}
        )
        current = await app.state.security.authenticate(login.json()["access_token"])
    elif change == "wrong_token":
        token_hash = digest("a" * 43)
    else:
        response = await client.post(
            "/api/v1/profiles", headers=r.s.headers, json={"name": "Other profile"}
        )
        profile = uuid.UUID(response.json()["id"])
    with pytest.raises(AppError):
        await r.service.confirm(profile, challenge.plan_id, challenge.version, token_hash, current)
    async with db.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(Transfer)) == 0


async def test_competing_selections_and_cancelled_transfer_are_not_replaced(ready, db):
    r = ready
    first, second = await selected(r, "first"), await selected(r, "second")
    rows = await asyncio.gather(
        *(
            r.service.confirm(r.s.profile, c.plan_id, c.version, digest(c.token), r.s.current)
            for c in (first, second)
        )
    )
    assert rows[0].id == rows[1].id
    await r.service.downloads.action(
        rows[0].id, TransferAction(version=rows[0].version, action="cancel"), r.s.current
    )
    result = await r.service.select(
        r.s.profile,
        Selection(episode_id=r.s.episode.id, candidate_id=r.s.candidate.id),
        "third",
        r.s.current,
    )
    assert result["existing_transfer"]["state"] == "cancelled"
    async with db.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(Transfer)) == 1


async def test_strict_dub_selection_stays_blocked(ready):
    r = ready
    from media_platform.planning_schemas import GroupCreate

    other = await r.s.p.create_group(GroupCreate(name="Unavailable fixture voices"), None)
    await r.s.p.set_policy(
        r.s.profile,
        "anime",
        PolicySet(rules=PolicyRules(audio_mode="preferred_only", preferred_group_id=other.id)),
        r.s.current,
    )
    result = await r.service.select(
        r.s.profile,
        Selection(episode_id=r.s.episode.id, candidate_id=r.s.candidate.id),
        "strict",
        r.s.current,
    )
    assert result["plan"]["state"] == "blocked"


async def test_chat_review_confirmation_replay_and_redaction(
    ready, bot, settings, tmp_path, client, db
):
    r = ready
    configure(settings, tmp_path, bot)
    worker = TelegramWorker(db, settings)
    await worker.connect()
    await pair(client, r.s.headers, r.s.profile, worker, bot)
    bot.updates = [message(2, f"/select {r.s.episode.id} {r.s.candidate.id}")]
    await worker.cycle()
    review = bot.sends[-1]["text"]
    assert (
        "Original planning story" in review
        and "Second cour" in review
        and "No transfer starts" in review
    )
    command = re.search(r"/confirm [^\n]+", review).group()
    token = command.split()[-1]
    bot.updates = [message(3, command)]
    await worker.cycle()
    # Simulate a crash after the effect, before the command receipt is persisted.
    async with db.sessions.begin() as session:
        event = await session.scalar(
            select(TelegramEvent).where(TelegramEvent.event_key == "update:3")
        )
        assert token not in json.dumps(event.payload)
        event.state, event.reply = "pending", None
    await worker.cycle()
    bot.updates = [message(4, command), message(5, f"/select {r.s.episode.id} {r.s.candidate.id}")]
    await worker.cycle()
    assert "Existing download preserved" in bot.sends[-1]["text"]
    async with db.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(Transfer)) == 1
        assert await session.scalar(select(func.count()).select_from(Job)) == 1
        events = (await session.scalars(select(TelegramEvent))).all()
        assert all(
            token not in json.dumps(e.payload) and token not in (e.reply or "") for e in events
        )


async def test_watch_controls_versioned_and_profile_scoped(tracker, client, app, db):
    t = tracker
    prefix = f"/api/v1/acquisition/profiles/{t.s.profile}"
    response = await client.get(prefix + "/watches", headers=t.s.headers)
    assert response.status_code == 200 and response.json()[0]["id"] == str(t.watch.id)
    path = prefix + f"/watches/{t.watch.id}"
    response = await client.patch(
        path, headers=t.s.headers, json={"version": t.watch.version, "enabled": False}
    )
    assert response.status_code == 200 and response.json()["enabled"] is False
    response = await client.patch(
        path, headers=t.s.headers, json={"version": t.watch.version, "enabled": True}
    )
    assert response.status_code == 409
    response = await client.patch(
        path,
        headers=t.s.headers,
        json={"version": t.watch.version + 1, "monitoring_mode": "future_only"},
    )
    assert response.status_code == 200 and response.json()["enabled"] is False
    other = await client.post(
        "/api/v1/profiles", headers=t.s.headers, json={"name": "Other watch profile"}
    )
    response = await client.patch(
        f"/api/v1/acquisition/profiles/{other.json()['id']}/watches/{t.watch.id}",
        headers=t.s.headers,
        json={"version": t.watch.version + 2, "enabled": True},
    )
    assert response.status_code == 404
    async with db.sessions() as session:
        assert (await session.get(Watch, t.watch.id)).enabled is False


async def test_chat_add_watch_is_notify_only_and_replays_do_not_duplicate(
    tracker, bot, settings, tmp_path, client, db
):
    t = tracker
    profile = (
        await client.post("/api/v1/profiles", headers=t.s.headers, json={"name": "Chat watch"})
    ).json()["id"]
    configure(settings, tmp_path, bot)
    worker = TelegramWorker(db, settings)
    await worker.connect()
    await pair(client, t.s.headers, profile, worker, bot)
    command = f"/watch {t.feed.id} {t.s.title.id} future_only"
    bot.updates = [message(2, command)]
    await worker.cycle()
    assert "automatic off" in bot.sends[-1]["text"]
    async with db.sessions() as session:
        assert not await session.scalar(select(Watch).where(Watch.profile_id == uuid.UUID(profile)))
    approval = re.search(r"/approve [^\n]+", bot.sends[-1]["text"]).group()
    bot.updates = [message(3, approval)]
    await worker.cycle()
    bot.updates = [message(3, approval), message(4, approval)]
    await worker.cycle()
    async with db.sessions() as session:
        rows = (
            await session.scalars(select(Watch).where(Watch.profile_id == uuid.UUID(profile)))
        ).all()
        assert len(rows) == 1 and rows[0].automatic is False
        assert rows[0].monitoring_mode == "future_only"
        assert await session.scalar(select(func.count()).select_from(Transfer)) == 0


async def test_remote_title_link_never_uses_name_similarity(ready, monkeypatch):
    r = ready
    from media_platform.catalogue_schemas import MappingSet

    record = await r.s.cat.ingest(
        r.s.observation.model_copy(update={"provider": "aniliberty", "source_id": "42"}), None
    )
    await r.s.cat.set_mapping(
        record.id,
        MappingSet(
            state="confirmed",
            title_id=r.s.title.id,
            part_id=r.s.part.id,
            observation_revision=1,
            version=0,
            reason="Explicit fixture identity review",
        ),
        None,
    )

    async def remote(*args):
        return search_results([{"id": i, "name": {"main": r.s.title.name}} for i in (42, 43)])

    monkeypatch.setattr("media_platform.discovery.discover", remote)
    result = await r.service.search(
        r.s.profile, DiscoverySearch(query=r.s.title.name, provider="aniliberty"), r.s.current
    )
    assert result["results"][0]["title_id"] == str(r.s.title.id)
    assert result["results"][1]["title_id"] is None
    assert all(x["acquisition_ready"] is False for x in result["results"])


def test_chat_parser_does_not_persist_secrets_or_guess():
    token = "a" * 43
    kind, payload = parse(["/confirm", str(uuid.uuid4()), "2", token])
    assert kind == "acq_confirm" and payload["token_hash"] == digest(token)
    assert token not in json.dumps(payload)
    assert parse(["download", "anything"]) is None
    assert parse(["/provider", "https://private.example/token"]) is None
    assert (
        parse(["/watch", str(uuid.uuid4()), str(uuid.uuid4()), "future_only"])[1]["automatic"]
        is False
    )


def test_remote_results_are_bounded_and_not_identity_or_download_authority():
    result = search_results(
        [
            {
                "id": 42,
                "name": {"main": "Original story"},
                "year": 2026,
                "url": "https://private.example/secret",
                "episodes": ["secret"],
            }
        ]
    )
    assert result["results"][0]["acquisition_ready"] is False
    assert "secret" not in json.dumps(result)
    for bad in (
        {"data": []},
        [{"id": True, "name": {"main": "bad"}}],
        [{"id": 1, "name": {"main": "https://private.example/token"}}],
    ):
        with pytest.raises(ProviderError):
            search_results(bad)


async def test_discovery_child_unconfigured_fails_without_external_access(settings, db):
    with pytest.raises(AppError) as error:
        await discover(settings, "Original story")
    assert error.value.code == "provider_search_not_configured"


async def test_discovery_budget_and_permission_gate(tracker, db, monkeypatch):
    t = tracker
    async with db.sessions.begin() as session:
        await session.execute(
            update(ProviderFeed).values(provider="aniliberty", adapter="aniliberty_v1")
        )
    calls = []

    def fixture_fetch(*args, **kwargs):
        calls.append(args[0])
        return Fetch(b'[{"id":42,"name":{"main":"Original fixture"},"year":2026}]', None, None)

    monkeypatch.setattr("media_platform.discovery.fetch", fixture_fetch)
    result = await run_search(db, t.settings, "Original fixture")
    assert result["results"][0]["release_id"] == 42 and len(calls) == 1
    with pytest.raises(ProviderError, match="provider_cooldown"):
        await run_search(db, t.settings, "Original fixture")
    async with db.sessions.begin() as session:
        await session.execute(update(ProviderFeed).values(enabled=False))
    with pytest.raises(ProviderError, match="provider_search_not_configured"):
        await run_search(db, t.settings, "Original fixture")
    assert len(calls) == 1
