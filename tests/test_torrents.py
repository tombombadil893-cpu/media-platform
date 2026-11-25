import base64
import hashlib
import json
import os
import time
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from pydantic import SecretStr
from sqlalchemy import func, select, update
from test_api import account
from test_downloads import SimulatedCrash, transfer_state
from test_downloads import media as media
from test_planning import REASON, challenged
from test_planning import setup as setup

from media_platform.config import Settings
from media_platform.download_schemas import ExecutePlan, TransferAction
from media_platform.jobs import Queue
from media_platform.models import AuditEvent, ImportJournal, Job, TorrentResource, TorrentTask
from media_platform.planning_schemas import ConfirmPlan, PolicyRules, PolicySet, SourcePermissionSet
from media_platform.storage import DownloadError
from media_platform.torrent_engine import native
from media_platform.torrent_meta import decode, encode, inspect, parse, peer_allowed
from media_platform.torrent_runner import TorrentRunner
from media_platform.torrent_schemas import Peer, TorrentResourceCreate
from media_platform.torrent_storage import clear, data_name, directory, placeholder
from media_platform.torrents import Torrents
from media_platform.worker import Worker


def metainfo(files):
    piece = 65536
    joined = b"".join(data for _, data in files)
    info = {
        b"name": b"original-fixture",
        b"files": [{b"path": [name.encode()], b"length": len(data)} for name, data in files],
        b"piece length": piece,
        b"pieces": b"".join(
            hashlib.sha1(joined[n : n + piece]).digest() for n in range(0, len(joined), piece)
        ),
    }
    return base64.b64encode(
        encode(
            {
                b"info": info,
                b"announce": b"https://unapproved.invalid/announce?passkey=private-fixture",
                b"url-list": [b"https://unapproved.invalid/webseed"],
            }
        )
    ).decode()


@pytest.fixture
def seed(tmp_path, media):
    lt = native()
    # The selected video shares boundary pieces with two unselected original files.
    files = [("before.txt", b"a" * 10003), ("episode.mkv", media), ("after.txt", b"z" * 180003)]
    raw = metainfo(files)
    parent = tmp_path / "seed"
    root = parent / "original-fixture"
    root.mkdir(parents=True)
    for name, data in files:
        (root / name).write_bytes(data)
    session = lt.session(
        {
            "listen_interfaces": "127.0.0.1:0",
            "enable_dht": False,
            "enable_lsd": False,
            "enable_upnp": False,
            "enable_natpmp": False,
            "enable_incoming_utp": False,
            "enable_outgoing_utp": False,
            "allow_multiple_connections_per_ip": True,
        }
    )
    params = lt.add_torrent_params()
    params.ti = lt.torrent_info(encode({b"info": decode(base64.b64decode(raw))[b"info"]}))
    params.save_path = str(parent)
    params.flags &= ~(lt.torrent_flags.auto_managed | lt.torrent_flags.paused)
    params.flags |= (
        lt.torrent_flags.seed_mode
        | lt.torrent_flags.disable_pex
        | lt.torrent_flags.disable_dht
        | lt.torrent_flags.disable_lsd
    )
    handle = session.add_torrent(params)
    deadline = time.monotonic() + 5
    while not session.listen_port() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert session.listen_port() > 0
    value = SimpleNamespace(
        raw=raw,
        meta=parse(raw),
        session=session,
        handle=handle,
        port=session.listen_port(),
        root=root,
        files=files,
    )
    yield value
    handle.pause()
    session.pause()
    session.remove_torrent(handle)
    value.handle = value.session = None


@pytest.fixture
async def torrent(setup, app, db, settings, tmp_path, seed, media, request):
    s = setup
    settings.download_staging_dir, settings.download_library_dir = (
        tmp_path / "staging",
        tmp_path / "library",
    )
    settings.download_free_margin_bytes = 0
    settings.download_verify_timeout = 30
    settings.worker_lease_seconds = 90
    settings.torrent_enabled = settings.torrent_allow_loopback_peers = True
    settings.torrent_stall_timeout = 15
    settings.torrent_attempt_timeout = 60
    d, service = app.state.downloads, Torrents(db, settings)
    await d.init_storage()
    await s.p.set_source(
        s.record.provider, SourcePermissionSet(version=1, allow_torrent=True, reason=REASON), None
    )
    await s.p.set_policy(
        s.profile,
        "anime",
        PolicySet(
            rules=PolicyRules(
                audio_mode="any_voice",
                protocols=["torrent"],
                allow_deferred_probe=bool(getattr(request, "param", False)),
                hdr="allow" if getattr(request, "param", False) else "sdr_only",
            )
        ),
        s.current,
    )
    s.data = s.data.model_copy(
        update={
            "version": 1,
            "observed_at": s.data.observed_at + timedelta(seconds=1),
            "protocol": "torrent",
            "torrent_info_hash": seed.meta.info_hash,
            "torrent_file_index": 1,
            "content_sha256": hashlib.sha256(media).hexdigest(),
            "container": "mkv",
            "size_bytes": len(media),
            "audio": [s.data.audio[0].model_copy(update={"stream_index": 1})],
        }
    )
    if getattr(request, "param", False):
        s.data = s.data.model_copy(
            update={
                "verification_mode": "torrent_probe",
                "content_sha256": None,
                "hdr": None,
                "audio": [
                    s.data.audio[0].model_copy(
                        update={"stream_index": None, "codec": None, "codec_evidence": "unknown"}
                    )
                ],
            }
        )
    s.candidate = await s.p.ingest_release(s.data, None)
    request = TorrentResourceCreate(
        candidate_id=s.candidate.id,
        candidate_version=s.candidate.version,
        metainfo_base64=SecretStr(seed.raw),
        peers=[Peer(host="127.0.0.1", port=seed.port)],
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    resource = await service.add_resource(request, None)
    plan, challenge = await challenged(s)
    plan = await s.p.confirm(
        plan.id, ConfirmPlan(version=challenge.version, token=challenge.token), s.current
    )
    execute = ExecutePlan(plan_id=plan.id, version=plan.version, resource_id=resource.id)
    transfer = await d.execute(execute, s.current)
    return SimpleNamespace(
        s=s,
        d=d,
        service=service,
        resource=resource,
        request=request,
        execute=execute,
        transfer=transfer,
        seed=seed,
        settings=settings,
        media=media,
        workspace=settings.download_staging_dir / ("torrent-" + str(transfer.id)),
    )


async def run_direct(t, db, hook=None):
    queue = Queue(db, t.settings)
    claim = await queue.claim(uuid.uuid4())
    assert claim and claim.id == t.transfer.job_id
    try:
        result = await TorrentRunner(db, t.settings, hook).run(t.transfer.id, claim)
    except DownloadError as error:
        await t.d.failed(t.transfer.id, claim, error)
        await queue.finish(claim, error=error.code, retryable=error.retryable)
        raise
    else:
        await queue.finish(claim, result=result)
    return claim


def test_metainfo_inspection_is_offline_and_redacted():
    raw = metainfo([("original.mkv", b"fixture")])
    view = inspect(raw)
    assert view["files"] == [{"index": 0, "name": "original.mkv", "size_bytes": 7}]
    assert "passkey" not in json.dumps(view) and "announce" not in json.dumps(view)


@pytest.mark.parametrize(
    "change", ["parent", "absolute", "backslash", "symlink", "duplicate", "v2", "pieces"]
)
def test_unsafe_or_unsupported_metainfo_rejected(change):
    root = decode(base64.b64decode(metainfo([("fixture", b"hello")])))
    info = root[b"info"]
    if change in {"parent", "absolute", "backslash"}:
        info[b"files"][0][b"path"] = [
            {"parent": b"..", "absolute": b"/etc", "backslash": b"a\\b"}[change]
        ]
    elif change == "symlink":
        info[b"files"][0][b"attr"] = b"l"
    elif change == "duplicate":
        info[b"files"].append(info[b"files"][0])
    elif change == "v2":
        info[b"meta version"] = 2
    else:
        info[b"pieces"] = b"invalid"
    with pytest.raises(DownloadError):
        parse(base64.b64encode(encode(root)).decode())


@pytest.mark.parametrize(
    "raw", [b"i01e", b"i-0e", b"d1:bi1e1:ai2ee", b"d1:ai1e1:ai2ee", b"l" * 25 + b"e" * 25]
)
def test_noncanonical_bencode_rejected(raw):
    with pytest.raises(DownloadError):
        decode(raw)


def test_peer_networks_default_deny_and_private_addresses_stay_denied():
    settings = Settings()
    assert not peer_allowed("8.8.8.8", 6881, settings)
    settings.torrent_allow_public_peers = True
    assert peer_allowed("8.8.8.8", 6881, settings)
    for host in ("127.0.0.1", "192.168.1.1", "169.254.169.254", "::1", "ff02::1", "not-an-ip"):
        assert not peer_allowed(host, 6881, settings)


async def test_worker_selects_file_pauses_imports_and_removes_owned_metadata(torrent, db, client):
    t = torrent
    assert (await t.d.execute(t.execute, t.s.current)).id == t.transfer.id
    await Worker(db, t.settings).run(once=True)
    row = await transfer_state(db, t.transfer.id)
    assert row.state == "completed", (row.state, row.error_code)
    assert row.protocol == "torrent" and row.resource_id is None
    assert row.reservation_bytes == 0
    assert (t.settings.download_library_dir / f"{row.sha256}.mkv").read_bytes() == t.media
    assert not t.workspace.exists()
    assert not (
        t.settings.download_staging_dir / f"torrent-resource-{t.resource.id}.secret"
    ).exists()
    for name, data in t.seed.files:
        assert (t.seed.root / name).read_bytes() == data
    async with db.sessions() as session:
        task = await session.get(TorrentTask, row.id)
        assert task.network_complete and task.stopped_at <= task.cleaned_at
        assert (await session.get(TorrentResource, t.resource.id)).retired
        assert (await session.get(ImportJournal, row.id)).phase == "committed"
        assert (await session.get(Job, row.job_id)).state == "succeeded"
        for model in (Job, AuditEvent, TorrentResource, TorrentTask):
            assert "passkey" not in repr(
                [r.__dict__ for r in (await session.scalars(select(model))).all()]
            )
    response = await client.get(f"/api/v1/downloads/{row.id}/torrent", headers=t.s.headers)
    assert response.status_code == 200 and response.json()["cleaned_at"]
    plan = await client.get(f"/api/v1/planning/plans/{row.plan_id}", headers=t.s.headers)
    assert plan.status_code == 200
    assert plan.json()["execution_status"] == "explicit_torrent_execution"
    assert plan.json()["snapshot"]["selected"]["torrent"]["file_index"] == 1


@pytest.mark.parametrize(
    "phase", ["torrent_stopped", "verified", "journal_prepared", "published", "committed"]
)
async def test_crash_after_completion_recovers_without_restarting_engine(
    torrent, db, monkeypatch, phase
):
    t = torrent
    claim = await Queue(db, t.settings).claim(uuid.uuid4())

    async def crash(name):
        if name == phase:
            raise SimulatedCrash

    with pytest.raises(SimulatedCrash):
        await TorrentRunner(db, t.settings, crash).run(t.transfer.id, claim)
    assert t.workspace.exists() and (t.workspace / "resume").exists()
    async with db.sessions() as session:
        task = await session.get(TorrentTask, t.transfer.id)
        assert task.network_complete and task.cleaned_at is None

    def forbidden(*args, **kwargs):
        raise AssertionError("Completed torrent must not restart networking")

    monkeypatch.setattr("media_platform.torrent_runner.Engine", forbidden)
    result = await TorrentRunner(db, t.settings).run(t.transfer.id, claim)
    await Queue(db, t.settings).finish(claim, result=result)
    assert (await transfer_state(db, t.transfer.id)).state == "completed"
    assert not t.workspace.exists()


async def test_pause_rehashes_partial_and_repairs_corrupt_piece(torrent, db):
    t = torrent
    t.settings.torrent_download_limit = 1024 * 1024
    paused = False

    async def pause(name):
        nonlocal paused
        row = await transfer_state(db, t.transfer.id)
        if name == "torrent_checkpoint" and row.bytes_downloaded > 256 * 1024 and not paused:
            paused = True
            await t.d.action(
                row.id, TransferAction(version=row.version, action="pause"), t.s.current
            )

    with pytest.raises(DownloadError) as error:
        await run_direct(t, db, pause)
    assert error.value.code in {"lease_lost", "transfer_stopped"}
    row = await transfer_state(db, t.transfer.id)
    assert row.state == "paused" and row.bytes_downloaded > 0
    selected = t.workspace / data_name(1)
    with selected.open("r+b") as file:
        file.seek(65536)
        file.write(b"CORRUPTED PIECE")
    t.transfer = await t.d.action(
        row.id, TransferAction(version=row.version, action="resume"), t.s.current
    )
    t.settings.torrent_download_limit = 0
    await run_direct(t, db)
    async with db.sessions() as session:
        task = await session.get(TorrentTask, t.transfer.id)
        assert task.resumed_bytes > 0
    assert (t.settings.download_library_dir / f"{row.sha256}.mkv").read_bytes() == t.media


async def test_verification_failure_keeps_paused_files_and_blocks_network_restart(
    torrent, db, monkeypatch
):
    t = torrent

    async def fail(*args, **kwargs):
        raise DownloadError("media_decode_failed")

    monkeypatch.setattr("media_platform.torrent_runner.verify", fail)
    with pytest.raises(DownloadError, match="media_decode_failed"):
        await run_direct(t, db)
    row = await transfer_state(db, t.transfer.id)
    assert row.state == "failed" and t.workspace.exists()
    async with db.sessions() as session:
        task = await session.get(TorrentTask, row.id)
        assert task.network_complete and task.stopped_at and task.cleaned_at is None
        assert not (await session.get(TorrentResource, t.resource.id)).retired
    selected = t.workspace / data_name(1)
    selected.write_bytes(b"changed after completion")
    t.transfer = await t.d.action(
        row.id, TransferAction(version=row.version, action="resume"), t.s.current
    )

    def forbidden(*args, **kwargs):
        raise AssertionError("Durably completed torrent must stay offline")

    monkeypatch.setattr("media_platform.torrent_runner.Engine", forbidden)
    with pytest.raises(DownloadError, match="completed_torrent_file_changed"):
        await run_direct(t, db)
    assert not list(t.settings.download_library_dir.glob("*.mkv"))


async def test_final_attempt_commit_schedules_idempotent_cleanup(torrent, db):
    t = torrent
    async with db.sessions.begin() as session:
        await session.execute(update(Job).where(Job.id == t.transfer.job_id).values(max_attempts=1))
    queue = Queue(db, t.settings)
    claim = await queue.claim(uuid.uuid4())

    async def crash(name):
        if name == "committed":
            raise SimulatedCrash

    with pytest.raises(SimulatedCrash):
        await TorrentRunner(db, t.settings, crash).run(t.transfer.id, claim)
    async with db.sessions.begin() as session:
        await session.execute(
            update(Job)
            .where(Job.id == claim.id)
            .values(lease_until=func.clock_timestamp() - timedelta(seconds=1))
        )
    assert await queue.claim(uuid.uuid4()) is None
    assert await t.service.schedule_cleanup() == 1
    assert await t.service.schedule_cleanup() == 0
    cleanup = await queue.claim(uuid.uuid4())
    assert cleanup.kind == "torrent.cleanup"
    await Worker(db, t.settings).execute(cleanup)
    assert not t.workspace.exists()
    assert await t.service.schedule_cleanup() == 0


async def test_torrent_resource_validation_and_admin_inspection(torrent, app, client, monkeypatch):
    t = torrent
    _, admin = await account(app, client, "torrentadmin", "admin")
    response = await client.post(
        "/api/v1/downloads/torrent-inspect", headers=admin, json={"metainfo_base64": t.seed.raw}
    )
    assert response.status_code == 200 and response.json()["files"][1]["index"] == 1
    assert "passkey" not in response.text
    assert (
        await client.post(
            "/api/v1/downloads/torrent-inspect",
            headers=t.s.headers,
            json={"metainfo_base64": t.seed.raw},
        )
    ).status_code == 403
    for change, code in [
        ({"peers": [Peer(host="192.168.0.1", port=1)]}, "torrent_peer_not_allowed"),
        ({"peers": [], "use_trackers": True}, "torrent_peer_source_required"),
        (
            {"metainfo_base64": SecretStr(metainfo([("other", b"abc")]))},
            "torrent_candidate_mismatch",
        ),
    ]:
        with pytest.raises(DownloadError, match=code):
            await t.service.add_resource(t.request.model_copy(update=change), None)


def test_workspace_cleanup_refuses_unowned_entries_and_recovers_empty_crash(tmp_path):
    task = placeholder(uuid.uuid4(), "a" * 40, 0, 1)
    stage = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        with directory(stage, task, create=True):
            unexpected = tmp_path / ("torrent-" + str(task.transfer_id)) / "unrelated"
            unexpected.write_bytes(b"preserve")
            unexpected.chmod(0o600)
        with pytest.raises(DownloadError, match="unexpected_torrent_file"):
            clear(stage, task)
        assert unexpected.read_bytes() == b"preserve"
        unexpected.unlink()
        owner = unexpected.parent / "owner"
        owner.unlink()
        # A nonempty directory with a missing marker must never be silently considered clean.
        unexpected.write_bytes(b"preserve")
        with pytest.raises(DownloadError, match="torrent_workspace_changed"):
            clear(stage, task)
        unexpected.unlink()
        clear(stage, task)
        assert not unexpected.parent.exists()
        unexpected.parent.mkdir(mode=0o700)
        with directory(stage, task, create=True):
            assert owner.exists()
        clear(stage, task)
        clear(stage, task)
    finally:
        os.close(stage)
