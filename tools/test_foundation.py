"""Run acceptance against a disposable, peer-authenticated PostgreSQL cluster on ext4."""

import argparse
import datetime
import json
import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

import psycopg
from alembic import command

from media_platform.config import Settings
from media_platform.migrate import migration_config, upgrade


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--generate-migration", metavar="REVISION")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--pytest-args", nargs=argparse.REMAINDER, default=[])
    args = parser.parse_args()
    if sys.platform != "linux" or os.getuid() == 0:
        raise SystemExit("Run as media-dev inside MediaPlatform-Dev WSL, not as root.")
    base = Path.home() / "media-platform-tests"
    base.mkdir(mode=0o700, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="run-", dir=base))
    socket = work / "socket"
    socket.mkdir(mode=0o700)
    pg_ctl = Path("/usr/lib/postgresql/18/bin/pg_ctl")

    def run(*argv, **kwargs):
        return subprocess.run(argv, check=True, text=True, **kwargs)

    run(
        str(pg_ctl.with_name("initdb")),
        "-D",
        str(work / "pgdata"),
        "--auth-local=peer",
        "--auth-host=reject",
        "--no-locale",
        "-E",
        "UTF8",
        stdout=subprocess.DEVNULL,
    )
    options = shlex.join(["-c", "listen_addresses=", "-c", f"unix_socket_directories={socket}"])
    run(
        str(pg_ctl),
        "-D",
        str(work / "pgdata"),
        "-l",
        str(work / "postgres.log"),
        "-o",
        options,
        "-w",
        "start",
        stdout=subprocess.DEVNULL,
    )
    report = {
        "timestamp": datetime.datetime.now(datetime.UTC).isoformat(),
        "environment": "MediaPlatform-Dev; Ubuntu 26.04; isolated PostgreSQL 18 on WSL ext4",
        "work_directory": str(work),
    }
    result = 1
    try:
        with psycopg.connect(host=str(socket), dbname="postgres", autocommit=True) as conn:
            conn.execute("CREATE DATABASE media_platform_test")
        url = f"postgresql+psycopg:///media_platform_test?host={socket}"
        os.environ.pop("MEDIA_CONFIG", None)
        os.environ["MEDIA_DATABASE_URL"] = url
        os.environ["MEDIA_TEST_DATABASE_URL"] = url
        temporary = work / "tmp"
        temporary.mkdir(mode=0o700)
        os.environ["TMPDIR"] = str(temporary)
        settings = Settings()
        if args.generate_migration:
            command.upgrade(migration_config(settings), "head")
            command.revision(
                migration_config(settings),
                message=args.generate_migration.split("_", 1)[-1],
                rev_id=args.generate_migration,
                autogenerate=True,
            )
            result = 0
        else:
            command.upgrade(migration_config(settings), "0001_foundation")
            with psycopg.connect(host=str(socket), dbname="media_platform_test") as conn:
                conn.execute(
                    "INSERT INTO users (id, username, password_hash, role, active) VALUES ('00000000-0000-0000-0000-000000000001', 'migration-fixture', 'not-a-real-password-hash', 'member', true)"
                )
            command.upgrade(migration_config(settings), "0002_catalogue")
            with psycopg.connect(host=str(socket), dbname="media_platform_test") as conn:
                conn.execute(
                    "INSERT INTO catalogue_titles (id, name, normalized, kind, format, version) VALUES ('00000000-0000-0000-0000-000000000002', 'Original migration fixture', 'original migration fixture', 'anime', 'series', 1)"
                )
            command.upgrade(migration_config(settings), "0003_planning")
            with psycopg.connect(host=str(socket), dbname="media_platform_test") as conn:
                conn.execute(
                    "INSERT INTO dub_groups (id, name, normalized, active, version) VALUES ('00000000-0000-0000-0000-000000000003', 'Original migration voices', 'original migration voices', true, 1)"
                )
            command.upgrade(migration_config(settings), "0004_downloads")
            with psycopg.connect(host=str(socket), dbname="media_platform_test") as conn:
                conn.execute(
                    "INSERT INTO storage_roots (id, kind, path, filesystem_id, inode, marker) VALUES ('00000000-0000-0000-0000-000000000004', 'staging', '/original-migration-fixture', '1234', 5678, '00000000-0000-0000-0000-000000000004')"
                )
            upgrade(settings)
            with psycopg.connect(host=str(socket), dbname="media_platform_test") as conn:
                assert conn.execute("SELECT filesystem_id, inode FROM storage_roots").fetchone() == ("1234", 5678)
            report["download_storage_data_preserved_on_upgrade"] = True
            with psycopg.connect(host=str(socket), dbname="media_platform_test") as conn:
                assert (
                    conn.execute(
                        "SELECT username FROM users WHERE id = '00000000-0000-0000-0000-000000000001'"
                    ).fetchone()[0]
                    == "migration-fixture"
                )
            report["foundation_data_preserved_on_upgrade"] = True
            with psycopg.connect(host=str(socket), dbname="media_platform_test") as conn:
                assert (
                    conn.execute("SELECT name FROM catalogue_titles").fetchone()[0]
                    == "Original migration fixture"
                )
            report["catalogue_data_preserved_on_upgrade"] = True
            with psycopg.connect(host=str(socket), dbname="media_platform_test") as conn:
                assert (
                    conn.execute("SELECT name FROM dub_groups").fetchone()[0]
                    == "Original migration voices"
                )
            report["planning_data_preserved_on_upgrade"] = True
            command.check(migration_config(settings))
            command.downgrade(migration_config(settings), "base")
            upgrade(settings)
            report["migration_roundtrip_and_schema_drift"] = "passed"
            process = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "pytest",
                    "-q",
                    "--junitxml",
                    str(work / "junit.xml"),
                    *args.pytest_args,
                ],
                cwd=Path(__file__).resolve().parents[1],
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            )
            print(process.stdout)
            result = process.returncode
            report["pytest_output"] = process.stdout
            report["exit_code"] = result
    finally:
        run(
            str(pg_ctl),
            "-D",
            str(work / "pgdata"),
            "-m",
            "fast",
            "-w",
            "stop",
            stdout=subprocess.DEVNULL,
        )
        report["temporary_postgres_stopped"] = True
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return result


if __name__ == "__main__":
    raise SystemExit(main())
