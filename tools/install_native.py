"""Install a reviewed local wheel as native services. Never initializes a default login.

Run as root on Ubuntu 26.04 with PostgreSQL 18 and python3-venv already installed.
Does not delete databases, replace an existing configuration, or fetch application source.
"""

import argparse
import fcntl
import hashlib
import json
import os
import platform
import pwd
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path


def run(*args, **kwargs):
    return subprocess.run(args, check=True, text=True, **kwargs)


def sql(query, database="postgres"):
    return run(
        "/usr/sbin/runuser",
        "-u",
        "postgres",
        "--",
        "/usr/bin/psql",
        "-X",
        "-A",
        "-t",
        "-v",
        "ON_ERROR_STOP=1",
        "-d",
        database,
        input=query,
        capture_output=True,
    ).stdout.strip()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--wheel", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if sys.platform != "linux" or os.geteuid() != 0:
        raise SystemExit(
            "Run as root inside Ubuntu 26.04, explicitly selecting MediaPlatform-Dev for WSL."
        )
    release_info = platform.freedesktop_os_release()
    if release_info.get("ID") != "ubuntu" or release_info.get("VERSION_ID") != "26.04":
        raise SystemExit("This installer targets Ubuntu 26.04.")
    if sys.version_info[:2] != (3, 14):
        raise SystemExit("Python 3.14 is required.")
    maintenance = Path("/var/backups/media-platform")
    maintenance.mkdir(mode=0o700, parents=True, exist_ok=True)
    maintenance_lock = os.open(
        maintenance / ".maintenance.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600
    )
    fcntl.flock(maintenance_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    # Validate the pinned native ABI before changing accounts, services or the database.
    native_torrent = run(
        "/usr/bin/python3",
        "-c",
        "import libtorrent; print(libtorrent.__version__)",
        capture_output=True,
    ).stdout.strip()
    if native_torrent != "2.0.12.0":
        raise SystemExit("Install the verified Ubuntu python3-libtorrent 2.0.12 binding first.")
    media_tools = {}
    for name in ("ffmpeg", "ffprobe"):
        binary = Path("/usr/bin") / name
        if not binary.is_file() or not os.access(binary, os.X_OK):
            raise SystemExit(
                "Install the native Ubuntu ffmpeg package before this application release."
            )
        media_tools[name] = run(str(binary), "-version", capture_output=True).stdout.splitlines()[0]
    root = Path(__file__).resolve().parents[1]
    wheel = args.wheel.resolve(strict=True)
    if wheel.suffix != ".whl" or not wheel.name.startswith("media_platform-"):
        raise SystemExit("Supply the locally built media_platform wheel.")
    fingerprint = hashlib.sha256(wheel.read_bytes()).hexdigest()
    try:
        account = pwd.getpwnam("media-platform")
    except KeyError:
        run(
            "/usr/sbin/useradd",
            "--system",
            "--user-group",
            "--home-dir",
            "/var/lib/media-platform",
            "--shell",
            "/usr/sbin/nologin",
            "media-platform",
        )
        account = pwd.getpwnam("media-platform")
    if account.pw_uid == 0 or account.pw_shell != "/usr/sbin/nologin":
        raise SystemExit(
            "Existing media-platform OS account is unsuitable; no account was modified."
        )
    role = sql(
        "SELECT rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls FROM pg_roles WHERE rolname = 'media-platform';"
    )
    if role == "t":
        raise SystemExit("Existing database role is too privileged; refusing to reuse it.")
    if not role:
        sql(
            'CREATE ROLE "media-platform" LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;'
        )
    owner = sql("SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = 'media_platform';")
    if owner and owner != "media-platform":
        raise SystemExit("Existing database has a different owner; no ownership was changed.")
    if not owner:
        sql('CREATE DATABASE media_platform OWNER "media-platform";')
    sql("REVOKE ALL ON DATABASE media_platform FROM PUBLIC;")
    sql("REVOKE ALL ON SCHEMA public FROM PUBLIC;", "media_platform")

    config_dir = Path("/etc/media-platform")
    config_dir.mkdir(mode=0o750, exist_ok=True)
    os.chown(config_dir, 0, account.pw_gid)
    config = config_dir / "config.toml"
    if not config.exists():
        config.write_text((root / "deploy/config.example.toml").read_text())
        os.chown(config, 0, account.pw_gid)
        config.chmod(0o640)
    state_dir = Path("/var/lib/media-platform")
    state_dir.mkdir(mode=0o700, exist_ok=True)
    os.chown(state_dir, account.pw_uid, account.pw_gid)
    state_dir.chmod(0o700)
    releases = Path("/opt/media-platform/releases")
    releases.mkdir(parents=True, mode=0o755, exist_ok=True)
    release = releases / fingerprint[:16]
    if release.exists() and not (release / "ready.json").exists():
        raise SystemExit(f"Incomplete installation at {release}; inspect it before retrying.")
    if not release.exists():
        release.mkdir(mode=0o755)
        run(sys.executable, "-m", "venv", str(release / "venv"))
        python = str(release / "venv/bin/python")
        run(
            python,
            "-m",
            "pip",
            "install",
            "--disable-pip-version-check",
            "-r",
            str(root / "requirements.lock"),
        )
        run(python, "-m", "pip", "install", "--no-deps", str(wheel))
        run(python, "-m", "pip", "check")
        shutil.copy2(root / "requirements.lock", release / "requirements.lock")
        (release / "requirements.lock").chmod(0o644)
        shutil.copy2(wheel, release / "application.whl")
        (release / "application.whl").chmod(0o644)
        (release / "units").mkdir(mode=0o755)
        for name in (
            "media-platform-api.service",
            "media-platform-worker.service",
            "media-platform-telegram.service",
        ):
            shutil.copy2(root / "deploy/systemd" / name, release / "units" / name)
            (release / "units" / name).chmod(0o644)
        (release / "ready.json").write_text(json.dumps({"wheel_sha256": fingerprint}) + "\n")
    executable = str(release / "venv/bin/media-platform")
    units = ["media-platform-api.service", "media-platform-worker.service"]
    optional = "media-platform-telegram.service"
    optional_active = subprocess.run(
        ["systemctl", "is-active", optional], capture_output=True, text=True
    ).stdout.strip() in {"active", "activating", "reloading"}
    if optional_active:
        run("systemctl", "stop", optional)
    for name in units:
        existing = Path("/etc/systemd/system") / name
        if existing.exists():
            run("systemctl", "stop", name)
    run(
        "/usr/sbin/runuser",
        "-u",
        "media-platform",
        "--",
        "/usr/bin/env",
        "MEDIA_CONFIG=" + str(config),
        "PYTHONDONTWRITEBYTECODE=1",
        executable,
        "migrate",
    )
    current = Path("/opt/media-platform/current")
    if current.exists() and not current.is_symlink():
        raise SystemExit("Expected current release to be a symlink; refusing to replace it.")
    pending = current.with_name("current.new")
    if pending.exists() or pending.is_symlink():
        raise SystemExit("An unfinished release switch exists; inspect current.new.")
    pending.symlink_to(release)
    pending.replace(current)
    for name in [*units, optional]:
        destination = Path("/etc/systemd/system") / name
        destination.write_text((root / "deploy/systemd" / name).read_text())
        destination.chmod(0o644)
    for name in ("media-platform-backup.service", "media-platform-backup.timer"):
        destination = Path("/etc/systemd/system") / name
        destination.write_text((root / "deploy/systemd" / name).read_text())
        destination.chmod(0o644)
    run("systemctl", "daemon-reload")
    run("systemctl", "enable", "--now", *units)
    if optional_active:
        run("systemctl", "start", optional)
    # Uses only the default fresh-install port; custom configurations should use the CLI status command.
    run(
        "/usr/sbin/runuser",
        "-u",
        "media-platform",
        "--",
        "/usr/bin/env",
        "MEDIA_CONFIG=" + str(config),
        executable,
        "status",
    )
    import tomllib

    values = tomllib.loads(config.read_text())
    endpoint = f"http://127.0.0.1:{values.get('api_port', 8765)}/health/ready"
    for attempt in range(30):
        try:
            with urllib.request.urlopen(endpoint, timeout=2) as response:
                readiness = json.load(response)
            break
        except OSError:
            if attempt == 29:
                raise
            time.sleep(1)
    report = {
        "release": str(release),
        "wheel_sha256": fingerprint,
        "api": readiness,
        "services": {
            name: run("systemctl", "is-active", name, capture_output=True).stdout.strip()
            for name in units
        },
        "database_auth": "Unix socket peer; non-superuser media-platform role",
        "admin_account": "No default login created",
        "environment": release_info["PRETTY_NAME"],
        "media_tools": media_tools,
        "native_libtorrent": native_torrent,
    }
    if args.output:
        args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
    os.close(maintenance_lock)


if __name__ == "__main__":
    main()
