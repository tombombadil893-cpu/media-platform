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
from test_acquisition import ready as ready
from test_downloads import media as media
from test_downloads import server as server
from test_planning import setup as setup
from test_telegram import bot as bot
from test_telegram import configure, message, pair

from media_platform.assistant import Assistant
from media_platform.assistant_schemas import AssistantRequest
from media_platform.backup import create, pg, restore_database, sql
from media_platform.db import Database
from media_platform.errors import AppError
from media_platform.integration_config import GeminiSettings, connection_status
from media_platform.models import (
    AssistantControl,
    AssistantTurn,
    AuthSession,
    DownloadPlan,
    Job,
    TelegramEvent,
    Transfer,
    Watch,
)
from media_platform.planning_schemas import PolicyRules, PolicySet
from media_platform.security import Principal
from media_platform.telegram_worker import TelegramWorker

KEY = "original_synthetic_gemini_key_123456789"


@pytest.fixture
def gemini():
    state = SimpleNamespace(
        requests=[],
        mode="normal",
        proposal={"action": "search_local", "query": "Original planning story"},
        started=threading.Event(),
        gate=None,
    )

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            state.requests.append(
                {"path": self.path, "key": self.headers.get("x-goog-api-key"), "body": body}
            )
            state.started.set()
            if state.gate:
                state.gate.wait(5)
            if state.mode == "disconnect":
                self.close_connection = True
                return
            status = {"redirect": 302, "rate": 429, "denied": 401, "outage": 503}.get(
                state.mode, 200
            )
            value = {
                "candidates": [
                    {
                        "finishReason": "STOP",
                        "content": {
                            "role": "model",
                            "parts": [{"text": json.dumps(state.proposal)}],
                        },
                    }
                ]
            }
            if state.mode == "truncated":
                value["candidates"][0]["finishReason"] = "MAX_TOKENS"
            if state.mode == "function":
                value["candidates"][0]["content"]["parts"] = [
                    {"functionCall": {"name": "execute", "args": {}}}
                ]
            if state.mode == "blocked":
                value = {"promptFeedback": {"blockReason": "SAFETY"}}
            data = json.dumps(value).encode()
            if state.mode in {"oversized", "trickle"}:
                data = b" " * 70000
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            if status == 302:
                self.send_header("Location", state.origin + "/stolen")
            if status == 429:
                self.send_header("Retry-After", "3")
            self.end_headers()
            try:
                if state.mode == "trickle":
                    for _ in range(100):
                        self.wfile.write(b" ")
                        self.wfile.flush()
                        time.sleep(0.15)
                else:
                    self.wfile.write(data)
            except OSError, BrokenPipeError:
                pass

    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    http.daemon_threads = True
    state.origin = f"http://127.0.0.1:{http.server_port}"
    thread = threading.Thread(target=http.serve_forever, daemon=True)
    thread.start()
    yield state
    if state.gate:
        state.gate.set()
    http.shutdown()
    http.server_close()
    thread.join(timeout=3)


def connect(settings, tmp_path, gemini):
    secret = tmp_path / "gemini.key"
    secret.write_text(KEY)
    secret.chmod(0o600)
    settings.gemini = GeminiSettings(
        enabled=True,
        base_url=gemini.origin + "/v1beta",
        credential_file=secret,
        model="original-fixture-model",
        allow_loopback_http=True,
        timeout_seconds=2,
        min_interval_seconds=1,
    )
    return secret


@pytest.fixture
async def assistant(setup, db, settings, tmp_path, gemini):
    secret = connect(settings, tmp_path, gemini)
    return SimpleNamespace(
        s=setup,
        service=Assistant(db, settings),
        secret=secret,
        prefix=f"/api/v1/assistant/profiles/{setup.profile}/proposals",
    )


async def propose(
    a, key="original-request", episode=False, text="Find the original planning story"
):
    return await a.service.propose(
        a.s.profile,
        AssistantRequest(message=SecretStr(text), episode_id=a.s.episode.id if episode else None),
        key,
        a.s.current,
    )


async def no_effects(db):
    async with db.sessions() as session:
        for model in (DownloadPlan, Transfer, Job, Watch):
            assert await session.scalar(select(func.count()).select_from(model)) == 0, model


@pytest.mark.parametrize(
    "action, command",
    [
        ("show_health", "/health"),
        ("show_storage", "/storage"),
        ("show_missing", "/missing"),
        ("show_upcoming", "/upcoming"),
    ],
)
async def test_summary_proposals_only_offer_commands(assistant, gemini, db, action, command):
    gemini.proposal = {"action": action}
    result = await propose(assistant)
    assert result["command"] == command and result["execution"] == "human_review_required"
    await no_effects(db)


async def test_disabled_assistant_has_no_outbound_io_or_receipts(
    setup, db, settings, monkeypatch, client
):
    async def forbidden(*args, **kwargs):
        raise AssertionError("disabled assistant accessed transport")

    monkeypatch.setattr("media_platform.assistant.generate", forbidden)
    service = Assistant(db, settings)
    with pytest.raises(AppError) as error:
        await service.propose(
            setup.profile,
            AssistantRequest(message=SecretStr("Find my title")),
            "disabled",
            setup.current,
        )
    assert error.value.code == "integration_disabled"
    async with db.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(AssistantTurn)) == 0
        assert await session.scalar(select(func.count()).select_from(AssistantControl)) == 0
    response = await client.post(
        f"/api/v1/acquisition/profiles/{setup.profile}/search",
        headers=setup.headers,
        json={"query": setup.title.name},
    )
    assert response.status_code == 200


async def test_search_proposal_is_read_only_and_deduplicated(assistant, gemini, db, client):
    a = assistant
    body = {"message": "Find the original planning story"}
    headers = {**a.s.headers, "Idempotency-Key": "search"}
    first = await client.post(a.prefix, headers=headers, json=body)
    assert first.status_code == 201, first.text
    value = first.json()
    assert value["command"] == "/search Original planning story"
    assert value["execution"] == "human_review_required"
    assert (await client.post(a.prefix, headers=headers, json=body)).json() == value
    conflict = await client.post(a.prefix, headers=headers, json={"message": "A different request"})
    assert conflict.status_code == 409
    assert len(gemini.requests) == 1
    request = gemini.requests[0]
    assert request["path"] == "/v1beta/models/original-fixture-model:generateContent"
    assert request["key"] == KEY and KEY not in request["path"] + json.dumps(request["body"])
    assert "tools" not in request["body"]
    assert request["body"]["generationConfig"]["maxOutputTokens"] == 512
    async with db.sessions() as session:
        row = await session.get(AssistantTurn, uuid.UUID(value["id"]))
        assert body["message"] not in str(row.proposal) + row.request_fingerprint
    await no_effects(db)


async def test_candidate_context_is_minimal_and_never_queues(assistant, gemini, db):
    a = assistant
    gemini.proposal = {"action": "review_candidate", "candidate_ref": "c0"}
    result = await propose(a, episode=True, text="Suggest the eligible Russian DUB")
    assert result["state"] == "proposed"
    assert result["command"] == f"/select {a.s.episode.id} {a.s.candidate.id}"
    assert "Original Fixture Voices" in result["proposal"]["summary"]
    sent = json.dumps(gemini.requests[0]["body"])
    for private in (
        str(a.s.profile),
        str(a.s.user.id),
        str(a.s.episode.id),
        str(a.s.candidate.id),
        str(a.s.current.session_id),
        KEY,
    ):
        assert private not in sent
    await no_effects(db)


@pytest.mark.parametrize(
    "proposal",
    [
        {"action": "execute", "plan_id": "made-up"},
        {"action": "review_candidate", "candidate_ref": "c99"},
        {"action": "search_local", "query": "/confirm forged"},
        {"action": "search_provider", "query": "https://private.invalid/key"},
        {"action": "search_local", "query": "Title", "permission": True},
        {"action": "show_library", "query": "Unexpected field"},
    ],
)
async def test_model_cannot_invent_authority_ids_or_commands(assistant, gemini, db, proposal):
    gemini.proposal = proposal
    result = await propose(assistant, episode=True)
    assert result["state"] == "failed" and result["command"] is None
    assert result["error_code"] == "gemini_response_invalid"
    await no_effects(db)


async def test_candidate_without_explicit_episode_is_rejected(assistant, gemini, db):
    gemini.proposal = {"action": "review_candidate", "candidate_ref": "c0"}
    result = await propose(assistant)
    assert result["state"] == "failed" and result["command"] is None
    await no_effects(db)


async def test_model_cannot_relax_strict_policy(assistant, gemini, db):
    a = assistant
    await a.s.p.set_policy(
        a.s.profile,
        "anime",
        PolicySet(rules=PolicyRules(audio_mode="any_voice", resolutions=[720])),
        a.s.current,
    )
    gemini.proposal = {"action": "review_candidate", "candidate_ref": "c0"}
    value = await propose(a, episode=True)
    assert value["state"] == "failed"
    await no_effects(db)


async def test_policy_change_invalidates_existing_proposal(assistant, gemini, db):
    a = assistant
    gemini.proposal = {"action": "review_candidate", "candidate_ref": "c0"}
    value = await propose(a, episode=True)
    await a.s.p.set_policy(
        a.s.profile,
        "anime",
        PolicySet(rules=PolicyRules(audio_mode="any_voice", resolutions=[720])),
        a.s.current,
    )
    value = await a.service.get(a.s.profile, uuid.UUID(value["id"]), a.s.current)
    assert value["state"] == "invalidated" and value["command"] is None
    assert len(gemini.requests) == 1
    await no_effects(db)


async def test_policy_changed_during_model_call_prevents_stale_suggestion(assistant, gemini, db):
    a = assistant
    gemini.gate = threading.Event()
    gemini.proposal = {"action": "review_candidate", "candidate_ref": "c0"}
    task = asyncio.create_task(propose(a, episode=True))
    assert await asyncio.to_thread(gemini.started.wait, 5)
    await a.s.p.set_policy(
        a.s.profile,
        "anime",
        PolicySet(rules=PolicyRules(audio_mode="any_voice", resolutions=[720])),
        a.s.current,
    )
    gemini.gate.set()
    result = await task
    assert result["state"] == "invalidated" and result["command"] is None
    await no_effects(db)


async def test_other_profile_cannot_send_context_to_model(assistant, client, app, gemini):
    from test_api import account

    a = assistant
    _, headers = await account(app, client, "other-assistant-user", "member")
    result = await client.post(
        a.prefix,
        headers={**headers, "Idempotency-Key": "foreign"},
        json={"message": "Choose a release", "episode_id": str(a.s.episode.id)},
    )
    assert result.status_code == 404 and gemini.requests == []


def test_connection_rejects_empty_userinfo_and_unsafe_path_without_raw_error():
    with pytest.raises(ValidationError):
        GeminiSettings(base_url="https://@example.invalid")
    settings = GeminiSettings(
        enabled=True,
        base_url="https://example.invalid/v1beta",
        model="fixture-model",
        credential_file=Path("/tmp/private\x00secret"),
    )
    assert connection_status(settings, True)["state"] == "integration_credential_unavailable"


@pytest.mark.parametrize(
    "mode",
    [
        "redirect",
        "rate",
        "denied",
        "outage",
        "disconnect",
        "truncated",
        "function",
        "blocked",
        "oversized",
    ],
)
async def test_provider_failures_do_not_retry_or_mutate(assistant, gemini, db, mode):
    gemini.mode = mode
    first = await propose(assistant)
    assert first["state"] in {"failed", "uncertain"} and first["command"] is None
    second = await propose(assistant)
    assert second == first and len(gemini.requests) == 1
    if mode == "rate":
        with pytest.raises(AppError) as error:
            await propose(assistant, key="new-request")
        assert error.value.code == "assistant_rate_limited"
    await no_effects(db)


async def test_overall_deadline_terminates_trickling_child(assistant, gemini):
    gemini.mode = "trickle"
    start = time.monotonic()
    result = await propose(assistant)
    assert result["error_code"] == "gemini_timeout" and result["state"] == "uncertain"
    assert time.monotonic() - start < 10
    assert len(gemini.requests) == 1


async def test_simultaneous_duplicate_requests_have_one_remote_call(assistant, gemini):
    a = assistant
    gemini.gate = threading.Event()
    task = asyncio.create_task(propose(a))
    assert await asyncio.to_thread(gemini.started.wait, 5)
    replay = await propose(a)
    assert replay["state"] == "requesting"
    gemini.gate.set()
    result = await task
    assert result["id"] == replay["id"] and result["state"] == "proposed"
    assert len(gemini.requests) == 1


async def test_revocation_during_call_discards_result(assistant, gemini, db):
    a = assistant
    gemini.gate = threading.Event()
    task = asyncio.create_task(propose(a))
    assert await asyncio.to_thread(gemini.started.wait, 5)
    async with db.sessions.begin() as session:
        await session.execute(
            update(AuthSession)
            .where(AuthSession.id == a.s.current.session_id)
            .values(revoked_at=func.clock_timestamp())
        )
    gemini.gate.set()
    with pytest.raises(AppError):
        await task
    async with db.sessions() as session:
        row = await session.scalar(select(AssistantTurn))
        assert row.state == "invalidated" and row.proposal == {}
    await no_effects(db)


async def test_receipt_scope_expiry_and_interrupted_request(assistant, db, gemini, client):
    a = assistant
    result = await propose(a)
    other = (
        await client.post("/api/v1/profiles", headers=a.s.headers, json={"name": "Other profile"})
    ).json()["id"]
    response = await client.get(
        f"/api/v1/assistant/profiles/{other}/proposals/{result['id']}", headers=a.s.headers
    )
    assert response.status_code == 404
    async with db.sessions.begin() as session:
        await session.execute(
            update(AssistantTurn).values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
    assert (await propose(a))["state"] == "invalidated"
    async with db.sessions.begin() as session:
        await session.execute(
            update(AssistantTurn).values(
                state="requesting", deadline=datetime.now(UTC) - timedelta(seconds=1)
            )
        )
    replay = await propose(a)
    assert replay["state"] == "uncertain" and replay["command"] is None
    assert len(gemini.requests) == 1


async def test_hour_budget_shared_between_owned_profiles(assistant, db, settings, client, gemini):
    a = assistant
    settings.gemini.requests_per_hour = 1
    await propose(a)
    async with db.sessions.begin() as session:
        await session.execute(
            update(AssistantControl).values(
                next_allowed_at=datetime.now(UTC) - timedelta(seconds=1)
            )
        )
    other = (
        await client.post("/api/v1/profiles", headers=a.s.headers, json={"name": "Second profile"})
    ).json()["id"]
    with pytest.raises(AppError) as error:
        await a.service.propose(
            uuid.UUID(other),
            AssistantRequest(message=SecretStr("Find another title")),
            "another",
            a.s.current,
        )
    assert error.value.code == "assistant_rate_limited" and len(gemini.requests) == 1


async def test_telegram_suggestion_needs_separate_selection_and_confirmation(
    ready, db, settings, tmp_path, gemini, bot, client
):
    r = ready
    connect(settings, tmp_path, gemini)
    configure(settings, tmp_path, bot)
    worker = TelegramWorker(db, settings)
    await worker.connect()
    await pair(client, r.s.headers, r.s.profile, worker, bot)
    gemini.proposal = {"action": "review_candidate", "candidate_ref": "c0"}
    prompt = "Suggest my original Russian audio choice"
    bot.updates = [message(2, f"/askep {r.s.episode.id} {prompt}")]
    await worker.cycle()
    assert f"/select {r.s.episode.id} {r.s.candidate.id}" in bot.sends[-1]["text"]
    await no_effects(db)
    async with db.sessions() as session:
        event = await session.scalar(
            select(TelegramEvent).where(TelegramEvent.event_key == "update:2")
        )
        assert event.payload == {} and prompt not in (event.reply or "")
    bot.updates = [message(3, f"/select {r.s.episode.id} {r.s.candidate.id}")]
    await worker.cycle()
    import re

    command = re.search(r"/confirm [^\n]+", bot.sends[-1]["text"]).group()
    async with db.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(Transfer)) == 0
    bot.updates = [message(4, command)]
    await worker.cycle()
    async with db.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(Transfer)) == 1
    assert len(gemini.requests) == 1


async def test_disabled_chat_does_not_keep_prompt(setup, db, settings, tmp_path, bot, client):
    configure(settings, tmp_path, bot)
    worker = TelegramWorker(db, settings)
    await worker.connect()
    await pair(client, setup.headers, setup.profile, worker, bot)
    bot.updates = [message(2, "/ask A private original request")]
    await worker.cycle()
    assert "Gemini is disabled" in bot.sends[-1]["text"]
    async with db.sessions() as session:
        event = await session.scalar(
            select(TelegramEvent).where(TelegramEvent.event_key == "update:2")
        )
        assert event.payload == {}
        assert await session.scalar(select(func.count()).select_from(AssistantTurn)) == 0


async def test_restore_quarantines_assistant_before_network(
    assistant, gemini, db, settings, tmp_path
):
    a = assistant
    await propose(a)
    config = tmp_path / "config.toml"
    config.write_text("database_url = " + json.dumps(settings.database_url.get_secret_value()))
    config.chmod(0o600)
    parent = tmp_path / "backups"
    parent.mkdir(mode=0o700)
    bundle = Path(create(settings, config, parent)["backup"])
    name = "assistant_restore_" + uuid.uuid4().hex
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
    other = Database(target)
    try:
        restore_database(bundle, target)
        assert sql(target, "SELECT suspended FROM assistant_control WHERE id=1") == "t"
        assert (
            sql(
                target,
                "SELECT count(*) FROM assistant_turns WHERE state <> 'invalidated' OR proposal <> '{}'::jsonb",
            )
            == "0"
        )
        # A fresh, explicitly issued test login still cannot bypass restore quarantine.
        from media_platform.models import User
        from media_platform.security import digest

        async with other.sessions.begin() as session:
            user = await session.get(User, a.s.user.id)
            auth = AuthSession(
                user_id=user.id,
                token_hash=digest("original-restored-login"),
                expires_at=datetime.now(UTC) + timedelta(hours=1),
            )
            session.add(auth)
            await session.flush()
            current = Principal(user, auth.id)
        with pytest.raises(AppError) as error:
            await Assistant(other, target).propose(
                a.s.profile,
                AssistantRequest(message=SecretStr("Find a title")),
                "restored",
                current,
            )
        assert error.value.code == "assistant_restore_review_required"
        assert len(gemini.requests) == 1
    finally:
        await other.close()
        pg(settings, "dropdb", [name])
