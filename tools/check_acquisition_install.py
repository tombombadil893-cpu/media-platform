"""Read-only household API/provider search acceptance. Never selects/queues media."""

import argparse
import asyncio
import hashlib
import json
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path

from aniliberty_live_test import Client
from sqlalchemy import func, select

from media_platform import __version__
from media_platform.config import load_settings
from media_platform.db import SCHEMA_REVISION, Database
from media_platform.models import (
    CatalogueEpisode,
    CatalogueTitle,
    DownloadPlan,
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
            title = await session.scalar(
                select(CatalogueTitle)
                .join(CatalogueEpisode)
                .join(DownloadPlan, DownloadPlan.episode_id == CatalogueEpisode.id)
                .join(Transfer, Transfer.plan_id == DownloadPlan.id)
                .where(Transfer.state == "completed")
            )
            assert profile and title
            return counts, str(profile), str(title.id), title.name
    finally:
        await db.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--live-search", action="store_true")
    args = parser.parse_args()
    settings = load_settings()
    assert __version__ == "0.10.0"
    config_hash = hashlib.sha256(Path("/etc/media-platform/config.toml").read_bytes()).hexdigest()
    assert config_hash == "f557f5e826075939a8422797d653a1ad326d4bbd37f3644dbc306bf9fa075c51"
    assert not settings.telegram.enabled and settings.telegram.base_url is None
    assert settings.telegram.credential_file is None
    assert not settings.gemini.enabled and settings.gemini.base_url is None
    assert settings.gemini.credential_file is None and settings.gemini.model is None
    before, profile, title, title_name = asyncio.run(snapshot(settings))
    assert before["transfers"] == before["library_assets"] == 1
    assert before["watches"] == 0
    assert all(value == 0 for key, value in before.items() if key.startswith("telegram_"))
    private = Path("/var/lib/media-platform/live-test/credentials.json")
    assert private.is_file() and private.stat().st_mode & 0o777 == 0o600
    client = Client(json.loads(private.read_text()))
    report = {
        "timestamp": datetime.now(UTC).isoformat(),
        "application": __version__,
        "schema": SCHEMA_REVISION,
        "configuration_byte_for_byte_preserved": True,
        "household_counts": before,
    }
    try:
        report["integration_status_api"] = client.call("GET", "/integrations")
        prefix = f"/acquisition/profiles/{profile}"
        local = client.call("POST", prefix + "/search", {"query": title_name})
        assert any(c["title"]["id"] == title for c in local["candidates"])
        detail = client.call("GET", prefix + "/titles/" + title)
        assert detail["episodes"]
        report["local_search_and_episode_browsing"] = True
        assert client.call("GET", prefix + "/watches") == []
        if args.live_search:
            # Polling and search share a conservative cooldown. Wait once when a
            # scheduled poll just ran; never alter the provider budget to force it.
            for attempt in range(2):
                try:
                    result = client.call(
                        "POST",
                        prefix + "/search",
                        {"query": "Miira no Kaikata", "provider": "aniliberty"},
                    )
                    break
                except RuntimeError as error:
                    if attempt or not any(
                        code in str(error) for code in ("provider_cooldown", "transfer_busy")
                    ):
                        raise
                    for _ in range(61):
                        time.sleep(1)
            else:
                raise AssertionError("Provider search unavailable")
            match = next(r for r in result["results"] if r["release_id"] == 7264)
            assert match["title_id"] == title and match["mapping_status"] == "confirmed_title_only"
            assert match["acquisition_ready"] is False
            report["live_aniliberty_search"] = {
                "status": "passed",
                "reviewed_release_found": True,
                "exact_existing_title_link": True,
                "new_acquisition_authorized": False,
                "catalogue_dump_stored": False,
            }
        after, _, _, _ = asyncio.run(snapshot(settings))
        assert before == after
        report["no_new_downloads_watches_or_chat_rows"] = True
        for property_name, expected in (
            ("ActiveState", "inactive"),
            ("UnitFileState", "disabled"),
            ("StateDirectory", "media-platform"),
        ):
            value = subprocess.check_output(
                [
                    "systemctl",
                    "show",
                    "media-platform-telegram.service",
                    "--property=" + property_name,
                    "--value",
                ],
                text=True,
            ).strip()
            assert value == expected, property_name
        report["telegram_unit_disabled_with_private_state_directory"] = True
        report["status"] = "passed"
    finally:
        client.call("POST", "/auth/logout")
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
