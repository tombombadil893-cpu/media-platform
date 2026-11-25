"""Read-only acceptance of the installed app and user-authorized real torrent import."""

import argparse
import asyncio
import hashlib
import importlib.metadata
import json
from pathlib import Path

from sqlalchemy import select

from media_platform import SCHEMA_REVISION, __version__
from media_platform.config import load_settings
from media_platform.db import Database
from media_platform.models import LibraryAsset, ProviderFeed, TorrentResource, TorrentTask, Transfer


async def inspect():
    settings = load_settings()
    db = Database(settings)
    try:
        assert await db.ready()
        async with db.sessions() as session:
            feed = await session.scalar(
                select(ProviderFeed).where(ProviderFeed.adapter == "aniliberty_v1")
            )
            assert feed and feed.last_success_at and not feed.error_code
            row = await session.scalar(select(Transfer).order_by(Transfer.created_at.desc()))
            assert row and row.state == "completed", row.error_code if row else "no_transfer"
            task = await session.get(TorrentTask, row.id)
            resource = await session.get(TorrentResource, row.torrent_resource_id)
            asset = await session.get(LibraryAsset, row.asset_id)
            assert (
                task.network_complete
                and task.stopped_at
                and task.cleaned_at
                and not task.cleanup_error
            )
            assert task.stopped_at <= row.completed_at <= task.cleaned_at
            assert resource.retired and asset and asset.sha256 == row.sha256
            assert not (settings.download_staging_dir / ("torrent-" + str(row.id))).exists()
            assert not (
                settings.download_staging_dir / f"torrent-resource-{resource.id}.secret"
            ).exists()
            path = settings.download_library_dir / asset.relative_name
            with path.open("rb") as f:
                assert hashlib.file_digest(f, "sha256").hexdigest() == asset.sha256
            assert path.stat().st_size == asset.size_bytes
            assert asset.media_report["decode_checked"]
            assert asset.media_report["integrity_basis"] == "bittorrent_v1"
            return {
                "application": __version__,
                "schema": SCHEMA_REVISION,
                "ready": True,
                "provider": feed.provider,
                "adapter": feed.adapter,
                "transfer_id": str(row.id),
                "state": row.state,
                "media_path": str(path),
                "media_report": asset.media_report,
                "stopped_at": task.stopped_at.isoformat(),
                "imported_at": row.completed_at.isoformat(),
                "cleaned_at": task.cleaned_at.isoformat(),
                "owned_torrent_data_removed": True,
                "library_sha256_rechecked": True,
                "speech_recognition_performed": False,
                "environment": "WSL Ubuntu; not the physical Gen8",
            }
    finally:
        await db.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = asyncio.run(inspect())
    distribution = importlib.metadata.distribution("media-platform")
    source = Path(__file__).resolve().parents[1] / "src"
    compared = 0
    for item in distribution.files or []:
        if str(item).startswith("media_platform/") and item.suffix in {".py", ".mako"}:
            assert (
                distribution.locate_file(item).read_bytes() == (source / str(item)).read_bytes()
            ), str(item)
            compared += 1
    report["installed_package_files_match"] = compared
    private = Path("/var/lib/media-platform/live-test/credentials.json")
    assert private.stat().st_mode & 0o777 == 0o600
    report["private_credentials_mode"] = "0600"
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
