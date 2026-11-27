"""Real generated media over a local fault server; no publisher media acquisition."""

import hashlib
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from pydantic import SecretStr
from sqlalchemy import select
from test_downloads import SimulatedCrash, transfer_state
from test_downloads import media as media
from test_downloads import server as server
from test_planning import REASON, challenged
from test_planning import setup as setup
from test_torrents import metainfo

from media_platform.download_schemas import ExecutePlan
from media_platform.jobs import Queue
from media_platform.models import ImportJournal, TorrentResource, TorrentTask
from media_platform.planning_schemas import ConfirmPlan, PolicyRules, PolicySet, SourcePermissionSet
from media_platform.storage import DownloadError
from media_platform.torrent_meta import parse
from media_platform.torrent_runner import TorrentRunner
from media_platform.torrent_schemas import TorrentResourceCreate
from media_platform.torrents import Torrents


@pytest.fixture
async def seed_download(setup, app, db, settings, tmp_path, media, server):
    s = setup
    settings.download_staging_dir, settings.download_library_dir = (
        tmp_path / "stage",
        tmp_path / "library",
    )
    settings.download_origins, settings.download_allow_loopback_http = [server.origin], True
    settings.torrent_enabled = settings.torrent_https_seed_enabled = True
    settings.download_free_margin_bytes = 0
    settings.worker_lease_seconds = 90
    settings.download_verify_timeout = 30
    settings.torrent_attempt_timeout = 60
    await app.state.downloads.init_storage()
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
                allow_deferred_probe=True,
                hdr="allow",
            )
        ),
        s.current,
    )
    raw = metainfo([("generated.s01e01.mkv", media)])
    candidate = await s.p.ingest_release(
        s.data.model_copy(
            update={
                "version": 1,
                "observed_at": s.data.observed_at + timedelta(seconds=1),
                "protocol": "torrent",
                "verification_mode": "torrent_probe",
                "torrent_info_hash": parse(raw).info_hash,
                "torrent_file_index": 0,
                "content_sha256": None,
                "container": "mkv",
                "size_bytes": len(media),
                "resolution": None,
                "video_codec": None,
                "quality_evidence": "unknown",
                "hdr": None,
                "audio": [
                    s.data.audio[0].model_copy(
                        update={"stream_index": None, "codec": None, "codec_evidence": "unknown"}
                    )
                ],
            }
        ),
        None,
    )
    s.candidate = candidate
    service = Torrents(db, settings)
    data = TorrentResourceCreate(
        candidate_id=candidate.id,
        candidate_version=candidate.version,
        metainfo_base64=SecretStr(raw),
        https_seed=SecretStr(server.origin + "/generated?private=fixture"),
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    resource = await service.add_resource(data, None)
    plan, challenge = await challenged(s)
    plan = await s.p.confirm(
        plan.id, ConfirmPlan(version=challenge.version, token=challenge.token), s.current
    )
    transfer = await app.state.downloads.execute(
        ExecutePlan(plan_id=plan.id, version=plan.version, resource_id=resource.id), s.current
    )
    claim = await Queue(db, settings).claim(uuid.uuid4())
    return SimpleNamespace(
        s=s,
        service=service,
        data=data,
        transfer=transfer,
        claim=claim,
        media=media,
        server=server,
        settings=settings,
    )


async def test_piece_seed_import_and_paused_cleanup(seed_download, db, monkeypatch):
    t = seed_download

    def forbidden(*args):
        raise AssertionError("HTTP seed must not construct a peer engine")

    monkeypatch.setattr("media_platform.torrent_runner.Engine", forbidden)
    await TorrentRunner(db, t.settings).run(t.transfer.id, t.claim)
    row = await transfer_state(db, t.transfer.id)
    assert row.state == "completed" and row.sha256 == hashlib.sha256(t.media).hexdigest()
    async with db.sessions() as session:
        task = await session.get(TorrentTask, row.id)
        journal = await session.get(ImportJournal, row.id)
        assert task.network_complete and task.cleaned_at
        assert journal.media_report["integrity_basis"] == "bittorrent_v1"
        assert journal.media_report["resolution"] == 1080
    assert (t.settings.download_library_dir / f"{row.sha256}.mkv").read_bytes() == t.media


async def test_piece_seed_completion_recovers_without_any_network(seed_download, db, monkeypatch):
    t = seed_download

    async def crash(event):
        if event == "torrent_stopped":
            raise SimulatedCrash()

    with pytest.raises(SimulatedCrash):
        await TorrentRunner(db, t.settings, crash).run(t.transfer.id, t.claim)

    def forbidden(*args):
        raise AssertionError("Completed recovery must remain offline")

    monkeypatch.setattr("media_platform.torrent_seed.connect", forbidden)
    monkeypatch.setattr("media_platform.torrent_runner.Engine", forbidden)
    await TorrentRunner(db, t.settings).run(t.transfer.id, t.claim)
    assert (await transfer_state(db, t.transfer.id)).state == "completed"


@pytest.mark.parametrize(
    "mode,code",
    [
        ("corrupt", "torrent_piece_mismatch"),
        ("redirect", "redirect_not_allowed"),
        ("wrong_size", "remote_size_changed"),
    ],
)
async def test_piece_seed_rejects_corruption_and_transport_changes(seed_download, db, mode, code):
    t = seed_download
    if mode == "corrupt":
        t.server.data = b"X" + t.media[1:]
    else:
        t.server.mode = mode
    with pytest.raises(DownloadError, match=code):
        await TorrentRunner(db, t.settings).run(t.transfer.id, t.claim)
    assert (await transfer_state(db, t.transfer.id)).state != "completed"
    assert not list(t.settings.download_library_dir.glob("*.mkv"))


async def test_piece_seed_resume_rechecks_pieces(seed_download, db):
    t = seed_download
    t.server.drop = True
    with pytest.raises(DownloadError, match="download_interrupted"):
        await TorrentRunner(db, t.settings).run(t.transfer.id, t.claim)
    await TorrentRunner(db, t.settings).run(t.transfer.id, t.claim)
    assert (await transfer_state(db, t.transfer.id)).state == "completed"
    assert t.server.requests[-1]["range"]


async def test_seed_requires_explicit_capability_and_origin(seed_download):
    t = seed_download
    t.settings.torrent_https_seed_enabled = False
    with pytest.raises(DownloadError, match="torrent_https_seed_not_allowed"):
        await t.service.add_resource(t.data, None)
    t.settings.torrent_https_seed_enabled = True
    t.settings.download_origins = []
    with pytest.raises(DownloadError, match="origin_not_allowed"):
        await t.service.add_resource(t.data, None)


async def test_full_piece_file_recovers_offline_before_receipt_even_after_url_expiry(
    seed_download, db, monkeypatch
):
    t = seed_download

    async def crash(event):
        if event == "torrent_checkpoint" and (
            await transfer_state(db, t.transfer.id)
        ).bytes_downloaded == len(t.media):
            raise SimulatedCrash()

    with pytest.raises(SimulatedCrash):
        await TorrentRunner(db, t.settings, crash).run(t.transfer.id, t.claim)
    async with db.sessions.begin() as session:
        resource = await session.scalar(select(TorrentResource))
        resource.expires_at = datetime.now(UTC) - timedelta(seconds=1)

    def forbidden(*args):
        raise AssertionError("Full piece-verified recovery contacted a mirror")

    monkeypatch.setattr("media_platform.torrent_seed.connect", forbidden)
    await TorrentRunner(db, t.settings).run(t.transfer.id, t.claim)
    assert (await transfer_state(db, t.transfer.id)).state == "completed"
