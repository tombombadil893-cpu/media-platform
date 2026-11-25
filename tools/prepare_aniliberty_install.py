"""Private backup and explicit network configuration for the user-authorized live test."""

import argparse
import json
import os
import pwd
import re
import shutil
import subprocess
import tomllib
from datetime import UTC, datetime
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["backup", "enable"])
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    assert os.geteuid() == 0
    config = Path("/etc/media-platform/config.toml")
    if args.action == "backup":
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        folder = Path("/var/backups/media-platform")
        folder.mkdir(mode=0o700, exist_ok=True)
        archive = folder / f"before-aniliberty-{stamp}.dump"
        with archive.open("xb") as target:
            archive.chmod(0o600)
            subprocess.run(
                ["runuser", "-u", "postgres", "--", "pg_dump", "-Fc", "media_platform"],
                stdout=target,
                check=True,
            )
        subprocess.run(
            ["pg_restore", "--list", str(archive)], stdout=subprocess.DEVNULL, check=True
        )
        copied = folder / f"before-aniliberty-{stamp}.toml"
        shutil.copyfile(config, copied)
        copied.chmod(0o600)
        result = {
            "backup": str(archive),
            "config_backup": str(copied),
            "archive_listed": True,
            "restore_tested": False,
        }
    else:
        text = config.read_text()
        before = tomllib.loads(text)
        updates = {
            "provider_origins": ["https://api.anilibria.app"],
            "torrent_enabled": True,
            "torrent_allow_public_peers": True,
            "torrent_allow_http_trackers": True,
            "torrent_tracker_origins": ["http://tr.libria.fun:2710"],
            "torrent_stall_timeout": 300,
        }
        # Exact TOML top-level keys only; preserve every other configured value.
        for key, value in updates.items():
            literal = json.dumps(value)
            pattern = rf"(?m)^{key}\s*=.*$"
            text = (
                re.sub(pattern, f"{key} = {literal}", text)
                if re.search(pattern, text)
                else text + f"\n{key} = {literal}\n"
            )
        after = tomllib.loads(text)
        assert all(after[k] == v for k, v in before.items() if k not in updates)
        temporary = config.with_suffix(".new")
        temporary.write_text(text)
        temporary.chmod(0o640)
        os.chown(temporary, 0, pwd.getpwnam("media-platform").pw_gid)
        os.replace(temporary, config)
        subprocess.run(
            ["systemctl", "restart", "media-platform-api.service", "media-platform-worker.service"],
            check=True,
        )
        result = {"enabled": updates, "unrelated_configuration_preserved": True}
    args.output.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
