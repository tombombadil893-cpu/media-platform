import asyncio
import base64
import json
import os
import struct
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from pydantic import SecretStr
from test_download_recovery import stop_process, wait_progress
from test_downloads import transfer_state
from test_jobs import wait_state
from test_torrents import media as media
from test_torrents import run_direct
from test_torrents import seed as seed
from test_torrents import setup as setup
from test_torrents import torrent as torrent

from media_platform.download_schemas import TransferAction
from media_platform.models import TorrentTask
from media_platform.storage import DownloadError
from media_platform.torrent_engine import native
from media_platform.torrent_meta import decode, encode
from media_platform.torrent_tracker import announce
from media_platform.worker import Worker


@pytest.fixture
def announce_server(seed):
    state = SimpleNamespace(status=200, requests=[], mode="normal")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            state.requests.append(parse_qs(urlsplit(self.path).query))
            self.send_response(state.status)
            body = encode(
                {
                    b"interval": 600,
                    b"min interval": 700,
                    b"peers": b"\x7f\x00\x00\x01"
                    + struct.pack("!H", seed.port)
                    + b"\xc0\xa8\x01\x01"
                    + struct.pack("!H", 6881),
                }
            )
            if state.mode == "invalid":
                body = b"not-bencode"
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Retry-After", "900")
            if state.status == 302:
                self.send_header("Location", "http://169.254.169.254/secret")
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    state.origin = f"http://127.0.0.1:{server.server_port}"
    yield state
    server.shutdown()
    server.server_close()
    thread.join(timeout=3)


async def test_permitted_tracker_discovers_seed_and_stops_partial_torrent(
    torrent, announce_server, db
):
    t, tracker = torrent, announce_server
    t.settings.torrent_tracker_origins = [tracker.origin]
    root = decode(base64.b64decode(t.seed.raw))
    root[b"announce"] = (tracker.origin + "/announce?passkey=owned-fixture").encode()
    resource = await t.service.add_resource(
        t.request.model_copy(
            update={
                "metainfo_base64": SecretStr(base64.b64encode(encode(root)).decode()),
                "peers": [],
                "use_trackers": True,
            }
        ),
        None,
    )
    row = await t.d.action(t.transfer.id, TransferAction(version=1, action="pause"), t.s.current)
    t.transfer = await t.d.action(
        row.id,
        TransferAction(version=row.version, action="resume", resource_id=resource.id),
        t.s.current,
    )
    await Worker(db, t.settings).run(once=True)
    row = await transfer_state(db, row.id)
    assert row.state == "completed", row.error_code
    assert [r["event"][0] for r in tracker.requests] == ["started", "stopped"]
    assert all(
        int(r["left"][0]) > 0 for r in tracker.requests
    )  # Unselected files remain incomplete.


@pytest.mark.parametrize("status", [200, 429, 503, 302])
def test_tracker_bounds_backoff_and_private_peer_filter(torrent, announce_server, status):
    t, tracker = torrent, announce_server
    t.settings.torrent_tracker_origins = [tracker.origin]
    tracker.status = status
    arguments = (
        tracker.origin + "/announce",
        t.seed.meta.info_hash,
        b"-MP0600-000000000000",
        12345,
        0,
        0,
        len(t.media),
        t.settings,
    )
    if status == 302:
        with pytest.raises(DownloadError, match="torrent_tracker_rejected"):
            announce(*arguments)
    else:
        peers, interval = announce(*arguments)
        assert peers == ([("127.0.0.1", t.seed.port)] if status == 200 else [])
        assert interval == (700 if status == 200 else 900)


async def test_native_pause_receipt_precedes_verification_and_stays_paused(torrent, db):
    t = torrent
    inspected = False

    async def inspect_pause(name):
        nonlocal inspected
        if name == "torrent_stopped":
            lt = native()
            params = lt.read_resume_data((t.workspace / "resume").read_bytes())
            assert params.flags & lt.torrent_flags.paused
            assert not params.flags & lt.torrent_flags.auto_managed
            async with db.sessions() as session:
                task = await session.get(TorrentTask, t.transfer.id)
                assert task.network_complete and task.stopped_at and task.cleaned_at is None
            await asyncio.sleep(0.5)
            assert (
                lt.read_resume_data((t.workspace / "resume").read_bytes()).flags
                & lt.torrent_flags.paused
            )
            inspected = True

    await run_direct(t, db, inspect_pause)
    assert inspected


async def test_real_sigkill_stops_torrent_child_and_recovers_verified_pieces(torrent, db):
    t = torrent
    t.settings.worker_lease_seconds = 3
    t.settings.worker_concurrency = 1
    t.settings.torrent_download_limit = 1024 * 1024
    processes = []

    async def launch():
        env = dict(os.environ)
        env.pop("MEDIA_CONFIG", None)
        for key, value in t.settings.model_dump(mode="json").items():
            if key == "database_url":
                value = t.settings.database_url.get_secret_value()
            env["MEDIA_" + key.upper()] = value if isinstance(value, str) else json.dumps(value)
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-c",
            "from media_platform.cli import app; app()",
            "worker",
            env=env,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        processes.append(process)
        return process

    try:
        first = await launch()
        before = await wait_progress(db, t.transfer.id)
        children = Path(f"/proc/{first.pid}/task/{first.pid}/children").read_text().split()
        assert children
        first.kill()
        await first.wait()
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            active = [
                pid
                for pid in children
                if Path(f"/proc/{pid}/stat").exists()
                and Path(f"/proc/{pid}/stat").read_text().split()[2] != "Z"
            ]
            if not active:
                break
            await asyncio.sleep(0.05)
        assert not active, "Torrent subprocess survived worker death"
        t.settings.torrent_download_limit = 0
        await launch()
        job = await wait_state(db, before.job_id, "succeeded", timeout=40)
        assert job.attempts == 2
        row = await transfer_state(db, t.transfer.id)
        assert row.state == "completed" and not t.workspace.exists()
        assert (t.settings.download_library_dir / f"{row.sha256}.mkv").read_bytes() == t.media
        async with db.sessions() as session:
            assert (await session.get(TorrentTask, row.id)).resumed_bytes > 0
    finally:
        for process in processes:
            await stop_process(process)
