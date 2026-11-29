import asyncio
import json
import os

import pytest
from pydantic import SecretStr
from sqlalchemy import select
from test_api import account
from test_planning import setup as setup

from media_platform import gemini_settings
from media_platform.assistant import Assistant
from media_platform.assistant_schemas import AssistantRequest, ModelProposal
from media_platform.integration_config import IntegrationError, credential
from media_platform.models import AssistantControl, AssistantTurn, AuditEvent
from media_platform.search_grouping import group_results

KEY = "AQ.synthetic_private_fixture_key_only_1234"
OTHER = "AQ.synthetic_replacement_fixture_key_5678"
ENDPOINT = "/api/v1/integrations/gemini/settings"


def payload(**changes):
    return {
        "revision": "native",
        "base_url": "https://gemini.invalid/v1beta",
        "model": "synthetic-model",
        "api_key": KEY,
        **changes,
    }


@pytest.fixture(autouse=True)
def private_state(settings, tmp_path):
    settings.state_dir = tmp_path


async def test_admin_api_redacts_and_persists_without_network(app, client, settings, db):
    _, admin = await account(app, client)
    _, member = await account(app, client, "member", "member")
    assert (await client.get(ENDPOINT)).status_code == 401
    assert (await client.get(ENDPOINT, headers=member)).status_code == 403
    assert (await client.put(ENDPOINT, headers=member, json=payload())).status_code == 403
    response = await client.put(ENDPOINT, headers=admin, json=payload())
    assert response.status_code == 200, response.text
    value = response.json()
    assert value["has_key"] and not value["enabled"]
    assert KEY not in response.text and "credential_file" not in value
    status = await client.get(ENDPOINT, headers=admin)
    assert status.json() == value and KEY not in status.text
    assert "no-store" in status.headers["cache-control"]
    fresh = settings.model_copy(deep=True)
    assert gemini_settings.public(fresh) == value
    path = gemini_settings.location(settings)
    assert path.stat().st_mode & 0o777 == 0o600
    assert path.parent.stat().st_mode & 0o777 == 0o700
    assert credential(gemini_settings.effective(fresh).model_copy(update={"enabled": True})) == KEY
    async with db.sessions() as session:
        audit = await session.scalar(
            select(AuditEvent).where(AuditEvent.action == "gemini.settings_updated")
        )
        assert KEY not in json.dumps(audit.details)
        assert not await session.scalar(select(AssistantTurn.id))


async def test_free_ack_validation_conflict_and_secret_safe_errors(app, client, settings):
    _, headers = await account(app, client)
    rejected = await client.put(ENDPOINT, headers=headers, json=payload(enabled=True))
    assert rejected.status_code == 409 and KEY not in rejected.text
    assert not gemini_settings.location(settings).exists()
    malformed = await client.put(
        ENDPOINT, headers=headers, json=payload(api_key="private invalid key\n")
    )
    assert malformed.status_code == 422 and "private invalid" not in malformed.text
    invalid_url = await client.put(
        ENDPOINT, headers=headers, json=payload(base_url="https://x.invalid/?key=private")
    )
    assert invalid_url.status_code == 409 and "private" not in invalid_url.text
    saved = await client.put(
        ENDPOINT, headers=headers, json=payload(enabled=True, free_project_confirmed=True)
    )
    assert saved.status_code == 200
    conflict = await client.put(ENDPOINT, headers=headers, json=payload(api_key=OTHER))
    assert conflict.status_code == 409
    assert gemini_settings.public(settings)["revision"] == saved.json()["revision"]


def test_key_rotation_fences_old_snapshot_and_endpoint_reuse(settings):
    first = gemini_settings.save(settings, gemini_settings.GeminiUpdate(**payload()))
    snapshot = gemini_settings.effective(settings).model_copy(update={"enabled": True})
    changed = payload(revision=first["revision"], base_url="https://other.invalid/v1beta")
    changed.pop("api_key")
    with pytest.raises(IntegrationError, match="gemini_endpoint_requires_new_key"):
        gemini_settings.save(settings, gemini_settings.GeminiUpdate(**changed))
    changed["api_key"] = OTHER
    second = gemini_settings.save(settings, gemini_settings.GeminiUpdate(**changed))
    with pytest.raises(IntegrationError, match="gemini_configuration_changed"):
        credential(snapshot)
    assert (
        credential(gemini_settings.effective(settings).model_copy(update={"enabled": True}))
        == OTHER
    )
    changed.update(revision=second["revision"], api_key=None, remove_key=True)
    assert not gemini_settings.save(settings, gemini_settings.GeminiUpdate(**changed))["has_key"]
    assert OTHER not in gemini_settings.location(settings).read_text()


def test_google_endpoint_repair_keeps_key_and_fences_previous_snapshot(settings):
    base = gemini_settings.GOOGLE_API_BASE
    first = gemini_settings.save(
        settings,
        gemini_settings.GeminiUpdate(
            **payload(
                base_url=base + "/models/gemini-flash-latest:generateContent",
                model="auto",
            )
        ),
    )
    snapshot = gemini_settings.effective(settings).model_copy(update={"enabled": True})
    repair = payload(
        revision=first["revision"], base_url=base, model="gemini-3.5-flash-lite", enabled=True
    )
    repair.pop("api_key")
    with pytest.raises(IntegrationError):
        gemini_settings.save(settings, gemini_settings.GeminiUpdate(**repair))
    assert gemini_settings.public(settings)["revision"] == first["revision"]
    repair["free_project_confirmed"] = True
    updated = gemini_settings.save(settings, gemini_settings.GeminiUpdate(**repair))
    assert updated["has_key"] and updated["enabled"] and updated["base_url"] == base
    assert KEY not in json.dumps(updated)
    assert credential(gemini_settings.effective(settings)) == KEY
    with pytest.raises(IntegrationError, match="gemini_configuration_changed"):
        credential(snapshot)


@pytest.mark.parametrize(
    "previous",
    [
        "https://generativelanguage.googleapis.com.evil.invalid/v1beta/models/x:generateContent",
        "https://other.invalid/v1beta/models/x:generateContent",
        "https://generativelanguage.googleapis.com/v1beta/other",
        "https://generativelanguage.googleapis.com/v1/models/x:generateContent",
        "https://generativelanguage.googleapis.com/v1beta/models/x:other",
    ],
)
def test_google_endpoint_repair_does_not_bypass_other_endpoint_key_fences(settings, previous):
    first = gemini_settings.save(
        settings, gemini_settings.GeminiUpdate(**payload(base_url=previous))
    )
    changed = payload(revision=first["revision"], base_url=gemini_settings.GOOGLE_API_BASE)
    changed.pop("api_key")
    with pytest.raises(IntegrationError, match="gemini_endpoint_requires_new_key"):
        gemini_settings.save(settings, gemini_settings.GeminiUpdate(**changed))


@pytest.mark.parametrize("unsafe", ["symlink", "hardlink", "permissions", "corrupt"])
def test_unsafe_private_storage_fails_closed(settings, tmp_path, unsafe):
    gemini_settings.save(settings, gemini_settings.GeminiUpdate(**payload()))
    path = gemini_settings.location(settings)
    if unsafe == "symlink":
        original = tmp_path / "outside"
        path.rename(original)
        path.symlink_to(original)
    elif unsafe == "hardlink":
        os.link(path, tmp_path / "another")
    elif unsafe == "permissions":
        path.chmod(0o644)
    else:
        path.write_text("{broken")
    with pytest.raises(IntegrationError, match="gemini_settings_unavailable"):
        gemini_settings.effective(settings)
    assert not gemini_settings.enabled(settings)


async def test_save_preserves_restore_quarantine(app, client, settings, db):
    _, headers = await account(app, client)
    async with db.sessions.begin() as session:
        session.add(AssistantControl(id=1, suspended=True))
    result = await client.put(
        ENDPOINT, headers=headers, json=payload(enabled=True, free_project_confirmed=True)
    )
    assert result.status_code == 200
    status = (await client.get("/api/v1/integrations", headers=headers)).json()
    assert status["gemini"]["restore_review_required"]


async def test_rotation_discards_inflight_proposal(setup, app, client, settings, monkeypatch, db):
    _, headers = await account(app, client)
    first = await client.put(
        ENDPOINT, headers=headers, json=payload(enabled=True, free_project_confirmed=True)
    )
    started, finish = asyncio.Event(), asyncio.Event()

    async def generate(config, data):
        assert credential(config) == KEY
        started.set()
        await finish.wait()
        return ModelProposal(action="search_local", query="Generated")

    monkeypatch.setattr("media_platform.assistant.generate", generate)
    task = asyncio.create_task(
        Assistant(db, settings).propose(
            setup.profile,
            AssistantRequest(message=SecretStr("Find generated")),
            "rotate-fixture",
            setup.current,
        )
    )
    await asyncio.wait_for(started.wait(), 5)
    changed = await client.put(
        ENDPOINT, headers=headers, json=payload(revision=first.json()["revision"], api_key=OTHER)
    )
    assert changed.status_code == 200
    finish.set()
    result = await asyncio.wait_for(task, 5)
    assert result["state"] == "invalidated" and not result["proposal"]
    async with db.sessions() as session:
        assert await session.scalar(select(AssistantTurn.id))
        # Saving must not reset the shared budget or pacing receipt.
        assert (await session.get(AssistantControl, 1)).next_allowed_at


async def test_broken_configuration_keeps_title_matching(setup, settings, monkeypatch):
    gemini_settings.save(settings, gemini_settings.GeminiUpdate(**payload()))
    gemini_settings.location(settings).write_text("broken")

    async def forbidden(*args):
        pytest.fail("No model request is allowed for broken configuration")

    monkeypatch.setattr("media_platform.search_grouping.generate_groups", forbidden)
    entries = [
        {"provider": "anidub", "source_id": "1", "titles": ["Generated Story"], "format": "series"},
        {
            "provider": "anistar",
            "source_id": "2",
            "titles": ["Generated Story"],
            "format": "series",
        },
    ]
    groups, method = await group_results(setup.p, settings, setup.profile, setup.current, entries)
    assert method == "title_matching" and groups
