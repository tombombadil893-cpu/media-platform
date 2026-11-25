"""Read-only Milestone 1.7 native-installation acceptance; no users or feeds are seeded."""

import argparse
import hashlib
import json
import os
import subprocess
from pathlib import Path

from check_services import await_ready, request, run, sql


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--before", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    assert os.geteuid() == 0, "Run as root in MediaPlatform-Dev"
    workspace = Path(__file__).resolve().parents[1]
    before = json.loads(args.before.read_text())
    release = Path("/opt/media-platform/current").resolve()
    package = next(release.glob("venv/lib/python*/site-packages/media_platform"))
    source = workspace / "src/media_platform"
    files = [p for p in source.rglob("*") if p.suffix in {".py", ".mako"}]
    assert all(sha(p) == sha(package / p.relative_to(source)) for p in files)
    for name, value in before["previous_migrations"].items():
        assert sha(package / "migrations/versions" / name) == value
    assert sha(Path("/etc/media-platform/config.toml")) == before["config_sha256"]
    counts = {t: int(sql("SELECT count(*) FROM " + t)) for t in before["counts_before"]}
    assert counts == before["counts_before"]
    roots = sql(
        "SELECT json_agg(row_to_json(s)) FROM (SELECT id,kind,path,filesystem_id,inode,marker FROM storage_roots ORDER BY kind) s"
    )
    assert roots == before["storage_identity"]
    assert all(
        sorted(p.name for p in Path(r["path"]).iterdir()) == [".media-platform-root"]
        for r in json.loads(roots)
    )
    empty = [
        "torrent_resources",
        "torrent_tasks",
        "download_batches",
        "batch_items",
    ]
    assert all(sql("SELECT count(*) FROM " + table) == "0" for table in empty)
    python = release / "venv/bin/python"
    code = """
import importlib.metadata, json
from media_platform import __version__, SCHEMA_REVISION
from media_platform.api import create_app
from media_platform.config import load_settings
from media_platform.torrent_engine import native
s=load_settings()
print(json.dumps({'version':__version__,'schema':SCHEMA_REVISION,'openapi_paths':len(create_app(s).openapi()['paths']),
 'native_libtorrent':native().__version__,'torrent_enabled':s.torrent_enabled,
 'torrent_allow_public_peers':s.torrent_allow_public_peers,'torrent_allow_loopback_peers':s.torrent_allow_loopback_peers,
 'torrent_tracker_origins':s.torrent_tracker_origins,'provider_origins':s.provider_origins,'download_origins':s.download_origins,
 'provider_allow_loopback_http':s.provider_allow_loopback_http,'download_allow_loopback_http':s.download_allow_loopback_http,
 'installed_dependencies':{d.metadata['Name'].lower().replace('_','-'):d.version for d in importlib.metadata.distributions()}}))
"""
    info = json.loads(
        run(
            "/usr/sbin/runuser",
            "-u",
            "media-platform",
            "--",
            "/usr/bin/env",
            "MEDIA_CONFIG=/etc/media-platform/config.toml",
            str(python),
            "-c",
            code,
        )
    )
    assert (info["version"], info["schema"]) == ("0.6.0", "0006_torrents_batches")
    assert (
        info["provider_origins"]
        == info["download_origins"]
        == info["torrent_tracker_origins"]
        == []
    )
    assert not any(
        info[k]
        for k in ("torrent_enabled", "torrent_allow_public_peers", "torrent_allow_loopback_peers")
    )
    assert info["native_libtorrent"] == "2.0.12.0"
    assert not info["provider_allow_loopback_http"] and not info["download_allow_loopback_http"]
    for line in (workspace / "requirements.lock").read_text().splitlines():
        if line and not line.startswith("#"):
            name, version = line.split("==")
            assert info["installed_dependencies"][name.lower().replace("_", "-")] == version
    del info["installed_dependencies"]
    for arguments in (("status",), ("torrent-resource", "--help"), ("torrent-inspect", "--help")):
        run(
            "/usr/sbin/runuser",
            "-u",
            "media-platform",
            "--",
            "/usr/bin/env",
            "MEDIA_CONFIG=/etc/media-platform/config.toml",
            str(release / "venv/bin/media-platform"),
            *arguments,
        )
    ready = await_ready()
    unauthorized = {
        path: request(path)[0]
        for path in (
            "/api/v1/batches/profiles/00000000-0000-0000-0000-000000000001",
            "/api/v1/downloads/00000000-0000-0000-0000-000000000001/torrent",
        )
    }
    assert set(unauthorized.values()) == {401}
    pip = subprocess.run(
        [str(python), "-m", "pip", "check"], check=True, text=True, capture_output=True
    ).stdout.strip()
    report = {
        **info,
        "release": str(release),
        "ready": ready,
        "source_matches_installed_files": len(files),
        "earlier_five_migrations_unchanged": True,
        "configuration_preserved": True,
        "data_counts_preserved": counts,
        "storage_identity_preserved": True,
        "storage_marker_only": True,
        "new_tables_empty": empty,
        "runtime_lock_matches": True,
        "cli_status_and_torrent_help": "passed",
        "unauthenticated_routes": unauthorized,
        "pip_check": pip,
    }
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"version": info["version"], "schema": info["schema"], "checks": "passed"}))


if __name__ == "__main__":
    main()
