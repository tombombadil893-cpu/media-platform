import json
import logging
import os
import subprocess
import sys

import pytest
from pydantic import ValidationError

from media_platform.config import Settings, load_settings
from media_platform.logging import JsonFormatter


def test_config_precedence_and_secret_redaction(monkeypatch, tmp_path):
    config = tmp_path / "config.toml"
    config.write_text("api_port = 8766\nsession_hours = 12\n")
    monkeypatch.setenv("MEDIA_CONFIG", str(config))
    monkeypatch.setenv("MEDIA_API_PORT", "8767")
    settings = load_settings()
    assert settings.api_port == 8767 and settings.session_hours == 12
    monkeypatch.setenv("MEDIA_DATABASE_URL", "postgresql+psycopg://user:SECRET-MARKER@localhost/db")
    assert "SECRET-MARKER" not in repr(load_settings())
    monkeypatch.setenv("MEDIA_DATABASE_URL", "sqlite:///SECRET-MARKER")
    with pytest.raises(ValidationError) as exc:
        load_settings()
    assert "SECRET-MARKER" not in str(exc.value)


@pytest.mark.parametrize(
    "overrides",
    [
        {"api_host": "0.0.0.0"},
        {"allowed_hosts": ["*"]},
        {"state_dir": "relative"},
        {"worker_lease_seconds": 0},
    ],
)
def test_unsafe_config_rejected(overrides):
    with pytest.raises(ValidationError):
        Settings(**overrides)


def test_log_exception_and_unapproved_extra_are_redacted():
    try:
        raise ValueError("SECRET-MARKER")
    except ValueError:
        record = logging.LogRecord(
            "media_platform", logging.ERROR, __file__, 1, "operation_failed", (), sys.exc_info()
        )
    record.authorization = "SECRET-MARKER"
    output = JsonFormatter().format(record)
    assert "SECRET-MARKER" not in output
    assert json.loads(output)["error_type"] == "ValueError"


async def test_cli_bootstrap_hidden_password_and_local_reset(app, db):
    # Child processes exercise real entry-point parsing and DB persistence. Test-only password.
    from sqlalchemy import select

    from media_platform.models import User

    script = "from media_platform.cli import app; app()"
    password = "cli-test-password-42"

    def invoke(*args):
        return subprocess.run(
            [sys.executable, "-c", script, *args],
            input=f"{password}\n{password}\n",
            text=True,
            capture_output=True,
            env=os.environ,
            timeout=20,
            start_new_session=True,
        )

    import asyncio

    first = await asyncio.to_thread(invoke, "bootstrap-admin", "cliadmin")
    assert first.returncode == 0, first.stderr
    assert password not in first.stdout and password not in first.stderr
    second = await asyncio.to_thread(invoke, "bootstrap-admin", "anotheradmin")
    assert second.returncode != 0 and "already exists" in second.stderr
    async with db.sessions() as session:
        user = await session.scalar(select(User).where(User.username == "cliadmin"))
    assert user.role == "admin"
    token, _, _ = await app.state.security.login("cliadmin", password, "local-test")
    reset = await asyncio.to_thread(invoke, "reset-password", "cliadmin")
    assert reset.returncode == 0, reset.stderr
    from media_platform.errors import AppError

    with pytest.raises(AppError):
        await app.state.security.authenticate(token)
