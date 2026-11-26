"""Explicit read-only public metadata smoke using the installed child and a disposable DB."""

import argparse
import asyncio
import hashlib
import json
import os
import shlex
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

import psycopg

import media_platform
from media_platform.config import Settings
from media_platform.metadata_transport import request
from media_platform.migrate import upgrade


async def check(settings, query):
    result = await request(settings, "search", query)
    assert result["results"], "No metadata result; choose another explicit query"
    first = result["results"][0]
    await asyncio.sleep(3)
    preview = await request(settings, "preview", first["show_id"])
    document = preview["document"]
    observation = document["observation"]
    assert observation["source_id"] == str(first["show_id"])
    assert document["attribution"].startswith("TVmaze:")
    assert all(not row["acquisition_ready"] for row in result["results"])
    return {
        "search_results": len(result["results"]),
        "preview_source_id": observation["source_id"],
        "source_episodes": len(observation["episodes"]),
        "synopsis_candidates": len(observation["synopses"]),
        "schedule_entries": len(document["schedule"]),
        "truncated": document["truncated"],
        "attribution_preserved": True,
        "canonical_import_or_acquisition": False,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--query", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    assert sys.platform == "linux" and os.getuid() != 0
    assert Path(media_platform.__file__).resolve().is_relative_to("/opt/media-platform/releases")
    for key in list(os.environ):
        if key.startswith("MEDIA_") or key == "CREDENTIALS_DIRECTORY":
            del os.environ[key]
    os.umask(0o077)
    base = Path.home() / "media-platform-tests"
    base.mkdir(mode=0o700, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="live-metadata-", dir=base))
    socket = work / "socket"
    socket.mkdir(mode=0o700)
    pg = Path("/usr/lib/postgresql/18/bin")

    def run(binary, *arguments):
        subprocess.run(
            [str(pg / binary), *arguments],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=45,
        )

    run(
        "initdb",
        "-D",
        str(work / "pgdata"),
        "--auth-local=peer",
        "--auth-host=reject",
        "--no-locale",
        "-E",
        "UTF8",
    )
    options = shlex.join(["-c", "listen_addresses=", "-c", f"unix_socket_directories={socket}"])
    run(
        "pg_ctl",
        "-D",
        str(work / "pgdata"),
        "-l",
        str(work / "postgres.log"),
        "-o",
        options,
        "-w",
        "start",
    )
    report = {
        "timestamp": datetime.now(UTC).isoformat(),
        "application": media_platform.__version__,
        "schema": media_platform.SCHEMA_REVISION,
        "status": "failed",
        "provider": "tvmaze",
        "live_public_requests": True,
        "installed_child_process": True,
        "household_configuration_and_database_untouched": True,
        "harness_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
    }
    try:
        with psycopg.connect(host=str(socket), dbname="postgres", autocommit=True) as connection:
            connection.execute("CREATE DATABASE metadata_smoke")
        settings = Settings(
            database_url=f"postgresql+psycopg:///metadata_smoke?host={socket}",
            metadata={"enabled": True, "base_url": "https://api.tvmaze.com"},
        )
        upgrade(settings)
        report.update(asyncio.run(check(settings, args.query)))
        report["status"] = "passed"
    except Exception as error:
        report["failure_type"] = type(error).__name__
        report["error_code"] = getattr(error, "code", "metadata_smoke_failed")
    finally:
        run("pg_ctl", "-D", str(work / "pgdata"), "-m", "fast", "-w", "stop")
        report["temporary_postgres_stopped"] = True
        args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
    raise SystemExit(0 if report["status"] == "passed" else 1)


if __name__ == "__main__":
    main()
