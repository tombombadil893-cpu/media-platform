import asyncio
import json
import uuid
from datetime import timedelta

from pydantic import SecretStr
from sqlalchemy import func, select, update

from media_platform.errors import AppError
from media_platform.models import AuditEvent, AuthSession, User
from media_platform.schemas import UserCreate
from media_platform.security import digest

PASSWORD = "synthetic-test-password-42"


async def account(app, client, name="administrator", role="admin"):
    user = await app.state.security.create_user(
        UserCreate(username=name, password=SecretStr(PASSWORD), role=role)
    )
    result = await client.post("/api/v1/auth/login", json={"username": name, "password": PASSWORD})
    assert result.status_code == 200, result.text
    return user, {"Authorization": "Bearer " + result.json()["access_token"]}


async def test_health_and_auth_boundary(client):
    assert (await client.get("/health/live")).status_code == 200
    assert (await client.get("/health/ready")).json()["status"] == "ready"
    assert (await client.get("/api/v1/users")).status_code == 401
    assert (await client.get("/docs")).status_code == 404
    assert (
        await client.get("/health/live", headers={"Host": "attacker.invalid"})
    ).status_code == 400


async def test_password_hash_and_session_revocation(app, client, db):
    user, headers = await account(app, client)
    token = headers["Authorization"][7:]
    async with db.sessions() as session:
        stored = await session.get(User, user.id)
        auth = await session.scalar(select(AuthSession))
        assert (
            stored.password_hash.startswith("$argon2id$") and PASSWORD not in stored.password_hash
        )
        assert auth.token_hash == digest(token) and token not in auth.token_hash
    me = await client.get("/api/v1/auth/me", headers=headers)
    assert me.status_code == 200 and "password_hash" not in me.text
    assert me.headers["cache-control"] == "no-store"
    assert (await client.post("/api/v1/auth/logout", headers=headers)).status_code == 204
    assert (await client.get("/api/v1/auth/me", headers=headers)).status_code == 401


async def test_password_change_revokes_all_sessions(app, client):
    _, headers = await account(app, client)
    other = await client.post(
        "/api/v1/auth/login", json={"username": "administrator", "password": PASSWORD}
    )
    response = await client.post(
        "/api/v1/auth/password",
        headers=headers,
        json={"current_password": PASSWORD, "new_password": PASSWORD + "-new"},
    )
    assert response.status_code == 204
    for token in (headers["Authorization"], "Bearer " + other.json()["access_token"]):
        assert (
            await client.get("/api/v1/auth/me", headers={"Authorization": token})
        ).status_code == 401
    assert (
        await client.post(
            "/api/v1/auth/login", json={"username": "administrator", "password": PASSWORD}
        )
    ).status_code == 401
    assert (
        await client.post(
            "/api/v1/auth/login", json={"username": "administrator", "password": PASSWORD + "-new"}
        )
    ).status_code == 200


async def test_session_expiry_and_ownership(app, client, db):
    _, first = await account(app, client, "firstuser", "member")
    _, second = await account(app, client, "seconduser", "member")
    session_id = (await client.get("/api/v1/auth/sessions", headers=first)).json()[0]["id"]
    assert (
        await client.delete(f"/api/v1/auth/sessions/{session_id}", headers=second)
    ).status_code == 404
    async with db.sessions.begin() as session:
        await session.execute(
            update(AuthSession)
            .where(AuthSession.id == uuid.UUID(session_id))
            .values(expires_at=func.clock_timestamp() - timedelta(seconds=1))
        )
    assert (await client.get("/api/v1/auth/me", headers=first)).status_code == 401
    assert (await client.get("/api/v1/auth/me", headers=second)).status_code == 200


async def test_admin_privileges_and_disable(app, client):
    admin, headers = await account(app, client)
    member, member_headers = await account(app, client, "member", "member")
    assert (await client.get("/api/v1/users", headers=member_headers)).status_code == 403
    assert (
        await client.post(
            "/api/v1/users",
            headers=member_headers,
            json={"username": "hacker", "password": PASSWORD, "role": "admin"},
        )
    ).status_code == 403
    assert (await client.post("/api/v1/jobs", headers=member_headers, json={})).status_code == 403
    assert (
        await client.patch(f"/api/v1/users/{admin.id}", headers=headers, json={"active": False})
    ).status_code == 409
    assert (
        await client.patch(f"/api/v1/users/{member.id}", headers=headers, json={"active": False})
    ).status_code == 200
    assert (await client.get("/api/v1/auth/me", headers=member_headers)).status_code == 401
    assert (
        await client.post("/api/v1/auth/login", json={"username": "member", "password": PASSWORD})
    ).status_code == 401


async def test_profiles_are_private_explicitly_shared_and_versioned(app, client):
    _, owner = await account(app, client, "owner", "member")
    guest_user, guest = await account(app, client, "guest", "member")
    _, admin = await account(app, client)
    response = await client.post(
        "/api/v1/profiles", headers=owner, json={"name": "Anime", "subtitle_language": None}
    )
    assert response.status_code == 201, response.text
    profile = response.json()
    path = "/api/v1/profiles/" + profile["id"]
    assert profile["anime_audio_language"] == "ru" and profile["subtitle_language"] is None
    for headers in (guest, admin):
        assert (await client.get(path, headers=headers)).status_code == 404
        assert (await client.get("/api/v1/profiles", headers=headers)).json() == []
    member_path = path + f"/members/{guest_user.id}"
    assert (await client.put(member_path, headers=owner)).status_code == 204
    assert (await client.get(path, headers=guest)).status_code == 200
    changes = {
        "name": "Updated",
        "version": 1,
        "anime_audio_language": "ru",
        "subtitle_language": "en",
    }
    assert (await client.put(path, headers=guest, json=changes)).status_code == 404
    assert (await client.put(path, headers=owner, json=changes)).json()["version"] == 2
    assert (await client.put(path, headers=owner, json=changes)).status_code == 409
    assert (await client.delete(member_path, headers=owner)).status_code == 204
    assert (await client.get(path, headers=guest)).status_code == 404


async def test_bootstrap_race_has_one_winner(app, db):
    async def create(name):
        try:
            return await app.state.security.create_user(
                UserCreate(username=name, password=SecretStr(PASSWORD)), bootstrap=True
            )
        except AppError as exc:
            return exc.code

    results = await asyncio.gather(create("firstadmin"), create("secondadmin"))
    assert sum(isinstance(r, User) for r in results) == 1
    assert "already_initialized" in results


async def test_login_rate_limit_survives_failure_and_is_generic(app, client):
    app.state.security.settings.login_account_limit = 2
    request = {"username": "unknown", "password": "secret-marker"}
    first = await client.post("/api/v1/auth/login", json=request)
    assert first.status_code == 401 and "secret-marker" not in first.text
    assert (await client.post("/api/v1/auth/login", json=request)).status_code == 401
    last = await client.post("/api/v1/auth/login", json=request)
    assert last.status_code == 429 and last.headers["retry-after"] == "60"


async def test_validation_and_logs_do_not_echo_secrets(app, client, db, caplog):
    caplog.set_level("INFO", logger="media_platform.api")
    marker = "NEVER-LOG-THIS-SECRET"
    response = await client.post(
        "/api/v1/auth/login?secret=" + marker,
        json={"username": "valid", "password": marker * 30},
        headers={"Authorization": "Bearer " + marker},
    )
    assert response.status_code == 422 and marker not in response.text
    assert marker not in caplog.text
    assert (await client.post("/api/v1/auth/login", content=b"x" * 65537)).status_code == 413
    _, headers = await account(app, client)
    async with db.sessions() as session:
        details = (await session.scalars(select(AuditEvent.details))).all()
    assert PASSWORD not in json.dumps(details) and headers["Authorization"][7:] not in json.dumps(
        details
    )


async def test_job_api_idempotency_and_audit(app, client):
    _, auth = await account(app, client)
    headers = {**auth, "Idempotency-Key": "test-request"}
    first = await client.post("/api/v1/jobs", headers=headers, json={})
    assert first.status_code == 202, first.text
    second = await client.post("/api/v1/jobs", headers=headers, json={})
    assert second.json()["id"] == first.json()["id"]
    explicit = await client.post(
        "/api/v1/jobs", headers=headers, json={"payload": {"delay_seconds": 0}}
    )
    assert explicit.status_code == 202 and explicit.json()["id"] == first.json()["id"]
    assert (
        await client.post("/api/v1/jobs", headers=headers, json={"priority": 1})
    ).status_code == 409
    assert (
        await client.post(
            "/api/v1/jobs",
            headers={**auth, "Idempotency-Key": "download"},
            json={"kind": "download"},
        )
    ).status_code == 422
    job_id = first.json()["id"]
    assert (await client.post(f"/api/v1/jobs/{job_id}/cancel", headers=auth)).json()[
        "state"
    ] == "cancelled"
    events = (await client.get("/api/v1/audit-events", headers=auth)).json()
    assert sum(e["action"] == "job.queued" for e in events) == 1
    assert any(e["action"] == "job.cancelled" for e in events)
