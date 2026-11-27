"""Explicit operator playback acceptance for the already imported household episode.

Starts a player through the app, never searches for or acquires media. Run as the
service account with the installed wheel/config. Credentials remain private.
"""

import argparse
import asyncio
import hashlib
import json
import subprocess
import time
import urllib.request
import uuid
from pathlib import Path

from aniliberty_live_test import Client
from sqlalchemy import func, select

from media_platform import SCHEMA_REVISION, __version__
from media_platform.config import load_settings
from media_platform.db import Database
from media_platform.models import ImportJournal, Job, LibraryAsset, PlaybackSession, Transfer


async def snapshot(player=None):
    settings = load_settings()
    db = Database(settings)
    try:
        async with db.sessions() as session:
            assert await session.scalar(select(func.count()).select_from(Transfer)) == 1
            transfer = await session.scalar(select(Transfer).where(Transfer.state == "completed"))
            assert transfer is not None
            asset = await session.get(LibraryAsset, transfer.asset_id)
            journal = await session.get(ImportJournal, transfer.id)
            assert asset and journal and asset.integrity_state == "healthy"
            original = settings.download_library_dir / asset.relative_name
            result = {
                "transfer": str(transfer.id),
                "original": original,
                "sha256": asset.sha256,
                "audio_index": journal.media_report["selected_audio_index"],
            }
            if player:
                row = await session.get(PlaybackSession, uuid.UUID(player))
                job = await session.get(Job, row.preparation_job_id)
                assert job and job.state == "succeeded" and job.result
                result["prepared"] = (
                    settings.state_dir
                    / "playback-cache"
                    / f"{job.id.hex}.{job.result['media']['suffix']}"
                )
                result["audio_copied"] = job.result["audio_copied"]
            return result
    finally:
        await db.close()


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def audio_packets(path, index):
    output = subprocess.check_output(
        [
            "/usr/bin/ffprobe",
            "-v",
            "error",
            "-select_streams",
            str(index),
            "-show_packets",
            "-show_data_hash",
            "sha256",
            "-show_entries",
            "packet=data_hash",
            "-of",
            "json",
            str(path),
        ],
        timeout=120,
    )
    values = [p["data_hash"] for p in json.loads(output)["packets"]]
    assert values
    return hashlib.sha256(json.dumps(values).encode()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    before = asyncio.run(snapshot())
    assert digest(before["original"]) == before["sha256"]
    client = Client(
        json.loads(Path("/var/lib/media-platform/live-test/credentials.json").read_text())
    )
    player = None
    began = time.monotonic()
    try:
        player = client.call(
            "POST",
            "/web/playback",
            {"transfer_id": before["transfer"], "device_name": "Operator playback acceptance"},
        )
        while True:
            status = client.call("GET", f"/web/playback/{player['id']}/status")
            if status["state"] == "ready":
                break
            assert status["state"] in {"queued", "running"}, "Playback preparation failed"
            assert time.monotonic() - began < load_settings().playback_prepare_seconds + 60
            time.sleep(1)
        after = asyncio.run(snapshot(player["id"]))
        request = urllib.request.Request(
            "http://127.0.0.1:8765" + player["media_url"],
            headers={"Authorization": "Bearer " + client.token, "Range": "bytes=0-4095"},
        )
        with urllib.request.urlopen(request, timeout=15) as response:
            assert response.status == 206 and response.headers["Content-Type"] == "video/mp4"
            with after["prepared"].open("rb") as source:
                assert response.read() == source.read(4096)
        subprocess.run(
            [
                "/usr/bin/ffmpeg",
                "-v",
                "error",
                "-nostdin",
                "-i",
                str(after["prepared"]),
                "-t",
                "3",
                "-map",
                "0:v",
                "-map",
                "0:a",
                "-threads",
                "2",
                "-f",
                "null",
                "-",
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=45,
        )
        assert after["audio_copied"]
        assert audio_packets(before["original"], before["audio_index"]) == audio_packets(
            after["prepared"], 1
        )
        assert digest(before["original"]) == before["sha256"]
        report = {
            "status": "passed",
            "application": __version__,
            "schema": SCHEMA_REVISION,
            "environment": "MediaPlatform-Dev WSL; installed native API and worker",
            "existing_household_episode_only": True,
            "new_downloads": 0,
            "source_file_unchanged": True,
            "selected_audio_packets_identical": True,
            "prepared_mp4_range_response": 206,
            "prepared_video_audio_decode_seconds": 3,
            "subtitle_tracks": len(status["subtitles"]),
            "elapsed_seconds": round(time.monotonic() - began, 2),
            "independent_speech_recognition": False,
        }
        args.output.write_text(json.dumps(report, indent=2) + "\n")
        print(json.dumps(report))
    finally:
        if player:
            client.call("DELETE", f"/web/playback/{player['id']}")
        client.call("POST", "/auth/logout")


if __name__ == "__main__":
    main()
