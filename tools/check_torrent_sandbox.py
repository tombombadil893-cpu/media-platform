"""Native sandbox regression with original bytes, no trackers, peers or media downloads."""

import argparse
import base64
import hashlib
import json
import os
import subprocess
import tempfile
import time
import uuid
from pathlib import Path


def child(expected):
    from media_platform.config import Settings
    from media_platform.models import TorrentTask
    from media_platform.storage import DownloadError
    from media_platform.torrent_engine import Engine
    from media_platform.torrent_meta import encode, parse

    original = b"original sandbox fixture" * 1024
    info = {
        b"name": b"original.bin",
        b"length": len(original),
        b"piece length": 65536,
        b"pieces": hashlib.sha1(original).digest(),
    }
    meta = parse(base64.b64encode(encode({b"info": info})).decode())
    task = TorrentTask(
        transfer_id=uuid.uuid4(), info_hash=meta.info_hash, file_index=0, file_count=1
    )
    os.umask(0o077)
    with tempfile.TemporaryDirectory(prefix="media-sandbox-check-") as temporary:
        fd = os.open(temporary, os.O_DIRECTORY | os.O_RDONLY)
        engine = Engine(fd, task, meta, Settings(torrent_enabled=True))
        engine.start()
        observed = "timeout"
        try:
            end = time.monotonic() + 8
            while time.monotonic() < end:
                try:
                    engine.snapshot()
                except DownloadError as error:
                    observed = error.code
                    break
                if engine.ready.is_set():
                    # Give a fatal session alert priority over a simultaneous file check.
                    time.sleep(0.2)
                    engine.snapshot()
                    observed = "ready"
                    break
                time.sleep(0.05)
        except DownloadError as error:
            observed = error.code
        finally:
            engine.close()
            os.close(fd)
        assert observed == expected, observed
        print(
            json.dumps(
                {
                    "observed": observed,
                    "network_activated": engine.activate.is_set(),
                    "media_bytes_received": 0,
                }
            )
        )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--child")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.child:
        child(args.child)
        return
    assert os.geteuid() == 0 and args.output
    result = []
    for allowed, expected in [(False, "torrent_network_initialization_failed"), (True, "ready")]:
        families = "AF_UNIX AF_INET AF_INET6" + (" AF_NETLINK" if allowed else "")
        process = subprocess.run(
            [
                "systemd-run",
                "--quiet",
                "--wait",
                "--pipe",
                "--collect",
                "-p",
                "User=media-platform",
                "-p",
                "NoNewPrivileges=yes",
                "-p",
                "RestrictAddressFamilies=" + families,
                "/opt/media-platform/current/venv/bin/python",
                str(Path(__file__).resolve()),
                "--child",
                expected,
            ],
            text=True,
            capture_output=True,
            timeout=30,
            check=True,
        )
        result.append({"address_families": families, **json.loads(process.stdout)})
    report = {"status": "passed", "checks": result, "generated_fixture_only": True}
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
