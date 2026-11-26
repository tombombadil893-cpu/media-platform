"""Finish a disposable browser preview with a populated viewing-history restore check.

Stops only serve/worker processes carrying that preview's exact private config.
The preview launcher must subsequently be stopped to close its fixture PostgreSQL.
"""

import argparse
import json
import os
import signal
import sys
import time
import tomllib
from pathlib import Path
from urllib.parse import urlsplit

from acceptance_platform import Client, require
from pydantic import SecretStr

from media_platform.backup import create, restore_database, sql
from media_platform.config import Settings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--receipt", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    receipt = json.loads(args.receipt.read_text())
    work = Path(receipt["work"]).resolve(strict=True)
    config = Path(receipt["config"]).resolve(strict=True)
    require(sys.platform == "linux" and os.getuid() != 0, "unprivileged WSL fixture only")
    require(receipt.get("fixture_only") is True, "fixture receipt required")
    require(work.is_relative_to(Path.home() / "media-platform-web-preview"), "private preview path")
    require(config.is_relative_to(work), "config belongs to preview")
    url = urlsplit(receipt["url"])
    require(url.hostname == "127.0.0.1" and url.port != 8765, "never use household API")
    client = Client(url.port)
    client.login(receipt["username"], receipt["password"])
    transfer = client.call("GET", f"/downloads/profiles/{receipt['profile_id']}")[0]
    player = client.call(
        "POST", "/web/playback", {"transfer_id": transfer["id"], "take_over": True}
    )
    client.call(
        "PATCH",
        "/web/playback/" + player["id"],
        {"version": 1, "position_ms": 1500, "state": "playing"},
    )

    processes = []
    expected = ("MEDIA_CONFIG=" + str(config)).encode()
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            command = (entry / "cmdline").read_bytes().split(b"\0")
            environment = (entry / "environ").read_bytes().split(b"\0")
            if (
                expected in environment
                and any(
                    Path(os.fsdecode(part)).name == "media-platform" for part in command if part
                )
                and any(kind in command for kind in (b"serve", b"worker"))
            ):
                processes.append(int(entry.name))
        except PermissionError, FileNotFoundError, ProcessLookupError:
            continue
    require(len(processes) >= 2, "identified preview API and worker")
    for pid in processes:
        os.kill(pid, signal.SIGTERM)
    deadline = time.monotonic() + 25
    while True:
        active = []
        for pid in processes:
            state = Path(f"/proc/{pid}/stat")
            if state.exists() and state.read_text().split(")", 1)[1].split()[0] != "Z":
                active.append(pid)
        if not active:
            break
        require(time.monotonic() < deadline, "preview processes stopped before backup")
        time.sleep(0.2)

    for key in list(os.environ):
        if key.startswith("MEDIA_") or key == "CREDENTIALS_DIRECTORY":
            del os.environ[key]
    settings = Settings(**tomllib.loads(config.read_text()))
    target = settings.model_copy(
        update={
            "database_url": SecretStr(
                f"postgresql+psycopg:///acceptance_restored?host={work / 'socket'}"
            )
        }
    )
    queries = {
        "viewing_progress": "SELECT profile_id, episode_id, position_ms, duration_ms, completed_at, updated_at, version FROM viewing_progress ORDER BY profile_id, episode_id",
        "title_preferences": "SELECT profile_id, title_id, saved, watched, version FROM title_preferences ORDER BY profile_id, title_id",
    }
    before = {name: sql(settings, query) for name, query in queries.items()}
    require(all(before.values()), "non-empty history and watchlist fixtures")
    require(
        int(sql(settings, "SELECT count(*) FROM playback_sessions WHERE closed_at IS NULL")) > 0,
        "live player before restore",
    )
    parent = work / "web-restore-backups"
    parent.mkdir(mode=0o700)
    backup = create(settings, config, parent)
    report = restore_database(Path(backup["backup"]), target)
    for name, query in queries.items():
        require(sql(target, query) == before[name], name + " preserved exactly")
    require(
        sql(target, "SELECT count(*) FROM playback_sessions WHERE closed_at IS NULL") == "0",
        "players closed",
    )
    require(
        sql(target, "SELECT count(*) FROM viewing_progress WHERE active_session_id IS NOT NULL")
        == "0",
        "progress ownership cleared",
    )
    report.update(
        status="passed",
        populated_history_preserved_exactly=True,
        populated_title_preferences_preserved_exactly=True,
        active_players_closed=True,
        fixture_only=True,
    )
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
