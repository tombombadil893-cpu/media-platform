import base64
import hashlib
import json
import os
import subprocess
import uuid

import pytest
from pydantic import ValidationError
from test_downloads import SimulatedCrash, transfer_state
from test_downloads import media as media
from test_planning import release
from test_planning import setup as setup
from test_torrents import metainfo
from test_torrents import seed as seed
from test_torrents import torrent as torrent

from media_platform.aniliberty import normalize, validate_selection_endpoint
from media_platform.config import Settings
from media_platform.download_schemas import ExecutePlan
from media_platform.http_transfer import parse_url
from media_platform.jobs import Queue
from media_platform.media_verify import verify
from media_platform.models import LibraryAsset, TorrentTask
from media_platform.planning_schemas import (
    ConfirmPlan,
    PlanCreate,
    PlanVersion,
    PolicyRules,
    PolicySet,
    ReleaseInput,
)
from media_platform.policy import evaluate
from media_platform.storage import DownloadError
from media_platform.torrent_meta import parse
from media_platform.torrent_runner import TorrentRunner
from media_platform.tracking_schemas import AnimeSelection
from media_platform.worker import Worker


def provider_fixture():
    raw = base64.b64decode(metainfo([("episode-02.mkv", b"second"), ("episode-01.mkv", b"first")]))
    meta = parse(base64.b64encode(raw).decode())
    episode = str(uuid.uuid4())
    selection = AnimeSelection(
        release_id=123,
        torrent_id=456,
        episode_id=episode,
        ordinal=1,
        info_hash=meta.info_hash,
        file_index=1,
        file_name="episode-01.mkv",
        size_bytes=5,
    )
    details = {
        "id": 123,
        "is_blocked_by_geo": False,
        "is_blocked_by_copyrights": False,
        "episodes": [{"id": episode, "ordinal": 1}],
        "name": {"main": "Original generated fixture"},
        "type": {"value": "TV"},
        "year": 2026,
        "members": [{"role": {"value": "voicing"}}],
        "torrents": [
            {
                "id": 456,
                "hash": meta.info_hash,
                "size": 11,
                "codec": {"value": "x264/AVC"},
                "quality": {"value": "720p"},
            }
        ],
    }
    return details, raw, selection


def test_adapter_binds_reviewed_file_and_keeps_unknown_properties_unknown():
    details, raw, selection = provider_fixture()
    manifest = normalize(details, raw, selection)
    r = manifest.releases[0]
    assert r.torrent_file_index == 1 and r.content_sha256 is None
    assert r.hdr is None and r.audio[0].codec is None and r.audio[0].stream_index is None
    assert r.audio[0].language == "ru" and r.audio[0].language_evidence == "trusted_metadata"
    assert not manifest.observation.synopses
    assert "passkey" not in manifest.model_dump_json()


@pytest.mark.parametrize(
    "change", ["geo", "copyright", "missing_flag", "index", "name", "voice", "episode", "hash"]
)
def test_adapter_rejects_changed_or_blocked_source(change):
    details, raw, selection = provider_fixture()
    if change == "geo":
        details["is_blocked_by_geo"] = True
    if change == "copyright":
        details["is_blocked_by_copyrights"] = True
    if change == "missing_flag":
        details.pop("is_blocked_by_geo")
    if change == "voice":
        details["members"] = []
    if change == "episode":
        details["episodes"][0]["ordinal"] = 2
    if change == "hash":
        details["torrents"][0]["hash"] = "a" * 40
    if change == "index":
        selection.file_index = 0
    if change == "name":
        selection.file_name = "different.mkv"
    with pytest.raises(DownloadError):
        normalize(details, raw, selection)


def test_adapter_rejects_arbitrary_endpoints_and_http_exception_is_tracker_only():
    _, _, selection = provider_fixture()
    with pytest.raises(DownloadError):
        validate_selection_endpoint("https://evil.invalid", selection)
    settings = Settings(
        download_origins=["http://tracker.example"], torrent_allow_http_trackers=True
    )
    with pytest.raises(DownloadError):
        parse_url("http://tracker.example/announce", settings)
    assert (
        parse_url("http://tracker.example/announce", settings, allow_public_http=True).hostname
        == "tracker.example"
    )


def test_deferred_contract_requires_torrent_and_explicit_policy():
    data = release(
        protocol="torrent",
        verification_mode="torrent_probe",
        torrent_info_hash="a" * 40,
        torrent_file_index=0,
    )
    strict = evaluate(
        PolicyRules(audio_mode="any_voice", protocols=["torrent"]),
        data,
        "fixture",
        "ru",
        "en",
        {},
        [],
    )
    assert "deferred_probe_not_allowed" in strict.reasons
    with pytest.raises(ValidationError):
        ReleaseInput.model_validate({**data.model_dump(), "protocol": "http"})
    with pytest.raises(ValidationError):
        ReleaseInput.model_validate({**data.model_dump(), "content_sha256": "b" * 64})


@pytest.mark.parametrize("torrent", [True], indirect=True)
async def test_worker_derives_hash_from_verified_torrent_then_imports(torrent, db):
    t = torrent
    assert t.transfer.sha256 is None
    await Worker(db, t.settings).run(once=True)
    row = await transfer_state(db, t.transfer.id)
    assert row.state == "completed", row.error_code
    assert row.sha256 == hashlib.sha256(t.media).hexdigest()
    async with db.sessions() as session:
        asset = await session.get(LibraryAsset, row.asset_id)
        task = await session.get(TorrentTask, row.id)
        assert asset.media_report["integrity_basis"] == "bittorrent_v1"
        assert asset.media_report["sha256_provenance"] == "computed_after_piece_verification"
        assert asset.media_report["selected_audio_index"] == 1
        assert task.network_complete and task.cleaned_at
    assert (t.settings.download_library_dir / f"{row.sha256}.mkv").read_bytes() == t.media
    assert not t.workspace.exists()


@pytest.mark.parametrize("torrent", [True], indirect=True)
async def test_derived_hash_completion_recovers_offline(torrent, db, monkeypatch):
    t = torrent
    claim = await Queue(db, t.settings).claim(uuid.uuid4())

    async def crash(name):
        if name == "torrent_stopped":
            raise SimulatedCrash()

    with pytest.raises(SimulatedCrash):
        await TorrentRunner(db, t.settings, crash).run(t.transfer.id, claim)
    row = await transfer_state(db, t.transfer.id)
    assert row.sha256 == hashlib.sha256(t.media).hexdigest()

    def forbidden(*args, **kwargs):
        raise AssertionError("completed recovery started a network engine")

    monkeypatch.setattr("media_platform.torrent_runner.Engine", forbidden)
    await TorrentRunner(db, t.settings).run(t.transfer.id, claim)
    assert (await transfer_state(db, t.transfer.id)).state == "completed"


@pytest.mark.parametrize(
    "change,code",
    [
        ("multiple", "audio_stream_ambiguous"),
        ("language", "audio_tag_conflicts"),
        ("codec", "audio_codec_not_allowed"),
    ],
)
async def test_pending_audio_probe_rejects_ambiguous_or_conflicting_streams(
    tmp_path, monkeypatch, change, code
):
    path = tmp_path / "original.mkv"
    path.write_bytes(b"original fixture")
    data = release(
        protocol="torrent",
        verification_mode="torrent_probe",
        torrent_info_hash="a" * 40,
        torrent_file_index=0,
        container="mkv",
        size_bytes=path.stat().st_size,
        hdr=None,
    )
    data.audio[0].stream_index = data.audio[0].codec = None
    streams = [
        {"index": 0, "codec_type": "video", "codec_name": "h264", "height": 1080},
        {"index": 1, "codec_type": "audio", "codec_name": "aac", "tags": {"language": "rus"}},
    ]
    if change == "multiple":
        streams.append({**streams[1], "index": 2})
    if change == "language":
        streams[1]["tags"]["language"] = "jpn"
    if change == "codec":
        streams[1]["codec_name"] = "dts"

    async def probe(*args):
        return json.dumps(
            {"streams": streams, "format": {"format_name": "matroska", "duration": "4"}}
        ).encode()

    monkeypatch.setattr("media_platform.media_verify.media_command", probe)
    effective = {
        "rules": PolicyRules(
            audio_mode="any_voice", hdr="allow", allow_deferred_probe=True
        ).model_dump()
    }
    fd = os.open(path, os.O_RDONLY)
    try:
        with pytest.raises(DownloadError, match=code):
            await verify(
                fd,
                data,
                {"audio": {"track_id": data.audio[0].track_id}},
                effective,
                Settings(),
                torrent_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
            )
    finally:
        os.close(fd)


async def test_actual_dual_audio_file_binds_unique_russian_stream_and_decodes(tmp_path, media):
    original, dual = tmp_path / "original.mkv", tmp_path / "dual.mkv"
    original.write_bytes(media)
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-i",
            str(original),
            "-map",
            "0",
            "-map",
            "0:a:0",
            "-c",
            "copy",
            "-metadata:s:a:1",
            "language=jpn",
            str(dual),
        ],
        check=True,
    )
    data = release(
        protocol="torrent",
        verification_mode="torrent_probe",
        torrent_info_hash="a" * 40,
        torrent_file_index=0,
        container="mkv",
        size_bytes=dual.stat().st_size,
        hdr=None,
    )
    data.audio[0].stream_index = data.audio[0].codec = None
    effective = {
        "rules": PolicyRules(
            audio_mode="any_voice", hdr="allow", allow_deferred_probe=True
        ).model_dump()
    }
    fd = os.open(dual, os.O_RDONLY)
    try:
        report = await verify(
            fd,
            data,
            {"audio": {"track_id": data.audio[0].track_id}},
            effective,
            Settings(),
            torrent_sha256=hashlib.sha256(dual.read_bytes()).hexdigest(),
        )
    finally:
        os.close(fd)
    assert report["selected_audio_index"] == 1
    assert report["audio_binding"] == "publisher_attestation_and_unique_language_stream"
    assert len(report["audio_streams"]) == 2 and report["decode_checked"]


@pytest.mark.parametrize("torrent", [True], indirect=True)
async def test_another_profile_reuses_verified_torrent_bytes_without_network(
    torrent, db, client, monkeypatch
):
    t = torrent
    await Worker(db, t.settings).run(once=True)
    first = await transfer_state(db, t.transfer.id)
    assert first.state == "completed"
    response = await client.post(
        "/api/v1/profiles", headers=t.s.headers, json={"name": "Second original fixture profile"}
    )
    profile = uuid.UUID(response.json()["id"])
    await t.s.p.set_policy(
        profile,
        "anime",
        PolicySet(
            rules=PolicyRules(
                audio_mode="any_voice",
                protocols=["torrent"],
                hdr="allow",
                allow_deferred_probe=True,
            )
        ),
        t.s.current,
    )
    resource = await t.service.add_resource(t.request, None)
    plan = await t.s.p.create_plan(
        PlanCreate(
            profile_id=profile,
            episode_id=t.s.episode.id,
            mode="manual",
            candidate_id=t.s.candidate.id,
        ),
        "second-profile",
        t.s.current,
    )
    challenge = await t.s.p.challenge(plan.id, PlanVersion(version=plan.version), t.s.current)
    plan = await t.s.p.confirm(
        plan.id, ConfirmPlan(version=challenge.version, token=challenge.token), t.s.current
    )
    row = await t.d.execute(
        ExecutePlan(plan_id=plan.id, version=plan.version, resource_id=resource.id), t.s.current
    )
    assert row.sha256 == first.sha256

    def forbidden(*args, **kwargs):
        raise AssertionError("Reused torrent library content started another network engine")

    monkeypatch.setattr("media_platform.torrent_runner.Engine", forbidden)
    queue = Queue(db, t.settings)
    claim = await queue.claim(uuid.uuid4())
    assert claim.id == row.job_id
    await TorrentRunner(db, t.settings).run(row.id, claim)
    await queue.finish(claim, result={"state": "completed"})
    second = await transfer_state(db, row.id)
    assert second.state == "completed" and second.asset_id == first.asset_id
    assert (t.settings.download_library_dir / f"{first.sha256}.mkv").read_bytes() == t.media
