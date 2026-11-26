import asyncio
import json
import re
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select
from test_downloads import download as download
from test_downloads import media as media
from test_downloads import server as server
from test_planning import setup as setup
from test_telegram import bot as bot
from test_telegram import configure, message, pair
from test_telegram import linked as linked
from test_tracking import feed_server as feed_server
from test_tracking import tracker as tracker

from media_platform.backup import create, pg, restore_database, sql
from media_platform.catalogue_schemas import EpisodeCreate, MappingSet, SynopsisReview
from media_platform.chat_controls import ChatControls, parse_approval
from media_platform.chat_reads import parse_read
from media_platform.download_schemas import TransferAction
from media_platform.errors import AppError
from media_platform.models import (
    AuditEvent,
    AuthSession,
    ChatAction,
    ProfileMembership,
    ProviderFeed,
    SynopsisCandidate,
    TelegramBinding,
    TelegramEvent,
    TrackingEpisode,
    Transfer,
    User,
    Watch,
)
from media_platform.security import digest
from media_platform.telegram_worker import TelegramWorker
from media_platform.tracking_schemas import WatchSet


async def send(worker, bot, number, command):
    before = len(bot.sends)
    bot.updates = [message(number, command)]
    await worker.cycle()
    return [m["text"] for m in bot.sends[before:] if not m["text"].startswith("Media update:")][-1]


def approve(reply):
    return re.search(r"/approve [^\n]+", reply).group()


@pytest.fixture
async def cancellation(download, client, tmp_path, bot, db):
    d = download
    configure(d.settings, tmp_path, bot)
    worker = TelegramWorker(db, d.settings)
    await worker.connect()
    await pair(client, d.s.headers, d.s.profile, worker, bot)
    async with db.sessions() as session:
        binding = await session.scalar(select(TelegramBinding))
        principal = await worker.service.grant(session, binding)
    command = approve(await send(worker, bot, 2, f"/cancel {d.transfer.id} {d.transfer.version}"))
    parsed = parse_approval(command.split())[1]
    return SimpleNamespace(
        d=d,
        worker=worker,
        binding=binding,
        principal=principal,
        command=command,
        action_id=uuid.UUID(parsed["action_id"]),
        token_hash=parsed["token_hash"],
        service=ChatControls(db, d.settings),
    )


async def test_cancel_review_no_effect_and_duplicate_confirmation_is_idempotent(
    cancellation, bot, db
):
    c = cancellation
    token = c.command.split()[-1]
    async with db.sessions() as session:
        assert (await session.get(Transfer, c.d.transfer.id)).state == "queued"
        receipt = await session.get(ChatAction, c.action_id)
        assert receipt.state == "pending" and receipt.token_hash == digest(token)
        event = await session.get(TelegramEvent, receipt.event_id)
        assert event.reply is None and token not in json.dumps(event.payload)
    replies = await asyncio.gather(
        *[c.service.confirm(c.binding.id, c.action_id, c.token_hash, c.principal) for _ in range(2)]
    )
    assert replies[0] == replies[1] and "cancelled" in replies[0]
    assert "cancelled" in await send(c.worker, bot, 3, c.command)
    async with db.sessions() as session:
        assert (await session.get(Transfer, c.d.transfer.id)).version == c.d.transfer.version + 1
        assert (await session.get(ChatAction, c.action_id)).state == "executed"
        assert (
            await session.scalar(
                select(func.count())
                .select_from(AuditEvent)
                .where(AuditEvent.action == "download.cancel")
            )
            == 1
        )


@pytest.mark.parametrize("change", ["wrong_token", "expired", "version", "session", "membership"])
async def test_cancel_confirmation_fences_stale_and_revoked_reviews(cancellation, db, change):
    c = cancellation
    token_hash = c.token_hash
    if change == "wrong_token":
        token_hash = digest("wrong")
    elif change == "version":
        await c.d.d.action(
            c.d.transfer.id,
            TransferAction(action="pause", version=c.d.transfer.version),
            c.d.s.current,
        )
    else:
        async with db.sessions.begin() as session:
            if change == "expired":
                row = await session.get(ChatAction, c.action_id)
                row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
            elif change == "session":
                row = await session.get(AuthSession, c.binding.session_id)
                row.revoked_at = datetime.now(UTC)
            else:
                row = await session.get(
                    ProfileMembership, (c.binding.profile_id, c.binding.user_id)
                )
                await session.delete(row)
    with pytest.raises(AppError):
        await c.service.confirm(c.binding.id, c.action_id, token_hash, c.principal)
    async with db.sessions() as session:
        assert (await session.get(ChatAction, c.action_id)).state == "pending"
        assert (await session.get(Transfer, c.d.transfer.id)).state != "cancelled"


async def test_effect_and_confirmation_receipt_rollback_together(cancellation, db, monkeypatch):
    c = cancellation
    original = c.service.acquisition.downloads.action

    async def fail(*args, **kwargs):
        await original(*args, **kwargs)
        raise AppError(409, "fixture_failure", "Original fixture failure")

    monkeypatch.setattr(c.service.acquisition.downloads, "action", fail)
    with pytest.raises(AppError):
        await c.service.confirm(c.binding.id, c.action_id, c.token_hash, c.principal)
    async with db.sessions() as session:
        assert (await session.get(Transfer, c.d.transfer.id)).state == "queued"
        assert (await session.get(ChatAction, c.action_id)).state == "pending"
    monkeypatch.setattr(c.service.acquisition.downloads, "action", original)
    assert "cancelled" in await c.service.confirm(
        c.binding.id, c.action_id, c.token_hash, c.principal
    )


async def test_confirmation_replay_after_effect_and_bot_restart(cancellation, db, bot):
    c = cancellation
    await c.worker.service.accept(c.worker.key, message(3, c.command))
    async with db.sessions() as session:
        event = await session.scalar(
            select(TelegramEvent).where(TelegramEvent.event_key == "update:3")
        )
    await c.service.confirm(c.binding.id, c.action_id, c.token_hash, c.principal)
    restarted = TelegramWorker(db, c.d.settings)
    await restarted.connect()
    await restarted.cycle()
    async with db.sessions() as session:
        assert (await session.get(TelegramEvent, event.id)).state == "sent"
        assert (await session.get(Transfer, c.d.transfer.id)).version == c.d.transfer.version + 1


async def test_confirmation_cannot_cross_relinked_binding(cancellation, client, bot, db):
    c = cancellation
    await pair(client, c.d.s.headers, c.d.s.profile, c.worker, bot, number=3)
    reply = await send(c.worker, bot, 4, c.command)
    assert "not_found" in reply
    async with db.sessions() as session:
        assert (await session.get(Transfer, c.d.transfer.id)).state == "queued"


async def test_review_creation_and_outgoing_token_commit_together(cancellation, db):
    c = cancellation
    async with db.sessions() as session:
        row = await session.get(ChatAction, c.action_id)
        event = await session.get(TelegramEvent, row.event_id)
    # A repeated already-delivered review never rotates its token or creates a second receipt.
    await c.service.review(event.id, c.binding.id, "cancel", event.payload, c.principal)
    async with db.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(ChatAction)) == 1
        assert (await session.get(ChatAction, c.action_id)).token_hash == c.token_hash


@pytest.mark.parametrize("stale", [False, True])
async def test_watch_change_review_preserves_automatic_grant_and_checks_feed(
    tracker, bot, tmp_path, client, db, stale
):
    t = tracker
    configure(t.settings, tmp_path, bot)
    worker = TelegramWorker(db, t.settings)
    await worker.connect()
    await pair(client, t.s.headers, t.s.profile, worker, bot)
    command = approve(await send(worker, bot, 2, f"/unwatch {t.watch.id} 1"))
    async with db.sessions() as session:
        assert (await session.get(Watch, t.watch.id)).enabled
    if stale:
        async with db.sessions.begin() as session:
            feed = await session.get(ProviderFeed, t.feed.id)
            feed.version += 1
    reply = await send(worker, bot, 3, command)
    assert ("chat_review_stale" if stale else "enabled False") in reply
    async with db.sessions() as session:
        watch = await session.get(Watch, t.watch.id)
        assert watch.enabled is stale and watch.automatic
        assert watch.version == (1 if stale else 2)


async def test_read_commands_are_scoped_and_storage_is_admin_only(linked, bot, db):
    s = linked
    assert "database available" in await send(s.worker, bot, 2, "/health")
    assert "not enrolled" in await send(s.worker, bot, 3, "/storage")
    async with db.sessions.begin() as session:
        user = await session.get(User, s.binding.user_id)
        user.role = "member"
    assert "forbidden" in await send(s.worker, bot, 4, "/storage")
    assert "No matching episodes" in await send(s.worker, bot, 5, "/missing")
    async with db.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(ChatAction)) == 0


async def test_storage_reply_fenced_by_role_change_before_delivery(linked, db):
    s = linked
    await s.worker.service.accept(s.worker.key, message(2, "/storage"))
    async with db.sessions() as session:
        event = await session.scalar(
            select(TelegramEvent).where(TelegramEvent.event_key == "update:2")
        )
    await s.worker.service.process(event.id)
    async with db.sessions.begin() as session:
        user = await session.get(User, s.binding.user_id)
        user.role = "member"
    assert await s.worker.service.claim_delivery(event.id) is None
    async with db.sessions() as session:
        event = await session.get(TelegramEvent, event.id)
        assert event.state == "dropped" and event.reply is None


async def test_synopsis_hidden_reviewed_paginated_and_stale_mapping_rejected(
    setup, bot, settings, tmp_path, client, db
):
    s = setup
    configure(settings, tmp_path, bot)
    worker = TelegramWorker(db, settings)
    await worker.connect()
    await pair(client, s.headers, s.profile, worker, bot)
    assert "No current reviewed" in await send(worker, bot, 2, f"/synopsis {s.title.id} reveal")
    async with db.sessions.begin() as session:
        english = await session.scalar(
            select(SynopsisCandidate).where(
                SynopsisCandidate.record_id == s.record.id, SynopsisCandidate.language == "en"
            )
        )
        english.text = "Original English synopsis. " + "An original scene unfolds. " * 110
    await s.cat.review_synopsis(
        english.id, SynopsisReview(review="verified_english", version=1), None
    )
    hidden = await send(worker, bot, 3, f"/synopsis {s.title.id}")
    assert "hidden" in hidden and english.text not in hidden
    shown = await send(worker, bot, 4, f"/synopsis {s.title.id} reveal")
    assert english.text[:1200] in shown and english.attribution[:300] in shown
    assert len(shown.encode("utf-16-le")) // 2 < 4096
    recovered = ""
    for index, offset in enumerate(range(0, len(english.text), 1200), start=6):
        page = await send(worker, bot, index, f"/synopsis {s.title.id} reveal {offset}")
        chunk = page.split("synopsis\n", 1)[1].split("\nSource:", 1)[0]
        recovered += chunk
        assert len(page.encode("utf-16-le")) // 2 < 4096
    assert recovered == english.text
    await s.cat.set_mapping(
        s.record.id,
        MappingSet(
            state="rejected",
            version=1,
            observation_revision=1,
            reason="Original test rejects mapping",
        ),
        None,
    )
    assert "No current reviewed" in await send(worker, bot, 20, f"/synopsis {s.title.id} reveal")


async def test_episode_pagination_excludes_other_profile_and_unmonitored(
    tracker, bot, tmp_path, client, db
):
    t = tracker
    configure(t.settings, tmp_path, bot)
    worker = TelegramWorker(db, t.settings)
    await worker.connect()
    await pair(client, t.s.headers, t.s.profile, worker, bot)
    other = (
        await client.post("/api/v1/profiles", headers=t.s.headers, json={"name": "Other profile"})
    ).json()["id"]
    foreign = await t.t.set_watch(
        uuid.UUID(other), WatchSet(feed_id=t.feed.id, title_id=t.s.title.id), t.s.current
    )
    episodes = [
        await t.s.cat.create_episode(t.s.part.id, EpisodeCreate(number=n), None)
        for n in range(2, 10)
    ]
    async with db.sessions.begin() as session:
        for index, episode in enumerate(episodes):
            session.add(
                TrackingEpisode(
                    watch_id=foreign.id if index == 7 else t.watch.id,
                    episode_id=episode.id,
                    status="announced",
                    details={
                        "missing": True,
                        "announced": True,
                        "available": False,
                        "monitored": index != 6,
                    },
                    updated_at=datetime.now(UTC),
                )
            )
    first = await send(worker, bot, 2, "/missing")
    second = await send(worker, bot, 3, "/missing 5")
    assert all(str(e.id) in first for e in episodes[:5])
    assert "/missing 5" in first and str(episodes[5].id) in second
    assert not any(str(e.id) in first + second for e in episodes[6:])
    assert all(str(e.id) not in second for e in episodes[:5])


async def test_populated_control_history_refuses_lossy_downgrade(cancellation):
    from alembic import command

    from media_platform.migrate import migration_config

    with pytest.raises(RuntimeError, match="Chat action history exists"):
        await asyncio.to_thread(
            command.downgrade, migration_config(cancellation.d.settings), "0011_assistant"
        )


async def test_episode_views_filter_profile_availability_monitoring_and_mapping(
    tracker, bot, tmp_path, client, db
):
    t = tracker
    configure(t.settings, tmp_path, bot)
    worker = TelegramWorker(db, t.settings)
    await worker.connect()
    await pair(client, t.s.headers, t.s.profile, worker, bot)
    async with db.sessions.begin() as session:
        session.add(
            TrackingEpisode(
                watch_id=t.watch.id,
                episode_id=t.s.episode.id,
                status="announced",
                details={"missing": True, "announced": True, "available": False, "monitored": True},
                updated_at=datetime.now(UTC),
            )
        )
    for n, command in ((2, "/missing"), (3, "/upcoming")):
        result = await send(worker, bot, n, command)
        assert str(t.s.episode.id) in result and "Last checked" in result
    async with db.sessions.begin() as session:
        row = await session.get(TrackingEpisode, (t.watch.id, t.s.episode.id))
        row.details = {**row.details, "available": True}
    assert "No matching episodes" in await send(worker, bot, 4, "/upcoming")
    await t.s.cat.set_mapping(
        t.s.record.id,
        MappingSet(
            state="rejected",
            version=1,
            observation_revision=1,
            reason="Original test rejects mapping",
        ),
        None,
    )
    assert "No matching episodes" in await send(worker, bot, 5, "/missing")


async def test_restore_invalidates_action_tokens(cancellation, tmp_path):
    c = cancellation
    config = tmp_path / "config.toml"
    config.write_text("database_url = " + json.dumps(c.d.settings.database_url.get_secret_value()))
    config.chmod(0o600)
    parent = tmp_path / "backups"
    parent.mkdir(mode=0o700)
    bundle = create(c.d.settings, config, parent)["backup"]
    from pathlib import Path

    from pydantic import SecretStr
    from sqlalchemy.engine import make_url

    name = "chat_restore_" + uuid.uuid4().hex
    pg(c.d.settings, "createdb", [name])
    target = c.d.settings.model_copy(
        update={
            "database_url": SecretStr(
                make_url(c.d.settings.database_url.get_secret_value())
                .set(database=name)
                .render_as_string(hide_password=False)
            )
        }
    )
    try:
        restore_database(Path(bundle), target)
        assert (
            sql(
                target,
                "SELECT count(*) FROM chat_actions WHERE state='invalidated' AND token_hash IS NULL AND result IS NULL",
            )
            == "1"
        )
    finally:
        pg(c.d.settings, "dropdb", [name])


@pytest.mark.parametrize(
    "command",
    [
        "/missing -1",
        "/upcoming 100001",
        "/synopsis bad reveal",
        "/approve bad token",
        "/storage extra",
    ],
)
def test_new_parser_rejects_malformed_commands(command):
    assert parse_read(command.split()) is None and parse_approval(command.split()) is None
