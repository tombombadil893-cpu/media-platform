import asyncio
import hashlib
import time
import uuid
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError
from sqlalchemy import select
from test_api import account
from test_downloads import download as download
from test_downloads import media as media
from test_downloads import run_direct, transfer_state
from test_downloads import server as server
from test_jobs import due
from test_planning import setup as setup
from test_torrents import run_direct as run_torrent
from test_torrents import seed as seed
from test_torrents import torrent as torrent

from media_platform.jobs import Queue
from media_platform.models import Job, JobAttempt, LibraryAsset, LibraryScan
from media_platform.operations import Operations
from media_platform.schedule import (
    BandwidthWindow,
    DownloadOperations,
    Window,
    allowed,
    limits,
    status,
)
from media_platform.storage import DownloadError


def instant(value):
    return datetime.fromisoformat(value).replace(tzinfo=UTC)


def test_overnight_weekday_and_dst_windows():
    policy = DownloadOperations(
        timezone="Europe/London", windows=[Window(weekdays=[4], start="23:00", end="06:00")]
    )
    assert allowed(policy, instant("2026-11-20T23:30:00"))
    assert allowed(policy, instant("2026-11-21T05:59:59"))
    assert not allowed(policy, instant("2026-11-21T06:00:00"))
    assert not allowed(policy, instant("2026-11-21T23:30:00"))
    policy.windows = [Window(weekdays=[6], start="01:15", end="01:45")]
    # Both real occurrences of 01:30 in the autumn fold are in the window.
    assert allowed(policy, instant("2026-10-25T00:30:00"))
    assert allowed(policy, instant("2026-10-25T01:30:00"))
    assert not allowed(policy, instant("2026-10-25T01:50:00"))
    # The nonexistent spring hour cannot invent a start; next matching Sunday wins.
    next_open = status(policy, instant("2026-03-29T00:59:00"))["next_open_at"]
    assert next_open == instant("2026-04-05T00:15:00")


@pytest.mark.parametrize(
    "kwargs",
    [
        {"timezone": "No/Such_Zone"},
        {"windows": [{"start": "24:00"}]},
        {"windows": [{"start": "09:00", "end": "09:00"}]},
        {"windows": [{"weekdays": [7]}]},
        {"max_concurrent": 0},
        {"download_bytes_per_second": 512},
    ],
)
def test_invalid_operational_settings_fail_closed(kwargs):
    with pytest.raises(ValidationError):
        DownloadOperations(**kwargs)


def test_overlapping_bandwidth_windows_choose_strictest_share():
    policy = DownloadOperations(
        max_concurrent=2,
        download_bytes_per_second=2000000,
        bandwidth_windows=[
            BandwidthWindow(start="08:00", end="20:00", download_bytes_per_second=800000),
            BandwidthWindow(
                start="12:00",
                end="14:00",
                download_bytes_per_second=400000,
                upload_bytes_per_second=200000,
            ),
        ],
    )
    assert limits(policy, instant("2026-11-24T13:00:00")) == (200000, 100000)
    assert limits(policy, instant("2026-11-24T21:00:00")) == (1000000, 0)


async def test_closed_window_blocks_new_download_but_allows_scan(download, db):
    d = download
    d.settings.download_operations.paused = True
    queue = Queue(db, d.settings)
    assert await queue.claim(uuid.uuid4()) is None
    ops = Operations(db, d.settings)
    scan = await ops.request_scan()
    assert (await ops.request_scan()).id == scan.id
    claim = await queue.claim(uuid.uuid4())
    assert claim.kind == "library.scan"
    result = await ops.scan(scan.id, claim)
    assert await queue.finish(claim, result=result)
    assert not d.server.requests


async def test_window_close_checkpoints_and_does_not_consume_retry(download, db):
    d = download

    async def close_window(event):
        if event == "checkpoint":
            d.settings.download_operations.paused = True

    claim = await run_direct(d, db, close_window)
    row = await transfer_state(db, d.transfer.id)
    assert row.state == "queued" and 0 < row.bytes_downloaded < row.size_bytes
    async with db.sessions() as session:
        job = await session.get(Job, claim.id)
        attempt = await session.scalar(select(JobAttempt).where(JobAttempt.job_id == claim.id))
        assert job.attempts == 0 and job.state == "queued"
        assert attempt.outcome == "deferred"
    offset = row.bytes_downloaded
    d.settings.download_operations.paused = False
    await due(db, claim.id)
    await run_direct(d, db)
    assert (await transfer_state(db, row.id)).state == "completed"
    assert d.server.requests[-1]["range"] == f"bytes={offset}-"
    async with db.sessions() as session:
        attempts = (
            await session.scalars(
                select(JobAttempt).where(JobAttempt.job_id == claim.id).order_by(JobAttempt.number)
            )
        ).all()
        assert [a.number for a in attempts] == [1, 2]


async def test_http_bandwidth_is_enforced_on_real_payload(download, db):
    d = download
    rate = 2 * 1024 * 1024
    d.settings.download_operations = DownloadOperations(
        max_concurrent=1, download_bytes_per_second=rate
    )
    began = time.monotonic()
    await run_direct(d, db)
    assert time.monotonic() - began >= len(d.media) / rate * 0.95
    assert (await transfer_state(db, d.transfer.id)).state == "completed"


async def test_concurrent_queue_admission_is_global(download, db):
    d = download
    d.settings.download_operations.max_concurrent = 1
    async with db.sessions.begin() as session:
        session.add(
            Job(
                kind="http.download",
                payload={"transfer_id": str(uuid.uuid4())},
                fingerprint="a" * 64,
                scope="test-cap",
                idempotency_key="second",
                max_attempts=3,
            )
        )
    claims = await asyncio.gather(*(Queue(db, d.settings).claim(uuid.uuid4()) for _ in range(4)))
    assert sum(c is not None for c in claims) == 1


async def completed_scan(d, db):
    ops = Operations(db, d.settings)
    scan = await ops.request_scan()
    claim = await Queue(db, d.settings).claim(uuid.uuid4())
    assert claim and claim.kind == "library.scan"
    result = await ops.scan(scan.id, claim)
    await Queue(db, d.settings).finish(claim, result=result)
    async with db.sessions() as session:
        return await session.get(LibraryScan, scan.id)


async def test_scan_reports_corruption_missing_manual_files_and_preserves_all_bytes(
    download, db, client
):
    d = download
    await run_direct(d, db)
    row = await transfer_state(db, d.transfer.id)
    root = d.settings.download_library_dir
    path = root / f"{row.sha256}.mkv"
    manual = root / "Manual"
    manual.mkdir(mode=0o700)
    extra = manual / "episode.mkv"
    extra.write_bytes(d.media)
    extra.chmod(0o600)
    (root / "unsafe-link").symlink_to(extra)
    path.write_bytes(b"X" + d.media[1:])
    scan = await completed_scan(d, db)
    assert scan.summary["counts"] == {"corrupt": 1, "unmanaged": 1, "unsafe_unmanaged": 1}
    assert scan.summary["files_deleted"] == 0
    response = await client.get(f"/api/v1/downloads/{row.id}/asset", headers=d.s.headers)
    assert response.status_code == 409 and "library_asset_corrupt" in response.text
    assert extra.read_bytes() == d.media and path.read_bytes()[0:1] == b"X"
    # A missing managed file is recorded; the manual copy is not silently adopted or deleted.
    path.unlink()
    scan = await completed_scan(d, db)
    assert scan.summary["counts"]["missing"] == 1
    entry = next(f for f in scan.summary["findings"] if f["state"] == "unmanaged")
    assert entry["matching_asset_id"] == str(row.asset_id)
    path.write_bytes(d.media)
    path.chmod(0o600)
    scan = await completed_scan(d, db)
    assert scan.summary["counts"]["healthy"] == 1
    assert hashlib.sha256(path.read_bytes()).hexdigest() == row.sha256


async def test_unmounted_root_does_not_mark_every_asset_missing(download, db):
    d = download
    await run_direct(d, db)
    row = await transfer_state(db, d.transfer.id)
    root = d.settings.download_library_dir
    root.rename(root.with_name("retained-library"))
    root.mkdir(mode=0o700)
    scan = await Operations(db, d.settings).request_scan()
    claim = await Queue(db, d.settings).claim(uuid.uuid4())
    with pytest.raises(DownloadError, match="storage_identity_changed"):
        await Operations(db, d.settings).scan(scan.id, claim)
    async with db.sessions() as session:
        asset = await session.get(LibraryAsset, row.asset_id)
        assert asset.integrity_state == "healthy"


async def test_operations_are_admin_only(app, client):
    _, headers = await account(app, client, role="member")
    for path in ["/downloads", "/storage", "/scans"]:
        assert (await client.get("/api/v1/operations" + path, headers=headers)).status_code == 403
    assert (await client.post("/api/v1/operations/scans", headers=headers)).status_code == 403
    assert (await client.get("/api/v1/operations/downloads")).status_code == 401


async def test_native_torrent_schedule_pause_and_bandwidth(torrent, db):
    t = torrent
    rate = 1024 * 1024
    t.settings.download_operations = DownloadOperations(
        max_concurrent=1, download_bytes_per_second=rate
    )

    async def pause_after_data(event):
        if event == "torrent_checkpoint":
            row = await transfer_state(db, t.transfer.id)
            if row.bytes_downloaded > 131072:
                t.settings.download_operations.paused = True

    began = time.monotonic()
    claim = await run_torrent(t, db, pause_after_data)
    row = await transfer_state(db, t.transfer.id)
    assert row.state == "queued" and row.error_code == "schedule_wait"
    assert t.workspace.exists() and (t.workspace / "resume").exists()
    t.settings.download_operations.paused = False
    await due(db, claim.id)
    await run_torrent(t, db)
    assert (await transfer_state(db, t.transfer.id)).state == "completed"
    assert time.monotonic() - began >= len(t.media) / rate * 0.8
    assert not t.workspace.exists()


async def test_explicit_restore_storage_reattachment_requires_matching_media(download, db):
    d = download
    await run_direct(d, db)
    row = await transfer_state(db, d.transfer.id)
    before = d.settings.download_library_dir
    restored = before.with_name("restored-library")
    before.rename(restored)
    (restored / ".media-platform-root").unlink()
    d.settings.download_library_dir = restored
    path = restored / f"{row.sha256}.mkv"
    path.write_bytes(b"X" + d.media[1:])
    with pytest.raises(DownloadError, match="restore_media_corrupt"):
        await Operations(db, d.settings).reattach_storage("library")
    assert not (restored / ".media-platform-root").exists()
    path.write_bytes(d.media)
    result = await Operations(db, d.settings).reattach_storage("library")
    assert result["assets_checked"] == 1 and result["missing"] == 0
    assert (await Operations(db, d.settings).storage_status())[1].get("error_code") is None


async def test_interrupted_scan_receipt_reflects_terminal_job(app, client, db, settings):
    _, headers = await account(app, client, name="scan-admin")
    scan = await Operations(db, settings).request_scan()
    claim = await Queue(db, settings).claim(uuid.uuid4())
    async with db.sessions.begin() as session:
        row = await session.get(LibraryScan, scan.id)
        row.state = "running"
    await Queue(db, settings).finish(claim, error="worker_process_lost", retryable=False)
    detail = await client.get(f"/api/v1/operations/scans/{scan.id}", headers=headers)
    listing = await client.get("/api/v1/operations/scans", headers=headers)
    assert detail.json()["state"] == listing.json()[0]["state"] == "failed"
    assert detail.json()["error_code"] == "worker_process_lost"
