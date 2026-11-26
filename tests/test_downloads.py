import asyncio
import errno
import hashlib
import json
import socket
import subprocess
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest
from pydantic import SecretStr
from sqlalchemy import func, select
from test_api import account
from test_jobs import due
from test_planning import REASON, challenged
from test_planning import setup as setup

from media_platform.config import Settings
from media_platform.download_schemas import ExecutePlan, ResourceCreate, TransferAction
from media_platform.http_transfer import connect, parse_url
from media_platform.jobs import Queue
from media_platform.models import (
    AuditEvent,
    ImportJournal,
    Job,
    LibraryAsset,
    ProfileMembership,
    Transfer,
)
from media_platform.planning_schemas import (
    ConfirmPlan,
    PolicyRules,
    PolicySet,
    SourcePermissionSet,
)
from media_platform.storage import DownloadError, Storage, file_lock
from media_platform.transfer_runner import Runner
from media_platform.worker import Worker


@pytest.fixture(scope="session")
def media(tmp_path_factory):
    path = tmp_path_factory.mktemp("original-media") / "fixture.mkv"
    subprocess.run(
        [
            "/usr/bin/ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=1920x1080:rate=24",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000",
            "-t",
            "4",
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-crf",
            "18",
            "-threads",
            "2",
            "-color_trc",
            "bt709",
            "-colorspace",
            "bt709",
            "-color_primaries",
            "bt709",
            "-x264-params",
            "colorprim=bt709:transfer=bt709:colormatrix=bt709",
            "-c:a",
            "aac",
            "-metadata:s:a:0",
            "language=rus",
            str(path),
        ],
        check=True,
        timeout=45,
    )
    data = path.read_bytes()
    assert len(data) > 5 * 1024 * 1024, len(data)
    return data


@pytest.fixture
def server(media):
    state = SimpleNamespace(
        data=media, mode="normal", requests=[], drop=False, delay=0, etag='"original"'
    )

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def do_GET(self):
            state.requests.append(
                {"range": self.headers.get("Range"), "if_range": self.headers.get("If-Range")}
            )
            if state.mode == "trickle_headers":
                try:
                    self.connection.sendall(b"HTTP/1.1 200 OK\r\nX-Slow: ")
                    for _ in range(30):
                        self.connection.sendall(b"x")
                        time.sleep(0.1)
                except BrokenPipeError, ConnectionResetError:
                    pass
                self.close_connection = True
                return
            if state.mode == "redirect":
                self.send_response(302)
                self.send_header("Location", "http://169.254.169.254/private")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            start = 0
            requested = self.headers.get("Range")
            if requested and state.mode != "ignore_range":
                start = int(requested[6:-1])
            status = 206 if start else 200
            payload = state.data[start:]
            self.send_response(status)
            self.send_header("ETag", state.etag)
            self.send_header(
                "Content-Length", str(len(payload) + (1 if state.mode == "wrong_size" else 0))
            )
            if state.mode == "encoded":
                self.send_header("Content-Encoding", "gzip")
            if status == 206:
                begin = start + (1 if state.mode == "wrong_range" else 0)
                self.send_header(
                    "Content-Range", f"bytes {begin}-{len(state.data) - 1}/{len(state.data)}"
                )
            self.end_headers()
            cutoff = 5 * 1024 * 1024 if state.drop else len(payload)
            should_drop, state.drop = state.drop, False
            try:
                for offset in range(0, min(len(payload), cutoff), 65536):
                    self.wfile.write(payload[offset : min(offset + 65536, cutoff)])
                    self.wfile.flush()
                    if state.delay:
                        time.sleep(state.delay)
            except BrokenPipeError, ConnectionResetError:
                pass
            if should_drop:
                self.close_connection = True
                self.connection.shutdown(socket.SHUT_RDWR)

    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    http.daemon_threads = True
    thread = threading.Thread(target=http.serve_forever, daemon=True)
    thread.start()
    state.origin = f"http://127.0.0.1:{http.server_port}"
    yield state
    http.shutdown()
    http.server_close()
    thread.join(timeout=3)


@pytest.fixture
async def download(setup, app, db, settings, tmp_path, server, media):
    s = setup
    settings.download_staging_dir = tmp_path / "staging"
    settings.download_library_dir = tmp_path / "library"
    settings.download_origins = [server.origin]
    settings.download_allow_loopback_http = True
    settings.download_free_margin_bytes = 0
    settings.worker_lease_seconds = 60
    settings.download_verify_timeout = 30
    d = app.state.downloads
    await d.init_storage()
    s.data = s.data.model_copy(
        update={
            "version": 1,
            "observed_at": s.data.observed_at + timedelta(seconds=1),
            "content_sha256": hashlib.sha256(media).hexdigest(),
            "container": "mkv",
            "size_bytes": len(media),
            "audio": [s.data.audio[0].model_copy(update={"stream_index": 1})],
        }
    )
    s.candidate = await s.p.ingest_release(s.data, None)
    resource_input = ResourceCreate(
        candidate_id=s.candidate.id,
        candidate_version=s.candidate.version,
        url=SecretStr(server.origin + "/fixture?signature=synthetic-secret"),
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    resource = await d.add_resource(resource_input, None)
    plan, challenge = await challenged(s)
    plan = await s.p.confirm(
        plan.id, ConfirmPlan(version=challenge.version, token=challenge.token), s.current
    )
    request = ExecutePlan(plan_id=plan.id, version=plan.version, resource_id=resource.id)
    transfer = await d.execute(request, s.current)
    return SimpleNamespace(
        s=s,
        d=d,
        transfer=transfer,
        request=request,
        resource=resource,
        resource_input=resource_input,
        server=server,
        media=media,
        settings=settings,
    )


async def transfer_state(db, transfer_id):
    async with db.sessions() as session:
        return await session.get(Transfer, transfer_id)


async def run_direct(d, db, hook=None):
    claim = await Queue(db, d.settings).claim(uuid.uuid4())
    assert claim and claim.id == d.transfer.job_id
    try:
        result = await Runner(db, d.settings, hook).run(d.transfer.id, claim)
    except DownloadError as error:
        await d.d.failed(d.transfer.id, claim, error)
        await Queue(db, d.settings).finish(claim, error=error.code, retryable=error.retryable)
        raise
    else:
        await Queue(db, d.settings).finish(claim, result=result)
    return claim


async def test_real_download_verifies_and_imports_without_secret_leaks(download, db, client):
    d = download
    assert (await d.d.execute(d.request, d.s.current)).id == d.transfer.id
    await Worker(db, d.settings).run(once=True)
    row = await transfer_state(db, d.transfer.id)
    assert row.state == "completed", (row.state, row.error_code)
    assert row.bytes_downloaded == len(d.media) and row.reservation_bytes == 0
    final = d.settings.download_library_dir / f"{row.sha256}.mkv"
    assert final.read_bytes() == d.media
    assert not (d.settings.download_staging_dir / f"{row.id}.part").exists()
    async with db.sessions() as session:
        assert (await session.get(ImportJournal, row.id)).phase == "committed"
        job = await session.get(Job, row.job_id)
        assert job.state == "succeeded" and "synthetic-secret" not in json.dumps(job.payload)
        events = (await session.scalars(select(AuditEvent))).all()
        assert "synthetic-secret" not in json.dumps([e.details for e in events])
    response = await client.get(f"/api/v1/downloads/{row.id}/asset", headers=d.s.headers)
    assert response.status_code == 200 and response.json()["media_report"]["decode_checked"]
    assert "synthetic-secret" not in response.text


@pytest.mark.parametrize("mode", ["normal", "ignore_range"])
async def test_disconnect_resume_or_safe_restart(download, db, mode):
    d = download
    d.server.drop = True
    with pytest.raises(DownloadError) as error:
        await run_direct(d, db)
    assert error.value.code == "download_interrupted"
    partial = await transfer_state(db, d.transfer.id)
    assert partial.bytes_downloaded >= 4194304 and partial.state == "queued"
    await due(db, partial.job_id)
    d.server.mode = mode
    await run_direct(d, db)
    row = await transfer_state(db, d.transfer.id)
    assert row.state == "completed"
    assert d.server.requests[-1] == {
        "range": f"bytes={partial.bytes_downloaded}-",
        "if_range": '"original"',
    }
    assert (d.settings.download_library_dir / f"{row.sha256}.mkv").read_bytes() == d.media


@pytest.mark.parametrize(
    "mode,code", [("wrong_range", "invalid_content_range"), ("changed", "remote_object_changed")]
)
async def test_resume_rejects_changed_objects_and_false_ranges(download, db, mode, code):
    d = download
    d.server.drop = True
    with pytest.raises(DownloadError):
        await run_direct(d, db)
    partial = await transfer_state(db, d.transfer.id)
    await due(db, partial.job_id)
    if mode == "changed":
        d.server.etag = '"replacement"'
    else:
        d.server.mode = mode
    with pytest.raises(DownloadError) as error:
        await run_direct(d, db)
    assert error.value.code == code
    row = await transfer_state(db, d.transfer.id)
    assert row.state == "failed" and row.asset_id is None
    assert (d.settings.download_staging_dir / f"{row.id}.part").read_bytes() == d.media[
        : partial.bytes_downloaded
    ]


@pytest.mark.parametrize(
    "mode,code",
    [
        ("redirect", "redirect_not_allowed"),
        ("encoded", "unsupported_http_encoding"),
        ("wrong_size", "remote_size_changed"),
        ("corrupt", "checksum_mismatch"),
    ],
)
async def test_unsafe_or_corrupt_response_is_not_imported(download, db, mode, code):
    d = download
    if mode == "corrupt":
        d.server.data = b"X" + d.media[1:]
    else:
        d.server.mode = mode
    with pytest.raises(DownloadError) as error:
        await run_direct(d, db)
    assert error.value.code == code
    row = await transfer_state(db, d.transfer.id)
    assert row.state == "failed" and row.asset_id is None
    assert not list(d.settings.download_library_dir.glob("*.mkv"))


class SimulatedCrash(BaseException):
    pass


@pytest.mark.parametrize("phase", ["journal_prepared", "copy_synced", "published", "committed"])
async def test_import_journal_recovers_every_publication_boundary(download, db, phase):
    d = download
    claim = await Queue(db, d.settings).claim(uuid.uuid4())

    async def crash(name):
        if name == phase:
            raise SimulatedCrash

    with pytest.raises(SimulatedCrash):
        await Runner(db, d.settings, crash).run(d.transfer.id, claim)
    await Runner(db, d.settings).run(d.transfer.id, claim)
    assert (await transfer_state(db, d.transfer.id)).state == "completed"
    async with db.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(LibraryAsset)) == 1
        assert (await session.get(ImportJournal, d.transfer.id)).phase == "committed"
    assert len(list(d.settings.download_library_dir.glob("*.mkv"))) == 1
    assert len(d.server.requests) == 1


async def test_library_collision_never_overwrites_existing_file(download, db):
    d = download
    path = d.settings.download_library_dir / f"{d.transfer.sha256}.mkv"
    path.write_bytes(b"unrelated-existing-library-file")
    path.chmod(0o600)
    with pytest.raises(DownloadError) as error:
        await run_direct(d, db)
    assert error.value.code == "library_name_collision"
    assert path.read_bytes() == b"unrelated-existing-library-file"
    assert (await transfer_state(db, d.transfer.id)).asset_id is None


@pytest.mark.parametrize(
    "failure,code", [(errno.ENOSPC, "disk_full"), (errno.EROFS, "storage_read_only")]
)
async def test_import_storage_failures_preserve_verified_staging(download, db, failure, code):
    d = download

    async def fail(name):
        if name == "journal_prepared":
            raise OSError(failure, "Synthetic storage failure")

    with pytest.raises(DownloadError) as error:
        await run_direct(d, db, fail)
    assert error.value.code == code
    assert (d.settings.download_staging_dir / f"{d.transfer.id}.part").read_bytes() == d.media
    assert (await transfer_state(db, d.transfer.id)).asset_id is None


async def test_missing_mount_and_symlink_are_rejected(download, db):
    d = download
    original = d.settings.download_library_dir
    moved = original.with_name("detached-library")
    original.rename(moved)
    original.mkdir(mode=0o700)
    with pytest.raises(DownloadError) as error:
        await run_direct(d, db)
    assert error.value.code == "storage_identity_changed" and not d.server.requests
    original.rmdir()
    original.symlink_to(moved, target_is_directory=True)
    with pytest.raises(DownloadError):
        async with db.sessions() as session:
            _, library = await d.d.roots(session)
            with Storage(d.settings).root(library):
                pass


async def test_reservations_block_overcommit_and_execution_rechecks_policy(download, db):
    d = download
    plan, challenge = await challenged(d.s, "second")
    plan = await d.s.p.confirm(
        plan.id, ConfirmPlan(version=challenge.version, token=challenge.token), d.s.current
    )
    request = ExecutePlan(plan_id=plan.id, version=plan.version, resource_id=d.resource.id)
    d.settings.download_free_margin_bytes = 10**18
    with pytest.raises(DownloadError) as error:
        await d.d.execute(request, d.s.current)
    assert error.value.code == "insufficient_storage"
    d.settings.download_free_margin_bytes = 0
    await d.s.p.set_source(d.s.record.provider, SourcePermissionSet(version=1, reason=REASON), None)
    with pytest.raises(DownloadError) as error:
        await d.d.execute(request, d.s.current)
    assert error.value.code == "plan_stale"
    with pytest.raises(DownloadError) as error:
        await run_direct(d, db)
    assert error.value.code == "plan_stale" and not d.server.requests


async def test_permission_change_during_transfer_blocks_import(download, db):
    d = download
    changed = False

    async def revoke(name):
        nonlocal changed
        if name == "checkpoint" and not changed:
            changed = True
            await d.s.p.set_source(
                d.s.record.provider, SourcePermissionSet(version=1, reason=REASON), None
            )

    with pytest.raises(DownloadError) as error:
        await run_direct(d, db, revoke)
    assert error.value.code == "plan_stale"
    assert (await transfer_state(db, d.transfer.id)).asset_id is None


async def test_pause_resume_cancel_discard_and_profile_privacy(download, app, db, client):
    d = download
    s = d.s
    admin, headers = await account(app, client, "downloadadmin", "admin")
    path = f"/api/v1/downloads/{d.transfer.id}"
    assert (await client.get(path)).status_code == 401
    assert (await client.get(path, headers=headers)).status_code == 404
    async with db.sessions.begin() as session:
        session.add(ProfileMembership(profile_id=s.profile, user_id=admin.id))
    assert (await client.get(path, headers=headers)).status_code == 200
    assert (
        await client.post(
            path + "/actions", headers=headers, json={"version": 1, "action": "pause"}
        )
    ).status_code == 404
    paused = await d.d.action(d.transfer.id, TransferAction(version=1, action="pause"), s.current)
    assert paused.state == "paused"
    resumed = await d.d.action(
        d.transfer.id, TransferAction(version=paused.version, action="resume"), s.current
    )
    assert resumed.state == "queued" and resumed.job_id != paused.job_id
    cancelled = await d.d.action(
        d.transfer.id, TransferAction(version=resumed.version, action="cancel"), s.current
    )
    assert cancelled.state == "cancelled" and cancelled.reservation_bytes == 0
    part = d.settings.download_staging_dir / f"{d.transfer.id}.part"
    part.write_bytes(b"owned partial")
    part.chmod(0o600)
    unrelated = d.settings.download_staging_dir / "unrelated"
    unrelated.write_text("keep")
    await d.d.action(
        d.transfer.id,
        TransferAction(version=cancelled.version, action="discard_partial"),
        s.current,
    )
    assert not part.exists() and unrelated.read_text() == "keep"
    resource = await client.post(
        "/api/v1/downloads/resources",
        headers=headers,
        json=d.resource_input.model_dump(mode="json")
        | {"url": d.resource_input.url.get_secret_value()},
    )
    assert resource.status_code == 201, resource.text
    assert "synthetic-secret" not in resource.text and "url" not in resource.json()
    assert (
        await client.post("/api/v1/downloads/resources", headers=s.headers, json={})
    ).status_code == 403


@pytest.mark.parametrize("independent_profile", [False, True])
async def test_plans_share_one_verified_media_object(download, db, client, independent_profile):
    d = download
    other_setup = SimpleNamespace(**vars(d.s))
    if independent_profile:
        response = await client.post(
            "/api/v1/profiles", headers=d.s.headers, json={"name": "Shared media profile"}
        )
        assert response.status_code == 201
        other_setup.profile = uuid.UUID(response.json()["id"])
        await d.s.p.set_policy(
            other_setup.profile,
            "anime",
            PolicySet(rules=PolicyRules(audio_mode="any_voice")),
            d.s.current,
        )
    plan, challenge = await challenged(other_setup, "shared")
    plan = await d.s.p.confirm(
        plan.id, ConfirmPlan(version=challenge.version, token=challenge.token), d.s.current
    )
    second = await d.d.execute(
        ExecutePlan(plan_id=plan.id, version=plan.version, resource_id=d.resource.id), d.s.current
    )
    queue = Queue(db, d.settings)
    first_claim, second_claim = await queue.claim(uuid.uuid4()), await queue.claim(uuid.uuid4())
    assert first_claim is not None
    if independent_profile:
        assert second_claim is not None
        await asyncio.gather(
            Worker(db, d.settings).execute(first_claim),
            Worker(db, d.settings).execute(second_claim),
        )
    else:
        assert second_claim is None
        await Worker(db, d.settings).execute(first_claim)
        second_claim = await queue.claim(uuid.uuid4())
        assert second_claim is not None
        await Worker(db, d.settings).execute(second_claim)
    first, other = await transfer_state(db, d.transfer.id), await transfer_state(db, second.id)
    assert first.state == other.state == "completed", (first.error_code, other.error_code)
    assert first.asset_id == other.asset_id and len(d.server.requests) == 1


def test_network_allowlist_tls_requirement_and_rebinding_defence(monkeypatch):
    settings = Settings(
        download_origins=["https://media.example", "http://media.example", "https://127.0.0.1"]
    )
    for url in (
        "file:///etc/passwd",
        "http://media.example/file",
        "https://user:secret@media.example/file",
        "https://unlisted.example/file",
        "https://media.example/a\r\nx:injected",
    ):
        with pytest.raises(DownloadError):
            parse_url(url, settings)
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", 443))],
    )
    with pytest.raises(DownloadError) as error:
        connect("https://media.example/file?secret=private", settings, {})
    assert error.value.code == "network_address_blocked" and "private" not in str(error.value)


async def test_file_lock_prevents_stale_worker_or_cleanup_race(download, db):
    d = download
    async with db.sessions() as session:
        stage, _ = await d.d.roots(session)
    with d.d.storage.root(stage) as fd, file_lock(fd, f"lock-{d.transfer.id}"):
        with pytest.raises(DownloadError) as error:
            await run_direct(d, db)
        assert error.value.code == "transfer_busy"
    assert not d.server.requests


async def test_trickling_headers_have_a_wall_clock_deadline(download, db):
    d = download
    d.settings.download_socket_timeout = 1
    d.server.mode = "trickle_headers"
    started = time.monotonic()
    with pytest.raises(DownloadError) as error:
        await run_direct(d, db)
    assert error.value.code == "network_timeout"
    assert time.monotonic() - started < 3
    assert (await transfer_state(db, d.transfer.id)).asset_id is None
