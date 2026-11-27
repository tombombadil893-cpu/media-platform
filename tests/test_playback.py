"""Real generated MKV, exact audio preservation, VTT, fenced preparation and cache limits."""

import asyncio
import hashlib
import json
import os
import subprocess
import uuid

import pytest
from sqlalchemy import select
from test_downloads import server as server
from test_planning import setup as setup
from test_web import playable as playable

from media_platform import playback
from media_platform.jobs import Queue
from media_platform.models import ImportJournal, LibraryAsset, PlaybackSession
from media_platform.storage import DownloadError
from media_platform.worker import dispatch


@pytest.fixture
def media_format(request):
    return getattr(request, "param", ("mkv", 2, "aac"))


@pytest.fixture
def media(tmp_path_factory, media_format):
    path = tmp_path_factory.mktemp("playback-mkv")
    (path / "fixture.srt").write_text(
        "1\n00:00:00,000 --> 00:00:01,900\nGenerated subtitle fixture\n", encoding="utf-8"
    )
    subprocess.run(
        [
            "/usr/bin/ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=1920x1080:rate=24",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=880:sample_rate=48000",
            "-i",
            str(path / "fixture.srt"),
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-map",
            "2:a",
            "-map",
            "3:s",
            "-t",
            "2",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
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
            media_format[2],
            "-c:s",
            "srt",
            "-metadata:s:a:0",
            "language=eng",
            "-metadata:s:a:1",
            "language=rus",
            "-metadata:s:s:0",
            "language=eng",
            str(path / "fixture.mkv"),
        ],
        check=True,
        timeout=45,
    )
    return (path / "fixture.mkv").read_bytes()


async def begin(playable, client, settings, tmp_path):
    settings.state_dir = tmp_path / "state"
    settings.state_dir.mkdir(mode=0o700)
    response = await client.post(
        "/api/v1/web/playback",
        headers=playable.s.headers,
        json={"transfer_id": str(playable.transfer.id)},
    )
    assert response.status_code == 200, response.text
    return response.json()


async def claim_job(db, settings):
    queue = Queue(db, settings)
    claim = await queue.claim(uuid.uuid4())
    assert claim and claim.kind == "playback.prepare"
    return queue, claim


def packets(path, stream):
    return [
        p["data_hash"]
        for p in json.loads(
            subprocess.check_output(
                [
                    "/usr/bin/ffprobe",
                    "-v",
                    "error",
                    "-select_streams",
                    str(stream),
                    "-show_packets",
                    "-show_data_hash",
                    "sha256",
                    "-show_entries",
                    "packet=data_hash",
                    "-of",
                    "json",
                    str(path),
                ],
                timeout=20,
            )
        )["packets"]
    ]


async def test_mkv_exact_audio_subtitles_ranges_and_recovery(
    playable, client, db, settings, tmp_path, monkeypatch
):
    player = await begin(playable, client, settings, tmp_path)
    auth = playable.s.headers
    status_url = f"/api/v1/web/playback/{player['id']}/status"
    assert player["preparation"] == "queued"
    assert (await client.get(player["media_url"], headers=auth)).status_code == 409
    queue, claim = await claim_job(db, settings)
    assert await queue.claim(uuid.uuid4()) is None  # only one preparation across workers
    result = await dispatch(claim, settings)  # actual isolated child + FFmpeg
    assert result["audio_index"] == 2 and result["audio_copied"] is True
    assert len(result["subtitles"]) == 1
    async with db.sessions() as session:
        asset = await session.scalar(select(LibraryAsset))
        original = settings.download_library_dir / asset.relative_name
    assert hashlib.sha256(original.read_bytes()).hexdigest() == asset.sha256
    output = settings.state_dir / "playback-cache" / f"{claim.id.hex}.mp4"
    assert packets(original, 2) == packets(output, 1)
    assert packets(original, 1) != packets(output, 1)
    # Concurrent download admission counts playback's output reservation.
    from media_platform.models import Job, StorageRoot

    async with db.sessions.begin() as session:
        job = await session.get(Job, claim.id)
        reserved = job.payload["reservation_bytes"]
        assert reserved > result["media"]["size"]
        roots = {r.kind: r for r in (await session.scalars(select(StorageRoot))).all()}
        free = os.statvfs(original.parent)
        margin = settings.download_free_margin_bytes
        settings.download_free_margin_bytes = free.f_bavail * free.f_frsize - reserved // 2
        try:
            with pytest.raises(DownloadError, match="insufficient_storage"):
                await playable.d.reserve(session, roots["staging"], roots["library"], 0)
        finally:
            settings.download_free_margin_bytes = margin

    # Death after flushed receipt, before job acknowledgement: no conversion on recovery.
    async def forbidden(*args):
        pytest.fail("A completed receipt must recover without conversion")

    monkeypatch.setattr(playback, "convert", forbidden)
    assert await playback.run(db, settings, claim) == result
    assert await queue.finish(claim, result=result)
    status = (await client.get(status_url, headers=auth)).json()
    assert status["state"] == "ready" and len(status["subtitles"]) == 1
    response = await client.get(player["media_url"], headers={**auth, "Range": "bytes=0-99"})
    assert response.status_code == 206 and response.content == output.read_bytes()[:100]
    assert response.headers["content-type"] == "video/mp4"
    vtt = await client.get(status["subtitles"][0]["url"], headers=auth)
    assert (
        vtt.status_code == 200
        and vtt.text.startswith("WEBVTT")
        and "Generated subtitle fixture" in vtt.text
    )
    assert (await client.get(player["media_url"] + "?subtitle=99", headers=auth)).status_code == 404
    # Reuse is transfer/report-specific, while session authorization stays separate.
    second = (
        await client.post(
            "/api/v1/web/playback",
            headers=auth,
            json={"transfer_id": str(playable.transfer.id), "take_over": True},
        )
    ).json()
    assert (await client.get(player["media_url"], headers=auth)).status_code == 404
    async with db.sessions() as session:
        row = await session.get(PlaybackSession, uuid.UUID(second["id"]))
        assert row.preparation_job_id == claim.id
    assert (await client.get(f"/api/v1/web/playback/{second['id']}/status", headers=auth)).json()[
        "state"
    ] == "ready"
    # Stale verification cannot keep serving a prepared version.
    async with db.sessions.begin() as session:
        journal = await session.get(ImportJournal, playable.transfer.id)
        journal.media_report = {**journal.media_report, "selected_audio_index": 1}
    assert (await client.get(second["media_url"], headers=auth)).status_code == 409


async def test_closed_session_cancels_preparation(
    playable, client, db, settings, tmp_path, monkeypatch
):
    player = await begin(playable, client, settings, tmp_path)
    queue, claim = await claim_job(db, settings)
    started, stopped = asyncio.Event(), asyncio.Event()

    async def blocking(*args):
        started.set()
        try:
            await asyncio.sleep(30)
        finally:
            stopped.set()

    monkeypatch.setattr(playback, "convert", blocking)
    task = asyncio.create_task(playback.run(db, settings, claim))
    await asyncio.wait_for(started.wait(), 10)
    await client.delete(f"/api/v1/web/playback/{player['id']}", headers=playable.s.headers)
    with pytest.raises(DownloadError, match="playback_closed"):
        await asyncio.wait_for(task, 5)
    assert stopped.is_set()
    assert await queue.finish(claim, error="playback_closed", retryable=False)


async def test_cache_bounds_links_and_partial_retry(
    playable, client, db, settings, tmp_path, monkeypatch
):
    await begin(playable, client, settings, tmp_path)
    queue, claim = await claim_job(db, settings)
    settings.playback_cache_bytes = 1048576
    with pytest.raises(DownloadError, match="playback_cache_full"):
        await playback.run(db, settings, claim)
    settings.playback_cache_bytes = 1073741824
    partial = settings.state_dir / "playback-cache" / f"{claim.id.hex}.mp4"
    partial.write_bytes(b"interrupted")
    partial.chmod(0o600)
    other = partial.with_suffix(".tmp")
    os.link(partial, other)
    with pytest.raises(DownloadError, match="unsafe_playback_cache"):
        await playback.run(db, settings, claim)
    other.unlink()
    result = await playback.run(db, settings, claim)
    assert result["media"]["size"] > 1000
    # Completed receipt tampering fails closed, never becomes a success on retry.
    with partial.open("r+b") as output:
        output.write(b"corrupt")
    with pytest.raises(DownloadError, match="playback_cache_changed"):
        await playback.run(db, settings, claim)


def test_explicit_audio_and_codec_boundaries():
    report = {
        "container": "mkv",
        "video_codec": "h264",
        "audio_streams": [{"index": 1, "codec": "aac"}, {"index": 2, "codec": "flac"}],
    }
    assert playback.compatibility(report)
    assert playback.compatibility({**report, "selected_audio_index": 2}) is None
    assert playback.compatibility({**report, "selected_audio_index": 3})
    assert playback.compatibility({**report, "selected_audio_index": 2, "video_codec": "hevc"})


async def test_cache_eviction_preserves_active_copies(settings, tmp_path):
    settings.state_dir = tmp_path
    settings.playback_cache_bytes = 1048576
    settings.download_free_margin_bytes = 0
    active, expired, upcoming = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    with playback.cache(settings) as fd:
        for identity in (active, expired):
            path = tmp_path / "playback-cache" / f"{identity.hex}.mp4"
            path.write_bytes(b"x" * 400000)
            path.chmod(0o600)
        await playback.prune_cache(fd, upcoming, 500000, settings, {active})
        assert (tmp_path / "playback-cache" / f"{active.hex}.mp4").exists()
        assert not (tmp_path / "playback-cache" / f"{expired.hex}.mp4").exists()
        with pytest.raises(DownloadError, match="playback_cache_full"):
            await playback.prune_cache(fd, upcoming, 900000, settings, {active})


@pytest.mark.parametrize("media_format", [("mkv", 2, "flac")], indirect=True)
async def test_audio_conversion_and_session_revocation(playable, client, db, settings, tmp_path):
    from media_platform.models import AuthSession

    player = await begin(playable, client, settings, tmp_path)
    queue, claim = await claim_job(db, settings)
    result = await dispatch(claim, settings)
    assert result["audio_index"] == 2 and result["audio_copied"] is False
    assert await queue.finish(claim, result=result)
    output = settings.state_dir / "playback-cache" / f"{claim.id.hex}.mp4"
    info = json.loads(
        subprocess.check_output(
            ["/usr/bin/ffprobe", "-v", "error", "-show_streams", "-of", "json", str(output)],
            timeout=10,
        )
    )
    assert [s["codec_name"] for s in info["streams"]] == ["h264", "aac"]
    # Browser routes require the same still-live login, including extracted subtitles.
    async with db.sessions.begin() as session:
        row = await session.get(PlaybackSession, uuid.UUID(player["id"]))
        login = await session.get(AuthSession, row.auth_session_id)
        from datetime import UTC, datetime

        login.revoked_at = datetime.now(UTC)
    assert (await client.get(player["media_url"], headers=playable.s.headers)).status_code == 401
    assert (
        await client.get(player["media_url"] + "?subtitle=3", headers=playable.s.headers)
    ).status_code == 401
