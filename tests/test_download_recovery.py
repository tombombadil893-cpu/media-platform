import asyncio
import contextlib
import hashlib
import json
import os
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from pydantic import SecretStr
from sqlalchemy import update
from test_downloads import SimulatedCrash, run_direct, transfer_state
from test_downloads import download as download
from test_downloads import media as media
from test_downloads import server as server
from test_downloads import setup as setup
from test_jobs import wait_state
from test_planning import challenged

from media_platform.download_schemas import ExecutePlan, TransferAction
from media_platform.http_transfer import connect
from media_platform.jobs import Queue
from media_platform.media_verify import verify
from media_platform.models import DownloadPlan, Job, StorageRoot
from media_platform.planning_schemas import ConfirmPlan
from media_platform.storage import DownloadError
from media_platform.transfer_runner import Runner
from media_platform.worker import Worker


async def wait_progress(db, transfer_id, timeout=20):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        row = await transfer_state(db, transfer_id)
        if row.bytes_downloaded > 0:
            return row
        await asyncio.sleep(0.05)
    pytest.fail("Download did not checkpoint progress")


async def stop_process(process):
    if process.returncode is None:
        process.terminate()
        try:
            await asyncio.wait_for(process.wait(), 5)
        except TimeoutError:
            process.kill()
            await process.wait()


async def test_real_worker_sigkill_recovery_stops_child_and_resumes(download, db):
    d = download
    d.settings.worker_lease_seconds = 3
    d.settings.worker_concurrency = 1
    d.server.delay = 0.02
    env = dict(os.environ)
    env.pop("MEDIA_CONFIG", None)
    for key, value in d.settings.model_dump(mode="json").items():
        if key == "database_url":
            value = d.settings.database_url.get_secret_value()
        env["MEDIA_" + key.upper()] = value if isinstance(value, str) else json.dumps(value)
    processes = []

    async def launch():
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
        before = await wait_progress(db, d.transfer.id)
        children = Path(f"/proc/{first.pid}/task/{first.pid}/children").read_text().split()
        assert children
        first.kill()
        await first.wait()
        for _ in range(40):
            active = [
                pid
                for pid in children
                if Path(f"/proc/{pid}/stat").exists()
                and Path(f"/proc/{pid}/stat").read_text().split()[2] != "Z"
            ]
            if not active:
                break
            await asyncio.sleep(0.05)
        assert not active, "Transfer child survived worker death"
        d.server.delay = 0
        await launch()
        job = await wait_state(db, before.job_id, "succeeded", timeout=35)
        assert job.attempts == 2
        row = await transfer_state(db, d.transfer.id)
        assert row.state == "completed"
        assert any(request["range"] for request in d.server.requests[1:])
        assert (d.settings.download_library_dir / f"{row.sha256}.mkv").read_bytes() == d.media
    finally:
        for process in processes:
            await stop_process(process)


async def test_running_pause_resume_retains_checkpoint(download, db):
    d = download
    d.settings.worker_lease_seconds = 3
    d.server.delay = 0.02
    claim = await Queue(db, d.settings).claim(uuid.uuid4())
    worker = asyncio.create_task(Worker(db, d.settings).execute(claim))
    try:
        before = await wait_progress(db, d.transfer.id)
        paused = await d.d.action(
            d.transfer.id, TransferAction(version=before.version, action="pause"), d.s.current
        )
        await asyncio.wait_for(worker, 6)
        assert paused.state == "paused" and paused.bytes_downloaded > 0
        assert (d.settings.download_staging_dir / f"{paused.id}.part").exists()
        resumed = await d.d.action(
            paused.id, TransferAction(version=paused.version, action="resume"), d.s.current
        )
        d.server.delay = 0
        await Worker(db, d.settings).run(once=True)
        assert (await transfer_state(db, resumed.id)).state == "completed"
        assert d.server.requests[-1]["range"]
    finally:
        if not worker.done():
            worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)


async def test_cross_filesystem_import_copies_and_fsyncs(download, db):
    d = download
    parent = Path(tempfile.mkdtemp(prefix="media-platform-cross-device-", dir="/dev/shm"))
    try:
        # Fixture-only enrollment of the empty alternate volume, before the queued job runs.
        d.settings.download_library_dir = parent / "library"
        marker = str(uuid.uuid4())
        filesystem_id, inode = d.d.storage.enrol("library", marker)
        async with db.sessions.begin() as session:
            library = await session.get(StorageRoot, d.transfer.library_root_id)
            stage = await session.get(StorageRoot, d.transfer.staging_root_id)
            assert filesystem_id != stage.filesystem_id
            library.path, library.filesystem_id, library.inode, library.marker = (
                str(d.settings.download_library_dir),
                filesystem_id,
                inode,
                marker,
            )
        await run_direct(d, db)
        row = await transfer_state(db, d.transfer.id)
        assert row.state == "completed"
        assert (d.settings.download_library_dir / f"{row.sha256}.mkv").read_bytes() == d.media
    finally:
        assert parent.parent == Path("/dev/shm") and parent.name.startswith(
            "media-platform-cross-device-"
        )
        shutil.rmtree(parent)


async def test_expired_lease_cannot_publish(download, db):
    d = download
    claim = await Queue(db, d.settings).claim(uuid.uuid4())

    async def expire(name):
        if name == "copy_synced":
            from sqlalchemy import func

            async with db.sessions.begin() as session:
                await session.execute(
                    update(Job)
                    .where(Job.id == claim.id)
                    .values(lease_until=func.clock_timestamp() - timedelta(seconds=1))
                )

    with pytest.raises(DownloadError) as error:
        await Runner(db, d.settings, expire).run(d.transfer.id, claim)
    assert error.value.code == "lease_lost"
    assert not list(d.settings.download_library_dir.glob("*.mkv"))


async def test_partial_hardlink_cannot_truncate_unrelated_file(download, db, tmp_path):
    d = download
    original = tmp_path / "unrelated"
    original.write_bytes(b"preserve this file")
    original.chmod(0o600)
    os.link(original, d.settings.download_staging_dir / f"{d.transfer.id}.part")
    with pytest.raises(DownloadError) as error:
        await run_direct(d, db)
    assert error.value.code == "unsafe_partial_hardlink"
    assert original.read_bytes() == b"preserve this file" and not d.server.requests


async def test_recovery_never_truncates_a_published_hardlink(download, db):
    d = download
    claim = await Queue(db, d.settings).claim(uuid.uuid4())

    async def crash(name):
        if name == "published":
            raise SimulatedCrash

    with pytest.raises(SimulatedCrash):
        await Runner(db, d.settings, crash).run(d.transfer.id, claim)
    final = d.settings.download_library_dir / f"{d.transfer.sha256}.mkv"
    final.write_bytes(b"externally changed published object")
    with pytest.raises(DownloadError) as error:
        await Runner(db, d.settings).run(d.transfer.id, claim)
    assert error.value.code == "unsafe_import_hardlink"
    assert final.read_bytes() == b"externally changed published object"


async def test_committed_import_survives_death_on_final_queue_attempt(download, db):
    from sqlalchemy import func

    d = download
    async with db.sessions.begin() as session:
        await session.execute(update(Job).where(Job.id == d.transfer.job_id).values(max_attempts=1))
    queue = Queue(db, d.settings)
    claim = await queue.claim(uuid.uuid4())

    async def crash(name):
        if name == "committed":
            raise SimulatedCrash

    with pytest.raises(SimulatedCrash):
        await Runner(db, d.settings, crash).run(d.transfer.id, claim)
    async with db.sessions.begin() as session:
        await session.execute(
            update(Job)
            .where(Job.id == claim.id)
            .values(lease_until=func.clock_timestamp() - timedelta(seconds=1))
        )
    assert await queue.claim(uuid.uuid4()) is None
    async with db.sessions() as session:
        job = await session.get(Job, claim.id)
        assert job.state == "succeeded" and job.result["transfer_id"] == str(d.transfer.id)
    assert (await transfer_state(db, d.transfer.id)).state == "completed"


async def test_content_hash_alone_cannot_authorize_non_media(download, db):
    d = download
    await d.d.action(d.transfer.id, TransferAction(version=1, action="cancel"), d.s.current)
    payload = b"original synthetic non-media fixture" * 1000
    d.server.data = payload
    data = d.s.data.model_copy(
        update={
            "version": d.s.candidate.version,
            "observed_at": d.s.data.observed_at + timedelta(seconds=1),
            "content_sha256": hashlib.sha256(payload).hexdigest(),
            "size_bytes": len(payload),
        }
    )
    candidate = await d.s.p.ingest_release(data, None)
    resource = await d.d.add_resource(
        d.resource_input.model_copy(update={"candidate_version": candidate.version}), None
    )
    plan, challenge = await challenged(d.s, "invalid-media")
    plan = await d.s.p.confirm(
        plan.id, ConfirmPlan(version=challenge.version, token=challenge.token), d.s.current
    )
    d.transfer = await d.d.execute(
        ExecutePlan(plan_id=plan.id, version=plan.version, resource_id=resource.id), d.s.current
    )
    with pytest.raises(DownloadError) as error:
        await run_direct(d, db)
    assert error.value.code == "media_decode_failed"
    assert (await transfer_state(db, d.transfer.id)).asset_id is None


@pytest.mark.parametrize(
    "change,code",
    [
        ("audio", "audio_properties_mismatch"),
        ("hdr", "video_properties_mismatch"),
        ("container", "container_mismatch"),
    ],
)
async def test_actual_streams_must_match_approved_metadata(download, db, tmp_path, change, code):
    d = download
    path = tmp_path / "verification-fixture.mkv"
    path.write_bytes(d.media)
    release = d.s.data.model_copy(deep=True)
    if change == "audio":
        release.audio[0].stream_index = 0
    elif change == "hdr":
        release.hdr = "hdr"
    else:
        release.container = "mp4"
    async with db.sessions() as session:
        plan = await session.get(DownloadPlan, d.transfer.plan_id)
    with path.open("rb") as file:
        with pytest.raises(DownloadError) as error:
            await verify(
                file.fileno(),
                release,
                plan.snapshot["selected"],
                plan.snapshot["policy"],
                d.settings,
            )
    assert error.value.code == code


async def test_https_certificate_verification_and_pinned_connection(
    download, db, tmp_path, monkeypatch
):
    d = download
    key, cert = tmp_path / "key.pem", tmp_path / "cert.pem"
    subprocess.run(
        [
            "/usr/bin/openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-keyout",
            str(key),
            "-out",
            str(cert),
            "-days",
            "1",
            "-subj",
            "/CN=127.0.0.1",
            "-addext",
            "subjectAltName=IP:127.0.0.1",
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", str(len(d.media)))
            self.send_header("ETag", '"tls-fixture"')
            self.end_headers()
            with contextlib.suppress(BrokenPipeError, ConnectionResetError):
                self.wfile.write(d.media)

    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    http.daemon_threads = True
    server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_context.load_cert_chain(cert, key)
    http.socket = server_context.wrap_socket(http.socket, server_side=True)
    thread = threading.Thread(target=http.serve_forever, daemon=True)
    thread.start()
    origin = f"https://127.0.0.1:{http.server_port}"
    d.settings.download_origins.append(origin)
    try:
        with pytest.raises(DownloadError) as error:
            connect(origin + "/fixture", d.settings, {})
        assert error.value.code == "tls_failed"
        trusted_context = ssl.create_default_context(cafile=str(cert))
        monkeypatch.setattr(ssl, "create_default_context", lambda: trusted_context)
        resource = await d.d.add_resource(
            d.resource_input.model_copy(update={"url": SecretStr(origin + "/fixture")}), None
        )
        paused = await d.d.action(
            d.transfer.id, TransferAction(version=1, action="pause"), d.s.current
        )
        d.transfer = await d.d.action(
            paused.id,
            TransferAction(version=paused.version, action="resume", resource_id=resource.id),
            d.s.current,
        )
        await run_direct(d, db)
        assert (await transfer_state(db, d.transfer.id)).state == "completed"
    finally:
        http.shutdown()
        http.server_close()
        thread.join(timeout=3)
