"""Review or apply a native code rollback only when database schemas match exactly."""

import argparse
import fcntl
import json
import os
import re
import shutil
import subprocess
import time
import urllib.request
from pathlib import Path


def run(*args):
    return subprocess.run(
        args, check=True, capture_output=True, text=True, timeout=90
    ).stdout.strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", required=True, help="Reviewed 16-character release hash")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if os.geteuid() != 0 or not re.fullmatch(r"[0-9a-f]{16}", args.release):
        parser.error("Run as root with a reviewed installed release hash")
    current = Path("/opt/media-platform/current")
    previous = current.resolve(strict=True)
    release = Path("/opt/media-platform/releases") / args.release
    if (
        release.is_symlink()
        or not release.is_dir()
        or release.stat().st_uid != 0
        or release.stat().st_mode & 0o022
    ):
        raise SystemExit("Unsafe or missing target release")
    lock = os.open(
        "/var/backups/media-platform/.maintenance.lock",
        os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW,
        0o600,
    )
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        info = json.loads(
            run(
                str(release / "venv/bin/python"),
                "-c",
                "import json,media_platform as m; print(json.dumps({'version':m.__version__,'schema':m.SCHEMA_REVISION}))",
            )
        )
        schema = run(
            "runuser",
            "-u",
            "postgres",
            "--",
            "psql",
            "-X",
            "-A",
            "-t",
            "-d",
            "media_platform",
            "-c",
            "SELECT version_num FROM alembic_version",
        )
        if schema != info["schema"]:
            raise SystemExit(
                "Schema mismatch: restore a matching application/database backup into a separate target; no services or data changed"
            )
        run(
            "runuser",
            "-u",
            "media-platform",
            "--",
            "env",
            "MEDIA_CONFIG=/etc/media-platform/config.toml",
            str(release / "venv/bin/media-platform"),
            "status",
        )
        units = ("media-platform-api.service", "media-platform-worker.service")
        optional = "media-platform-telegram.service"
        optional_active = subprocess.run(
            ["systemctl", "is-active", optional], capture_output=True, text=True
        ).stdout.strip() in {"active", "activating", "reloading"}
        if (release / "units" / optional).is_file() and (previous / "units" / optional).is_file():
            units = (*units, optional)
        elif optional_active:
            raise SystemExit(
                "Active Telegram worker lacks compatible retained units; no changes made"
            )
        start_units = tuple(unit for unit in units if unit != optional or optional_active)
        for folder in (release, previous):
            if any(not (folder / "units" / unit).is_file() for unit in units):
                raise SystemExit("Release lacks preserved service units; no changes made")
        result = {
            "target_release": str(release),
            "version": info["version"],
            "schema": schema,
            "configuration_preserved": True,
            "database_changed": False,
            "applied": False,
        }
        if args.apply:

            def activate(folder):
                pending = current.with_name("current.rollback")
                if pending.exists() or pending.is_symlink():
                    raise RuntimeError("An unfinished rollback switch exists")
                pending.symlink_to(folder)
                pending.replace(current)
                for unit in units:
                    shutil.copy2(folder / "units" / unit, Path("/etc/systemd/system") / unit)
                run("systemctl", "daemon-reload")
                run("systemctl", "start", *start_units)

            run("systemctl", "stop", *units)
            try:
                activate(release)
                for attempt in range(45):
                    try:
                        with urllib.request.urlopen(
                            "http://127.0.0.1:8765/health/ready", timeout=2
                        ) as response:
                            ready = json.load(response)
                        if ready["version"] != info["version"]:
                            raise RuntimeError("Unexpected version")
                        break
                    except OSError:
                        if attempt == 44:
                            raise
                        time.sleep(1)
                result["applied"] = True
            except Exception:
                run("systemctl", "stop", *units)
                activate(previous)
                raise SystemExit("Rollback readiness failed; previous release restored") from None
        if args.output:
            args.output.write_text(json.dumps(result, indent=2) + "\n")
        print(json.dumps(result, indent=2))
    finally:
        os.close(lock)


if __name__ == "__main__":
    main()
