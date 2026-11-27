"""Verify installed household state with both optional connections left disabled."""

import argparse
import asyncio
import hashlib
import json
import subprocess
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

from aniliberty_live_test import Client
from sqlalchemy import func, select

from media_platform import SCHEMA_REVISION, __version__
from media_platform.config import load_settings
from media_platform.db import Database
from media_platform.gemini_settings import public as gemini_public
from media_platform.models import (
    AssistantControl,
    AssistantTurn,
    BatchItem,
    ChatAction,
    ChatMenu,
    DownloadBatch,
    LibraryAsset,
    Profile,
    TelegramBinding,
    TelegramEvent,
    TelegramPairing,
    TelegramState,
    Transfer,
    Watch,
)


async def snapshot(settings):
    db = Database(settings)
    try:
        async with db.sessions() as session:
            counts = {
                model.__tablename__: await session.scalar(select(func.count()).select_from(model))
                for model in (
                    AssistantControl,
                    AssistantTurn,
                    ChatAction,
                    ChatMenu,
                    DownloadBatch,
                    BatchItem,
                    Transfer,
                    LibraryAsset,
                    Watch,
                    TelegramState,
                    TelegramPairing,
                    TelegramBinding,
                    TelegramEvent,
                )
            }
            profile = await session.scalar(select(Profile.id))
            assert profile
            return counts, str(profile)
    finally:
        await db.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--expect-private-gemini-key", action="store_true")
    parser.add_argument(
        "--expected-config-hash",
        default="f557f5e826075939a8422797d653a1ad326d4bbd37f3644dbc306bf9fa075c51",
    )
    args = parser.parse_args()
    assert __version__ == "0.18.1" and SCHEMA_REVISION == "0020_search_grouping"
    settings = load_settings()
    assert (
        hashlib.sha256(Path("/etc/media-platform/config.toml").read_bytes()).hexdigest()
        == args.expected_config_hash
    )
    for connection in (settings.telegram, settings.gemini):
        assert (
            not connection.enabled
            and connection.base_url is None
            and connection.credential_file is None
        )
    assert settings.gemini.model is None
    runtime = gemini_public(settings)
    assert not runtime["enabled"] and not runtime["free_project_confirmed"]
    assert runtime["has_key"] == args.expect_private_gemini_key
    before, profile = asyncio.run(snapshot(settings))
    assert before["transfers"] == before["library_assets"] == 1
    assert before["assistant_control"] in {0, 1}
    assert all(v == 0 for k, v in before.items() if k not in {"transfers", "library_assets", "assistant_control"})
    private = Path("/var/lib/media-platform/live-test/credentials.json")
    assert private.stat().st_mode & 0o777 == 0o600
    client = Client(json.loads(private.read_text()))
    report = {
        "timestamp": datetime.now(UTC).isoformat(),
        "application": __version__,
        "schema": SCHEMA_REVISION,
        "configuration_byte_for_byte_preserved": True,
        "configured_anime_sites": settings.anime_sites,
        "household_counts": before,
        "private_gemini_key_saved": runtime["has_key"],
        "live_gemini_disabled_pending_free_project_confirmation": True,
    }
    try:
        status = client.call("GET", "/integrations")
        assert status["telegram"]["state"] == status["gemini"]["state"] == "disabled"
        assert status["gemini"]["implemented"] and not status["gemini"]["restore_review_required"]
        report["integration_status_api"] = status
        request = urllib.request.Request(
            f"http://127.0.0.1:8765/api/v1/assistant/profiles/{profile}/proposals",
            data=json.dumps({"message": "Check disabled assistant"}).encode(),
            method="POST",
            headers={
                "Authorization": "Bearer " + client.token,
                "Content-Type": "application/json",
                "Idempotency-Key": "native-disabled-assistant-check",
            },
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            opener.open(request, timeout=10)
            raise AssertionError("Disabled assistant unexpectedly accepted a request")
        except urllib.error.HTTPError as error:
            assert error.code == 409 and json.load(error)["error"]["code"] == "integration_disabled"
        report["disabled_assistant_rejected_without_receipt"] = True
        assert client.call("GET", f"/acquisition/profiles/{profile}/watches") == []
        assert len(client.call("GET", f"/downloads/profiles/{profile}")) == 1
        after, _ = asyncio.run(snapshot(settings))
        assert after == before
        report["household_actions_unchanged"] = True
        for name, expected in (("ActiveState", "inactive"), ("UnitFileState", "disabled")):
            value = subprocess.check_output(
                [
                    "systemctl",
                    "show",
                    "media-platform-telegram.service",
                    "--property=" + name,
                    "--value",
                ],
                text=True,
            ).strip()
            assert value == expected
        report["telegram_unit_inactive_and_disabled"] = True
        report["status"] = "passed"
    finally:
        client.call("POST", "/auth/logout")
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
