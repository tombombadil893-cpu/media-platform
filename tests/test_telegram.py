import asyncio
import json
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import SecretStr, ValidationError
from sqlalchemy import func, select, update
from sqlalchemy.engine import make_url
from test_api import account
from test_downloads import download as download
from test_downloads import media as media
from test_downloads import server as server
from test_planning import setup as setup
from test_tracking import feed_server as feed_server
from test_tracking import tracker as tracker

from media_platform.backup import create, pg, restore_database, sql
from media_platform.integration_config import IntegrationError, TelegramSettings, credential
from media_platform.models import (
    AuthSession,
    Notification,
    NotificationRead,
    ProfileMembership,
    TelegramBinding,
    TelegramEvent,
    TelegramPairing,
    Transfer,
    User,
)
from media_platform.security import digest
from media_platform.telegram_worker import BotAPI, TelegramWorker, run_telegram

PREFIX = "/api/v1/integrations/telegram"
TOKEN = "123456:original_synthetic_test_token_123456"


def message(number, body, remote=111, **changes):
    return {
        "update_id": number,
        "message": {
            "message_id": number + 1,
            "date": int(time.time()),
            "from": {"id": remote, "is_bot": False},
            "chat": {"id": remote, "type": "private"},
            "text": body,
            **changes,
        },
    }


@pytest.fixture
def bot():
    state = SimpleNamespace(
        updates=[], requests=[], sends=[], mode="normal", webhook="", identity=123456
    )

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            method = self.path.rsplit("/", 1)[-1]
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            state.requests.append((method, payload))
            status = 200
            if method == "getMe":
                result = {"id": state.identity, "is_bot": True}
            elif method == "getWebhookInfo":
                result = {"url": state.webhook}
            elif method == "getUpdates":
                result = [u for u in state.updates if u["update_id"] >= payload["offset"]]
            elif method == "answerCallbackQuery":
                result = True
            else:
                state.sends.append(payload)
                result = {"message_id": len(state.sends)}
                if state.mode == "disconnect":
                    self.close_connection = True
                    return
                if state.mode == "rate":
                    status = 429
                if state.mode == "redirect":
                    status = 302
            body = json.dumps(
                {"ok": True, "result": result}
                if status == 200
                else {
                    "ok": False,
                    "error_code": status,
                    "parameters": {"retry_after": 1},
                }
            ).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            if status == 302:
                self.send_header("Location", state.origin + "/stolen")
            self.end_headers()
            self.wfile.write(body)

    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    http.daemon_threads = True
    state.origin = f"http://127.0.0.1:{http.server_port}"
    thread = threading.Thread(target=http.serve_forever, daemon=True)
    thread.start()
    yield state
    http.shutdown()
    http.server_close()
    thread.join(timeout=3)


def configure(settings, tmp_path, bot):
    secret = tmp_path / "bot.secret"
    secret.write_text(TOKEN)
    secret.chmod(0o600)
    settings.telegram = TelegramSettings(
        enabled=True,
        base_url=bot.origin,
        credential_file=secret,
        allow_loopback_http=True,
        poll_seconds=1,
    )
    return secret


async def pair(client, headers, profile, worker, bot, remote=111, number=1):
    response = await client.post(f"{PREFIX}/profiles/{profile}/pairing", headers=headers)
    assert response.status_code == 201, response.text
    code = response.json()["code"]
    bot.updates = [message(number, "/link " + code, remote)]
    await worker.cycle()
    return code


@pytest.fixture
async def linked(app, client, db, settings, tmp_path, bot):
    user, headers = await account(app, client)
    profile = (
        await client.post("/api/v1/profiles", headers=headers, json={"name": "Bot fixture"})
    ).json()["id"]
    secret = configure(settings, tmp_path, bot)
    worker = TelegramWorker(db, settings)
    await worker.connect()
    code = await pair(client, headers, profile, worker, bot)
    async with db.sessions() as session:
        binding = await session.scalar(select(TelegramBinding))
    return SimpleNamespace(
        user=user,
        headers=headers,
        profile=profile,
        worker=worker,
        code=code,
        binding=binding,
        secret=secret,
    )


async def test_defaults_do_not_connect_or_require_credentials(settings, monkeypatch):
    assert settings.telegram.base_url is settings.gemini.base_url is None
    assert not settings.telegram.enabled and not settings.gemini.enabled

    def forbidden(*args, **kwargs):
        raise AssertionError("Disabled integration attempted I/O")

    monkeypatch.setattr(BotAPI, "__init__", forbidden)
    monkeypatch.setattr("media_platform.telegram_worker.Database", forbidden)
    await run_telegram(settings)


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://example.com",
        "https://a:b@example.com",
        "https://example.com/?key=secret",
        "https://example.com/#secret",
        "https://example.com/../bot",
    ],
)
def test_connection_rejects_unsafe_endpoints(endpoint):
    with pytest.raises(ValidationError):
        TelegramSettings(base_url=endpoint)


@pytest.mark.parametrize("damage", ["mode", "symlink", "hardlink", "invalid", "missing"])
def test_private_credentials_fail_closed(settings, tmp_path, bot, damage):
    secret = configure(settings, tmp_path, bot)
    if damage == "mode":
        secret.chmod(0o644)
    elif damage == "symlink":
        secret.rename(tmp_path / "original")
        secret.symlink_to(tmp_path / "original")
    elif damage == "hardlink":
        (tmp_path / "other").hardlink_to(secret)
    elif damage == "invalid":
        secret.write_text("not a bot credential")
    else:
        secret.unlink()
    with pytest.raises(IntegrationError):
        credential(settings.telegram, telegram=True)
    assert bot.requests == []


async def test_link_is_single_use_and_secret_free(linked, client, db, bot, caplog):
    t = linked
    async with db.sessions() as session:
        code = await session.scalar(select(TelegramPairing))
        assert code.code_hash == digest(t.code) and code.consumed_at is not None
    bot.updates = [message(2, "/link " + t.code, remote=222)]
    await t.worker.cycle()
    assert len(bot.sends) == 1
    response = await client.get(PREFIX + "/bindings", headers=t.headers)
    assert len(response.json()) == 1 and response.json()[0]["active"]
    receipts = await client.get(PREFIX + "/deliveries", headers=t.headers)
    assert receipts.json()[0]["state"] == "sent"
    assert TOKEN not in response.text + receipts.text + caplog.text
    assert t.code not in response.text + receipts.text + caplog.text
    async with db.sessions() as session:
        event = await session.scalar(select(TelegramEvent))
        assert event.reply is None and t.code not in json.dumps(event.payload)


async def test_private_chat_only_and_unlinked_users_silent(linked, bot, db):
    t = linked
    bot.updates = [
        message(2, "/downloads", chat={"id": -123, "type": "group"}),
        message(3, "/downloads", remote=222),
        message(4, "/downloads", forward_origin={"type": "user"}),
        message(5, "/downloads", date=int(time.time()) - 1000),
    ]
    await t.worker.cycle()
    assert len(bot.sends) == 1
    async with db.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(TelegramEvent)) == 1


async def test_pairing_expiry_and_issuing_session_revocation(
    app, client, db, settings, tmp_path, bot
):
    user, headers = await account(app, client)
    profile = (
        await client.post("/api/v1/profiles", headers=headers, json={"name": "Expired"})
    ).json()["id"]
    configure(settings, tmp_path, bot)
    worker = TelegramWorker(db, settings)
    await worker.connect()
    response = await client.post(f"{PREFIX}/profiles/{profile}/pairing", headers=headers)
    code = response.json()["code"]
    await client.post("/api/v1/auth/logout", headers=headers)
    bot.updates = [message(1, "/link " + code)]
    await worker.cycle()
    assert not bot.sends
    async with db.sessions.begin() as session:
        await session.execute(
            update(TelegramPairing).values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
    bot.updates = [message(2, "/link " + code)]
    await worker.cycle()
    assert not bot.sends


@pytest.mark.parametrize("revoke", ["unlink", "session", "account", "membership"])
async def test_revocation_stops_queued_and_future_messages(linked, bot, client, db, revoke):
    t = linked
    await t.worker.service.accept(t.worker.key, message(2, "/downloads"))
    if revoke == "unlink":
        assert (
            await client.delete(f"{PREFIX}/bindings/{t.binding.id}", headers=t.headers)
        ).status_code == 204
    else:
        async with db.sessions.begin() as session:
            if revoke == "session":
                await session.execute(
                    update(AuthSession)
                    .where(AuthSession.id == t.binding.session_id)
                    .values(revoked_at=func.now())
                )
            elif revoke == "account":
                await session.execute(update(User).where(User.id == t.user.id).values(active=False))
            else:
                member = await session.get(ProfileMembership, (uuid.UUID(t.profile), t.user.id))
                await session.delete(member)
    bot.updates = [message(3, "/downloads")]
    await t.worker.cycle()
    assert len(bot.sends) == 1


async def test_controls_reuse_existing_versions_and_ignore_replayed_updates(
    download, client, db, tmp_path, bot
):
    d = download
    configure(d.settings, tmp_path, bot)
    worker = TelegramWorker(db, d.settings)
    await worker.connect()
    await pair(client, d.s.headers, d.s.profile, worker, bot)
    bot.updates = [message(2, f"/pause {d.transfer.id} {d.transfer.version}")]
    await worker.cycle()
    async with db.sessions() as session:
        paused = await session.get(Transfer, d.transfer.id)
        assert paused.state == "paused"
        version = paused.version
    sends = len(bot.sends)
    await worker.cycle()
    assert len(bot.sends) == sends
    # An effect committed before its command receipt: retry must not repeat it.
    async with db.sessions.begin() as session:
        event = await session.scalar(
            select(TelegramEvent).where(TelegramEvent.event_key == "update:2")
        )
        event.state = "pending"
    await worker.cycle()
    async with db.sessions() as session:
        assert (await session.get(Transfer, d.transfer.id)).version == version
    for number, action in ((3, "resume"), (4, "cancel")):
        bot.updates = [message(number, f"/{action} {d.transfer.id} {version}")]
        await worker.cycle()
        if action == "cancel":
            import re

            async with db.sessions() as session:
                assert (await session.get(Transfer, d.transfer.id)).state == "queued"
            approval = re.search(r"/approve [^\n]+", bot.sends[-1]["text"]).group()
            bot.updates = [message(5, approval)]
            await worker.cycle()
        async with db.sessions() as session:
            row = await session.get(Transfer, d.transfer.id)
            assert row.state == ("queued" if action == "resume" else "cancelled")
            version = row.version


async def test_other_profile_download_is_not_visible(download, client, app, db, tmp_path, bot):
    d = download
    user, headers = await account(app, client, "other-owner", "member")
    profile = (
        await client.post("/api/v1/profiles", headers=headers, json={"name": "Other"})
    ).json()["id"]
    configure(d.settings, tmp_path, bot)
    worker = TelegramWorker(db, d.settings)
    await worker.connect()
    response = await client.post(f"{PREFIX}/profiles/{d.s.profile}/pairing", headers=headers)
    assert response.status_code in {403, 404}
    await pair(client, headers, profile, worker, bot)
    bot.updates = [
        message(2, f"/status {d.transfer.id}"),
        message(3, "/downloads"),
        message(4, f"/cancel {d.transfer.id} {d.transfer.version}"),
    ]
    await worker.cycle()
    assert "not_found" in bot.sends[1]["text"] and "No entries" in bot.sends[2]["text"]
    async with db.sessions() as session:
        assert (await session.get(Transfer, d.transfer.id)).state == "queued"


async def test_notifications_are_durable_and_do_not_mark_inbox_read(
    tracker, bot, db, client, settings, tmp_path
):
    configure(settings, tmp_path, bot)
    worker = TelegramWorker(db, settings)
    await worker.connect()
    await pair(client, tracker.s.headers, tracker.s.profile, worker, bot)
    async with db.sessions.begin() as session:
        session.add(
            Notification(
                profile_id=tracker.s.profile,
                watch_id=tracker.watch.id,
                kind="download_completed",
                event_key="original-notice",
                details={"ignored": "private source data"},
            )
        )
    await worker.cycle()
    count = len(bot.sends)
    await worker.cycle()
    assert len(bot.sends) == count == 2
    assert "private source data" not in json.dumps(bot.sends)
    async with db.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(NotificationRead)) == 0


async def test_restart_marks_inflight_delivery_uncertain(linked, bot, db):
    t = linked
    await t.worker.service.accept(t.worker.key, message(2, "/downloads"))
    async with db.sessions() as session:
        event = await session.scalar(
            select(TelegramEvent).where(TelegramEvent.event_key == "update:2")
        )
        event_id = event.id
    await t.worker.service.process(event_id)
    assert await t.worker.service.claim_delivery(event_id)
    await t.worker.connect()
    bot.updates = []
    await t.worker.cycle()
    async with db.sessions() as session:
        assert (await session.get(TelegramEvent, event_id)).state == "uncertain"
    assert len(bot.sends) == 1


async def test_expired_code_with_valid_session_and_other_bot_are_rejected(
    linked, client, db, settings, bot
):
    t = linked
    response = await client.post(f"{PREFIX}/profiles/{t.profile}/pairing", headers=t.headers)
    code = response.json()["code"]
    other_key = digest("another configured bot")
    await t.worker.service.initialize(other_key)
    await t.worker.service.accept(other_key, message(1, "/link " + code, remote=222))
    async with db.sessions.begin() as session:
        await session.execute(
            update(TelegramPairing)
            .where(TelegramPairing.code_hash == digest(code))
            .values(expires_at=func.now() - timedelta(seconds=1))
        )
    bot.updates = [message(2, "/link " + code, remote=222)]
    await t.worker.cycle()
    assert len(bot.sends) == 1
    async with db.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(TelegramBinding)) == 1


async def test_relink_fences_old_pending_work(linked, bot, client, db):
    t = linked
    await t.worker.service.accept(t.worker.key, message(2, "/downloads"))
    await pair(client, t.headers, t.profile, t.worker, bot, number=3)
    async with db.sessions() as session:
        old = await session.get(TelegramBinding, t.binding.id)
        assert old.revoked_at is not None
        pending = await session.scalar(
            select(TelegramEvent).where(TelegramEvent.event_key == "update:2")
        )
        assert pending.state == "dropped"
    assert len(bot.sends) == 2


async def test_two_polling_workers_cannot_compete(linked, db):
    from sqlalchemy import text

    async with db.engine.connect() as lock:
        await lock.execute(text("SELECT pg_advisory_lock(822011)"))
        await lock.commit()
        try:
            with pytest.raises(IntegrationError, match="telegram_worker_already_running"):
                await linked.worker.run(once=True)
        finally:
            await lock.execute(text("SELECT pg_advisory_unlock(822011)"))
            await lock.commit()


@pytest.mark.parametrize("mode", ["disconnect", "redirect"])
async def test_uncertain_send_is_not_automatically_repeated(linked, bot, db, mode):
    bot.mode = mode
    bot.updates = [message(2, "/downloads")]
    await linked.worker.cycle()
    async with db.sessions() as session:
        event = await session.scalar(
            select(TelegramEvent).where(TelegramEvent.event_key == "update:2")
        )
        assert event.state == "uncertain"
    sends = len(bot.sends)
    bot.mode = "normal"
    await linked.worker.connect()
    await linked.worker.cycle()
    assert len(bot.sends) == sends
    assert all(method != "stolen" for method, payload in bot.requests)


async def test_rate_limit_retries_after_delay(linked, bot, db):
    bot.mode = "rate"
    bot.updates = [message(2, "/downloads")]
    with pytest.raises(IntegrationError, match="telegram_rate_limited"):
        await linked.worker.cycle()
    bot.mode = "normal"
    sends = len(bot.sends)
    await linked.worker.cycle()
    assert len(bot.sends) == sends
    await asyncio.sleep(1.1)
    await linked.worker.cycle()
    assert len(bot.sends) == sends + 1


async def test_backup_quarantines_connections_before_network(linked, db, settings, tmp_path, bot):
    config = tmp_path / "config.toml"
    config.write_text("database_url = " + json.dumps(settings.database_url.get_secret_value()))
    config.chmod(0o600)
    parent = tmp_path / "backups"
    parent.mkdir(mode=0o700)
    bundle = Path(create(settings, config, parent)["backup"])
    name = "telegram_restore_" + uuid.uuid4().hex
    pg(settings, "createdb", [name])
    target = settings.model_copy(
        update={
            "database_url": SecretStr(
                make_url(settings.database_url.get_secret_value())
                .set(database=name)
                .render_as_string(hide_password=False)
            )
        }
    )
    try:
        restore_database(bundle, target)
        assert sql(target, "SELECT count(*) FROM telegram_bindings WHERE revoked_at IS NULL") == "0"
        assert sql(target, "SELECT count(*) FROM telegram_states WHERE NOT suspended") == "0"
        from media_platform.db import Database

        other = Database(target)
        requests = len(bot.requests)
        try:
            with pytest.raises(IntegrationError, match="telegram_restore_review_required"):
                await TelegramWorker(other, target).connect()
            assert len(bot.requests) == requests
        finally:
            await other.close()
    finally:
        pg(settings, "dropdb", [name])


async def test_mismatched_bot_and_webhook_are_not_changed(settings, db, tmp_path, bot):
    configure(settings, tmp_path, bot)
    bot.identity = 999
    with pytest.raises(IntegrationError, match="telegram_bot_identity_mismatch"):
        await TelegramWorker(db, settings).connect()
    bot.identity, bot.webhook = 123456, "https://owner.invalid/webhook"
    with pytest.raises(IntegrationError, match="telegram_webhook_requires_review"):
        await TelegramWorker(db, settings).connect()
    assert all(method != "deleteWebhook" for method, payload in bot.requests)


async def test_redacted_status_and_no_gemini_activation(app, client, db, settings):
    _, headers = await account(app, client)
    response = await client.get("/api/v1/integrations", headers=headers)
    assert response.json()["telegram"]["state"] == "disabled"
    settings.gemini.enabled = True
    response = await client.get("/api/v1/integrations", headers=headers)
    assert response.json()["gemini"]["state"] == "gemini_model_required"


async def test_bot_namespace_uses_the_actual_credential_snapshot(
    settings, db, tmp_path, bot, monkeypatch
):
    configure(settings, tmp_path, bot)
    bot.identity = 999
    monkeypatch.setattr(
        "media_platform.telegram_worker.credential",
        lambda *args, **kwargs: "999:replacement_synthetic_credential_12345",
    )
    worker = TelegramWorker(db, settings)
    await worker.connect()
    assert worker.key == digest(bot.origin + ":999")
