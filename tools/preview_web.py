"""Disposable browser acceptance server. Never loads household configuration.

Run as media-dev in MediaPlatform-Dev after building the frontend. Ctrl+C cleans
up its own API, worker, fixture server and isolated PostgreSQL cluster.
"""

import argparse
import hashlib
import json
import os
import signal
import sys
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from acceptance_platform import Acceptance, Fixture, require, wait_for

from media_platform.config import Settings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8770)
    parser.add_argument("--receipt", type=Path, required=True)
    parser.add_argument(
        "--playback-fixture",
        action="store_true",
        help="Exercise MKV preparation and text subtitles",
    )
    args = parser.parse_args()
    if sys.platform != "linux" or os.getuid() == 0:
        raise SystemExit("Run unprivileged in MediaPlatform-Dev")
    for key in list(os.environ):
        if key.startswith("MEDIA_") or key == "CREDENTIALS_DIRECTORY":
            del os.environ[key]
    os.umask(0o077)
    base = Path.home() / "media-platform-web-preview"
    base.mkdir(mode=0o700, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="run-", dir=base))
    report = {}
    acceptance = Acceptance(work, report)

    def stop(signum, frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    try:
        acceptance.prepare()
        acceptance.stop(acceptance.api)
        acceptance.fixture.close()
        # Same generated frames/tone, remuxed into a browser-compatible fixture.
        mp4 = work / "generated.mp4"
        acceptance.run(
            "/usr/bin/ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-i",
            str(work / "original.mkv"),
            "-c",
            "copy",
            "-movflags",
            "+faststart",
            str(mp4),
        )
        media = mp4.read_bytes()
        if args.playback_fixture:
            subtitles = work / "generated.srt"
            subtitles.write_text(
                "1\n00:00:00,000 --> 00:00:03,800\nGenerated playback fixture\n", encoding="utf-8"
            )
            mkv = work / "browser-fixture.mkv"
            acceptance.run(
                "/usr/bin/ffmpeg",
                "-v",
                "error",
                "-nostdin",
                "-i",
                str(work / "original.mkv"),
                "-i",
                str(subtitles),
                "-map",
                "0:v",
                "-map",
                "0:a",
                "-map",
                "1:s",
                "-c",
                "copy",
                "-metadata:s:s:0",
                "language=eng",
                str(mkv),
            )
            media = mkv.read_bytes()
        acceptance.fixture = Fixture(media)
        acceptance.sha = hashlib.sha256(media).hexdigest()
        acceptance.api_port = args.port
        acceptance.values.update(
            api_port=args.port,
            download_origins=[acceptance.fixture.origin],
            provider_origins=[acceptance.fixture.origin],
        )
        acceptance.settings = Settings(**acceptance.values)
        acceptance.settings.state_dir.mkdir(mode=0o700, exist_ok=True)
        acceptance.write_config(acceptance.config, acceptance.values)
        acceptance.api = acceptance.start("serve")
        acceptance.admin = acceptance.client()
        acceptance.admin.login("acceptance-admin", acceptance.password)
        acceptance.configure()
        a = acceptance.admin
        profile = a.call("GET", "/profiles/" + acceptance.first)
        a.call(
            "PUT",
            "/profiles/" + acceptance.first,
            {
                "name": "Website acceptance fixture",
                "anime_audio_language": "ru",
                "audio_language": "en",
                "subtitle_language": "en",
                "version": profile["version"],
            },
        )
        acceptance.release.update(
            container="mkv" if args.playback_fixture else "mp4",
            availability="available",
            url=acceptance.fixture.origin + "/media?secret=" + acceptance.secret,
            url_expires_at=(datetime.now(UTC) + timedelta(hours=1)).isoformat(),
        )
        acceptance.fixture.body["releases"] = [acceptance.release]
        acceptance.fixture.etag = '"browser-playable"'

        def completed():
            values = a.call("GET", "/downloads/profiles/" + acceptance.first)
            return next((item for item in values if item["state"] == "completed"), None)

        transfer = wait_for("generated playable import", completed, 150)
        player = a.call("POST", "/web/playback", {"transfer_id": transfer["id"]})
        progress = a.call(
            "PATCH",
            "/web/playback/" + player["id"],
            {"version": 1, "position_ms": 1000, "state": "paused"},
        )
        a.call(
            "PATCH",
            "/web/playback/" + player["id"],
            {"version": progress["version"], "position_ms": 1000, "state": "closed"},
        )
        names = [
            "The Quiet Observatory",
            "Letters from the Coast",
            "A Garden after Midnight",
            "The Last Paper Crane",
            "Summer on the Moon",
            "Between Two Stations",
            "The Amber Atlas",
            "A Room for Tomorrow",
            "The Cloud Collector",
            "Lanterns in the Snow",
            "A Small Kind of Magic",
        ]
        for index, name in enumerate(names):
            title = a.call(
                "POST",
                "/catalogue/titles",
                {"name": name, "kind": "anime", "format": "series", "year": 2026 - index % 5},
            )
            if index % 3 == 0:
                a.call(
                    "PUT",
                    f"/web/profiles/{acceptance.first}/titles/{title['id']}/preference",
                    {"version": 0, "saved": True, "watched": index == 3},
                )
        for kind, name in [
            ("movie", "Original fixture: The Lighthouse Letter"),
            ("tv", "Original fixture: A Quiet Town"),
        ]:
            a.call(
                "POST",
                "/catalogue/titles",
                {
                    "name": name,
                    "kind": kind,
                    "format": "movie" if kind == "movie" else "series",
                    "year": 2026,
                },
            )
        args.receipt.parent.mkdir(parents=True, exist_ok=True)
        args.receipt.write_text(
            json.dumps(
                {
                    "url": f"http://127.0.0.1:{args.port}",
                    "username": "acceptance-admin",
                    "password": acceptance.password,
                    "profile_id": acceptance.first,
                    "work": str(work),
                    "config": str(acceptance.config),
                    "fixture_only": True,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        require(acceptance.client().ready(), "preview ready")
        print(
            json.dumps(
                {
                    "ready": True,
                    "url": f"http://127.0.0.1:{args.port}",
                    "fixture_only": True,
                    "private_receipt": str(args.receipt),
                }
            ),
            flush=True,
        )
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        acceptance.close()


if __name__ == "__main__":
    main()
