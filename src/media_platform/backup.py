"""Private configuration/database bundles. No media, extraction or destructive restore."""

import hashlib
import json
import os
import pwd
import re
import stat
import subprocess
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy.engine import make_url

from media_platform import SCHEMA_REVISION, __version__
from media_platform.config import Settings
from media_platform.storage import DownloadError, open_directory, open_file, write_all

PG = Path("/usr/lib/postgresql/18/bin")


def service_running(unit: str) -> bool:
    """Include startup/reload: these processes can write during a metadata backup."""
    state = subprocess.run(
        ["systemctl", "is-active", unit], capture_output=True, text=True, timeout=10
    ).stdout.strip()
    return state in {"active", "activating", "reloading"}


def pg(
    settings: Settings, program: str, args: list[str], **kwargs: Any
) -> subprocess.CompletedProcess[Any]:
    url = make_url(settings.database_url.get_secret_value())
    env = {k: v for k, v in os.environ.items() if not k.startswith("PG")}
    env.update(
        PGDATABASE=url.database or "",
        PGUSER=url.username or pwd.getpwuid(os.geteuid()).pw_name,
        PGHOST=str(url.query.get("host") or url.host or "/var/run/postgresql"),
        PGPORT=str(url.port or url.query.get("port") or 5432),
        PGCONNECT_TIMEOUT="5",
    )
    if url.password:
        env["PGPASSWORD"] = url.password
    if url.query.get("sslmode"):
        env["PGSSLMODE"] = str(url.query["sslmode"])
    identity: dict[str, Any] = {}
    if os.geteuid() == 0:
        user = pwd.getpwnam(env["PGUSER"])
        if user.pw_uid == 0:
            raise DownloadError("backup_database_identity_invalid")
        identity.update(user=user.pw_uid, group=user.pw_gid, extra_groups=[])
    try:
        return subprocess.run(
            [str(PG / program), *args],
            env=env,
            check=True,
            stderr=subprocess.PIPE,
            timeout=1800,
            **identity,
            **kwargs,
        )
    except subprocess.SubprocessError, OSError, KeyError:
        # Neither SQL error text nor connection parameters cross this boundary.
        raise DownloadError("backup_database_operation_failed") from None


def sql(settings: Settings, query: str) -> str:
    return str(
        pg(
            settings,
            "psql",
            ["-X", "-A", "-t", "-v", "ON_ERROR_STOP=1"],
            input=query,
            text=True,
            stdout=subprocess.PIPE,
        ).stdout
    ).strip()


def protected_directory(path: Path) -> int:
    fd = open_directory(path)
    info = os.fstat(fd)
    if info.st_uid != os.geteuid() or info.st_mode & 0o077:
        os.close(fd)
        raise DownloadError("backup_directory_not_private")
    return fd


def read_private(path: Path, maximum: int = 16 * 1024 * 1024) -> bytes:
    parent = open_directory(path.parent)
    try:
        fd = open_file(parent, path.name)
        try:
            if os.fstat(fd).st_nlink != 1 or os.fstat(fd).st_size > maximum:
                raise DownloadError("backup_file_invalid")
            with os.fdopen(os.dup(fd), "rb") as stream:
                return stream.read(maximum + 1)
        finally:
            os.close(fd)
    finally:
        os.close(parent)


def digest_file(path: Path) -> str:
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def write_private(path: Path, data: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        write_all(fd, data)
        os.fsync(fd)
    finally:
        os.close(fd)


def create(
    settings: Settings, config: Path, parent: Path, release: Path | None = None
) -> dict[str, Any]:
    """Caller must quiesce API/workers. Parent must already be private and non-symlinked."""
    parent_fd = protected_directory(parent)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
    temporary = parent / ("incomplete-" + stamp)
    temporary.mkdir(mode=0o700)
    try:
        schema = sql(settings, "SELECT version_num FROM alembic_version;")
        if schema != SCHEMA_REVISION:
            raise DownloadError("backup_schema_mismatch")
        manifest: dict[str, Any] = {
            "format": 1,
            "application": __version__,
            "schema": schema,
            "created_at": datetime.now(UTC).isoformat(),
            "media_included": False,
            "files": {},
            "resources_missing": 0,
            "restore_requires_review": True,
        }
        # The source config may be root:service 0640; the destination is always 0600.
        config_fd = os.open(config, os.O_RDONLY | os.O_NOFOLLOW)
        try:
            info = os.fstat(config_fd)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_nlink != 1
                or info.st_size > 1048576
                or info.st_mode & 0o022
            ):
                raise DownloadError("backup_configuration_unsafe")
            write_private(temporary / "config.toml", os.read(config_fd, 1048577))
        finally:
            os.close(config_fd)
        database = temporary / "database.dump"
        descriptor = os.open(database, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "wb") as output:
            pg(settings, "pg_dump", ["--format=custom", "--no-owner", "--no-acl"], stdout=output)
            output.flush()
            os.fsync(output.fileno())
        with database.open("rb") as source:
            pg(settings, "pg_restore", ["--list"], stdin=source, stdout=subprocess.DEVNULL)
        names = json.loads(
            sql(
                settings,
                "SELECT coalesce(json_agg(name), '[]') FROM (SELECT 'resource-'||id||'.secret' AS name FROM http_resources UNION SELECT 'torrent-resource-'||id||'.secret' FROM torrent_resources WHERE NOT retired UNION SELECT endpoint_name FROM provider_feeds UNION SELECT cache_name FROM provider_feeds WHERE cache_name IS NOT NULL) names;",
            )
        )
        resources = temporary / "resources"
        resources.mkdir(mode=0o700)
        if len(names) > 50000:
            raise DownloadError("backup_resource_limit")
        # Resource files are owned by the service user, so root reads with a guarded dirfd.
        stage_fd = open_directory(settings.download_staging_dir) if names else -1
        try:
            for name in names:
                if not re.fullmatch(
                    r"(?:resource|torrent-resource|feed|feed-cache|manifest)-[a-zA-Z0-9.-]+\.(?:secret|cache)",
                    name,
                ):
                    raise DownloadError("backup_resource_name_invalid")
                try:
                    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=stage_fd)
                except FileNotFoundError:
                    manifest["resources_missing"] += 1
                    continue
                try:
                    info = os.fstat(fd)
                    if (
                        not stat.S_ISREG(info.st_mode)
                        or info.st_nlink != 1
                        or info.st_mode & 0o077
                        or info.st_size > 16 * 1024 * 1024
                    ):
                        raise DownloadError("backup_resource_unsafe")
                    with os.fdopen(os.dup(fd), "rb") as source:
                        write_private(resources / name, source.read(16 * 1024 * 1024 + 1))
                finally:
                    os.close(fd)
        finally:
            if stage_fd >= 0:
                os.close(stage_fd)
        if release:
            for name in ("application.whl", "requirements.lock", "ready.json"):
                candidate = release / name
                if candidate.exists():
                    if candidate.is_symlink() or not candidate.is_file():
                        raise DownloadError("backup_release_unsafe")
                    write_private(temporary / name, candidate.read_bytes())
        for path in sorted(temporary.rglob("*")):
            if path.is_file():
                manifest["files"][path.relative_to(temporary).as_posix()] = {
                    "size_bytes": path.stat().st_size,
                    "sha256": digest_file(path),
                }
        write_private(temporary / "manifest.json", (json.dumps(manifest, indent=2) + "\n").encode())
        for directory in (resources, temporary):
            fd = open_directory(directory)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        final = parent / ("backup-" + stamp)
        temporary.rename(final)
        os.fsync(parent_fd)
        return {
            "backup": str(final),
            "application": __version__,
            "schema": schema,
            "media_included": False,
            "files": len(manifest["files"]),
            "resources_missing": manifest["resources_missing"],
        }
    finally:
        os.close(parent_fd)


def validate(bundle: Path) -> dict[str, Any]:
    root = protected_directory(bundle)
    os.close(root)
    manifest = json.loads(read_private(bundle / "manifest.json", 16 * 1024 * 1024))
    if manifest.get("format") != 1 or not isinstance(manifest.get("files"), dict):
        raise DownloadError("backup_manifest_invalid")
    if (
        not {"database.dump", "config.toml"} <= manifest["files"].keys()
        or len(manifest["files"]) > 50010
    ):
        raise DownloadError("backup_manifest_invalid")
    for name, expected in manifest["files"].items():
        if name not in {
            "database.dump",
            "config.toml",
            "application.whl",
            "requirements.lock",
            "ready.json",
        } and not re.fullmatch(r"resources/[a-zA-Z0-9.-]+\.(?:secret|cache)", name):
            raise DownloadError("backup_path_invalid")
        path = bundle / name
        parent = protected_directory(path.parent)
        fd = open_file(parent, path.name)
        os.close(parent)
        try:
            info = os.fstat(fd)
            if info.st_nlink != 1 or info.st_size != expected["size_bytes"]:
                raise DownloadError("backup_checksum_mismatch")
            with os.fdopen(os.dup(fd), "rb") as source:
                actual = hashlib.file_digest(source, "sha256").hexdigest()
            if actual != expected["sha256"]:
                raise DownloadError("backup_checksum_mismatch")
        finally:
            os.close(fd)
    return manifest


def restore_database(bundle: Path, target: Settings) -> dict[str, Any]:
    manifest = validate(bundle)
    if manifest["schema"] != SCHEMA_REVISION or manifest["application"] != __version__:
        raise DownloadError("restore_requires_matching_application")
    # Never pass --clean/--create. The operator supplies a separate, already-created empty DB.
    count = sql(
        target,
        "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname NOT LIKE 'pg_%' AND n.nspname <> 'information_schema';",
    )
    if count != "0":
        raise DownloadError("restore_target_not_empty")
    with (bundle / "database.dump").open("rb") as source:
        pg(
            target,
            "pg_restore",
            [
                "--dbname=" + (make_url(target.database_url.get_secret_value()).database or ""),
                "--no-owner",
                "--no-acl",
                "--single-transaction",
                "--exit-on-error",
            ],
            stdin=source,
            stdout=subprocess.DEVNULL,
        )
    schema = sql(target, "SELECT version_num FROM alembic_version;")
    if schema != SCHEMA_REVISION:
        raise DownloadError("restore_schema_mismatch")
    sql(
        target,
        """BEGIN;
UPDATE auth_sessions SET revoked_at=clock_timestamp() WHERE revoked_at IS NULL;
UPDATE playback_sessions SET closed_at=clock_timestamp(), state='closed', version=version+1 WHERE closed_at IS NULL;
UPDATE viewing_progress SET active_session_id=NULL;
UPDATE provider_feeds SET enabled=false, version=version+1;
UPDATE watches SET enabled=false, version=version+1;
UPDATE anime_strategies SET enabled=false, requested='[]'::jsonb, version=version+1, error_code='restore_review_required';
UPDATE job_attempts SET outcome='interrupted', error_code='restore_review_required', finished_at=clock_timestamp() WHERE outcome='running';
UPDATE jobs SET state='cancelled', lease_token=NULL, lease_until=NULL, worker_id=NULL, error_code='restore_review_required', finished_at=clock_timestamp() WHERE state IN ('queued','running');
UPDATE transfers SET state='paused', version=version+1, bytes_per_second=0, reservation_bytes=0, error_code='restore_review_required' WHERE state NOT IN ('completed','cancelled');
UPDATE download_plans SET state='stale', version=version+1, token_hash=NULL, token_expires_at=NULL, token_session_id=NULL WHERE state IN ('proposed','authorized');
UPDATE library_scans SET state='failed', error_code='restore_review_required' WHERE state IN ('queued','running');
UPDATE library_assets SET integrity_state='unchecked', checked_at=NULL;
UPDATE telegram_states SET suspended=true;
UPDATE telegram_pairings SET consumed_at=clock_timestamp() WHERE consumed_at IS NULL;
UPDATE telegram_bindings SET revoked_at=clock_timestamp() WHERE revoked_at IS NULL;
UPDATE telegram_events SET state='dropped', reply=NULL, payload='{}'::jsonb WHERE state IN ('pending','ready','sending');
INSERT INTO assistant_control (id,suspended,next_allowed_at) VALUES (1,true,clock_timestamp())
  ON CONFLICT (id) DO UPDATE SET suspended=true;
UPDATE assistant_turns SET state='invalidated', proposal='{}'::jsonb, error_code='restore_review_required';
UPDATE chat_actions SET state='invalidated', token_hash=NULL, result=NULL;
UPDATE download_batches SET sequence_suspended=true WHERE sequential;
UPDATE chat_menus SET token_hash=NULL, options='[]'::jsonb, results='{}'::jsonb;
UPDATE metadata_snapshots SET document='{}'::jsonb, expires_at=clock_timestamp();
UPDATE telegram_events SET markup=NULL;
COMMIT;""",
    )
    counts = json.loads(
        sql(
            target,
            "SELECT json_build_object('users',(SELECT count(*) FROM users),'profiles',(SELECT count(*) FROM profiles),'policies',(SELECT count(*) FROM profile_policies),'watches',(SELECT count(*) FROM watches),'assets',(SELECT count(*) FROM library_assets),'runnable_jobs',(SELECT count(*) FROM jobs WHERE state IN ('queued','running')));",
        )
    )
    return {
        "schema": schema,
        "counts": counts,
        "automatic_work_disabled": True,
        "sessions_revoked": True,
        "storage_reattachment_required": True,
        "media_restored": False,
    }


def cli_main() -> None:
    """Root-only native service orchestration; restore always targets a separate empty DB."""
    import argparse
    import fcntl

    from pydantic import SecretStr

    from media_platform.config import load_settings

    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    creating = commands.add_parser("create")
    creating.add_argument("--directory", type=Path, default=Path("/var/backups/media-platform"))
    checking = commands.add_parser("verify")
    checking.add_argument("bundle", type=Path)
    restoring = commands.add_parser("restore-database")
    restoring.add_argument("bundle", type=Path)
    restoring.add_argument(
        "--database",
        required=True,
        help="An existing empty database on the configured PostgreSQL instance",
    )
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error("Run locally as root; backups are private and service quiescence is required")
    os.environ.setdefault("MEDIA_CONFIG", "/etc/media-platform/config.toml")
    try:
        settings = load_settings()
        if args.action == "verify":
            manifest = validate(args.bundle)
            result = {
                "status": "verified",
                "application": manifest["application"],
                "schema": manifest["schema"],
                "files": len(manifest["files"]),
            }
        elif args.action == "restore-database":
            source = make_url(settings.database_url.get_secret_value())
            if (
                not re.fullmatch(r"[a-z][a-z0-9_]{0,62}", args.database)
                or args.database == source.database
            ):
                raise DownloadError("restore_requires_separate_database")
            target = settings.model_copy(
                update={
                    "database_url": SecretStr(
                        source.set(database=args.database).render_as_string(hide_password=False)
                    )
                }
            )
            result = restore_database(args.bundle, target)
        else:
            args.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            parent = protected_directory(args.directory)
            lock = open_file(parent, ".maintenance.lock", os.O_RDWR | os.O_CREAT)
            os.close(parent)
            active = []
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                for unit in (
                    "media-platform-telegram.service",
                    "media-platform-api.service",
                    "media-platform-worker.service",
                ):
                    if service_running(unit):
                        active.append(unit)
                        subprocess.run(
                            ["systemctl", "stop", unit],
                            check=True,
                            capture_output=True,
                            timeout=180,
                        )
                release = Path("/opt/media-platform/current").resolve(strict=True)
                result = create(settings, Path(os.environ["MEDIA_CONFIG"]), args.directory, release)
                validate(Path(result["backup"]))
            finally:
                try:
                    if active:
                        subprocess.run(
                            ["systemctl", "start", *active],
                            check=True,
                            capture_output=True,
                            timeout=90,
                        )
                finally:
                    os.close(lock)
        print(json.dumps(result))
    except Exception as error:
        print(
            json.dumps(
                {
                    "error": error.code
                    if isinstance(error, DownloadError)
                    else "backup_operation_failed"
                }
            )
        )
        raise SystemExit(1) from None
