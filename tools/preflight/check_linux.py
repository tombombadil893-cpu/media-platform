"""Exercise native dependencies using generated media and an isolated PostgreSQL cluster.

Run as an unprivileged user on a Linux filesystem. No external provider or peer is contacted.
Generated fixtures and database files remain under the reported run directory for inspection.
"""

import argparse
import asyncio
import datetime as dt
import hashlib
import importlib.metadata
import json
import os
import platform
import shlex
import subprocess
import tempfile
from pathlib import Path


def run(*args, timeout=60):
    return subprocess.run(
        args, check=True, capture_output=True, text=True, timeout=timeout
    ).stdout.strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workdir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if platform.system() != "Linux" or os.geteuid() == 0:
        parser.error("Run on Linux as an unprivileged user")
    base = args.workdir.resolve()
    base.mkdir(parents=True, exist_ok=True)
    if run("findmnt", "-no", "FSTYPE", "-T", str(base)) != "ext4":
        parser.error(
            "This WSL preflight requires ext4; do not use /mnt/c for runtime state"
        )
    work = Path(tempfile.mkdtemp(prefix="run-", dir=base))
    report = {
        "observed_at_utc": dt.datetime.now(dt.UTC).isoformat(),
        "workdir": str(work),
        "python": platform.python_version(),
        "kernel": platform.release(),
        "os_release": platform.freedesktop_os_release(),
        "checks": {},
    }
    checks = report["checks"]
    pg_ctl = None
    pg_started = False
    try:
        report["packages"] = {
            name: importlib.metadata.version(name)
            for name in (
                "fastapi",
                "uvicorn",
                "pydantic",
                "pydantic-settings",
                "SQLAlchemy",
                "alembic",
                "psycopg",
                "httpx",
                "typer",
                "pytest",
                "ruff",
                "mypy",
            )
        }
        import httpx
        import libtorrent as lt
        import psycopg
        from fastapi import FastAPI
        from pydantic import BaseModel
        from sqlalchemy import text
        from sqlalchemy.engine import URL
        from sqlalchemy.ext.asyncio import create_async_engine

        class Result(BaseModel):
            ready: bool

        app = FastAPI()
        app.get("/preflight", response_model=Result)(lambda: Result(ready=True))

        async def check_api():
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://preflight.invalid",
            ) as client:
                response = await client.get("/preflight")
                if response.status_code != 200 or response.json() != {"ready": True}:
                    raise RuntimeError(
                        "FastAPI/Pydantic/HTTPX compatibility check failed"
                    )

        asyncio.run(check_api())
        checks["api_library_compatibility"] = "passed; in-process only, no listener"

        # Original test pattern and tones. Language tags are deliberately synthetic.
        subtitle = work / "fixture.srt"
        subtitle.write_text(
            "1\n00:00:00,000 --> 00:00:02,000\nOriginal synthetic test subtitle.\n",
            encoding="utf-8",
        )
        media = work / "synthetic.mkv"
        run(
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-n",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=320x180:rate=24:duration=3",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=3",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=660:duration=3",
            "-i",
            str(subtitle),
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-map",
            "2:a",
            "-map",
            "3:s",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-crf",
            "30",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-c:s",
            "srt",
            "-metadata:s:a:0",
            "language=rus",
            "-metadata:s:a:1",
            "language=eng",
            "-metadata:s:s:0",
            "language=rus",
            str(media),
        )
        probe = json.loads(
            run(
                "ffprobe",
                "-v",
                "error",
                "-show_streams",
                "-show_format",
                "-of",
                "json",
                str(media),
            )
        )
        streams = probe["streams"]
        audio = [s for s in streams if s["codec_type"] == "audio"]
        if [s.get("tags", {}).get("language") for s in audio] != ["rus", "eng"]:
            raise RuntimeError("Audio metadata did not survive fixture generation")
        if not any(s["codec_type"] == "subtitle" for s in streams):
            raise RuntimeError("Subtitle stream missing")
        run(
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-xerror",
            "-i",
            str(media),
            "-map",
            "0:v",
            "-map",
            "0:a",
            "-f",
            "null",
            "-",
        )
        checks["media_generation_probe_decode"] = "passed"
        report["fixture"] = {
            "filename": media.name,
            "sha256": hashlib.sha256(media.read_bytes()).hexdigest(),
            "bytes": media.stat().st_size,
            "duration": probe["format"]["duration"],
            "streams": [
                {
                    "type": s["codec_type"],
                    "codec": s["codec_name"],
                    "language": s.get("tags", {}).get("language"),
                }
                for s in streams
            ],
            "rights": "Generated original pattern, tones and subtitle; no third-party media",
            "limitation": "Tone tracks are not speech; tags do not prove DUB identity or language",
        }

        storage = lt.file_storage()
        lt.add_files(storage, str(media))
        creator = lt.create_torrent(storage)
        creator.set_priv(True)
        lt.set_piece_hashes(creator, str(work))
        torrent = work / "synthetic.torrent"
        torrent.write_bytes(lt.bencode(creator.generate()))
        info = lt.torrent_info(str(torrent))
        if info.total_size() != media.stat().st_size:
            raise RuntimeError("Torrent metadata size mismatch")
        report["libtorrent"] = lt.__version__
        checks["torrent_metadata"] = (
            "passed; private fixture, no trackers, no session or peers"
        )

        pg_bins = sorted(
            Path("/usr/lib/postgresql").glob("*/bin/pg_ctl"),
            key=lambda p: int(p.parts[-3]),
        )
        if not pg_bins:
            raise RuntimeError("PostgreSQL server binaries unavailable")
        pg_ctl = pg_bins[-1]
        pgdata = work / "pgdata"
        socket = work / "socket"
        socket.mkdir(mode=0o700)
        run(
            str(pg_ctl.with_name("initdb")),
            "-D",
            str(pgdata),
            "--auth-local=peer",
            "--auth-host=reject",
            "--no-locale",
            "-E",
            "UTF8",
        )
        options = shlex.join(
            ["-c", "listen_addresses=", "-c", f"unix_socket_directories={socket}"]
        )
        run(
            str(pg_ctl),
            "-D",
            str(pgdata),
            "-l",
            str(work / "postgres.log"),
            "-o",
            options,
            "-w",
            "start",
        )
        pg_started = True
        with psycopg.connect(
            host=str(socket), dbname="postgres", autocommit=True
        ) as connection:
            report["postgresql"] = connection.execute("SELECT version()").fetchone()[0]
            connection.execute("CREATE TABLE preflight_jobs (id integer PRIMARY KEY)")
            connection.execute("INSERT INTO preflight_jobs VALUES (1), (2)")
        with (
            psycopg.connect(host=str(socket), dbname="postgres") as first,
            psycopg.connect(host=str(socket), dbname="postgres") as second,
        ):
            first.execute("SET statement_timeout = '5s'")
            second.execute("SET statement_timeout = '5s'")
            one = first.execute(
                "SELECT id FROM preflight_jobs ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED"
            ).fetchone()[0]
            two = second.execute(
                "SELECT id FROM preflight_jobs ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED"
            ).fetchone()[0]
            if (one, two) != (1, 2):
                raise RuntimeError("Independent job claims failed")
            first.rollback()
            second.rollback()
        checks["postgresql_locking"] = (
            "passed; independent connections claim distinct rows"
        )

        async def check_async():
            engine = create_async_engine(
                URL.create(
                    "postgresql+psycopg",
                    database="postgres",
                    query={"host": str(socket)},
                )
            )
            try:
                async with engine.connect() as connection:
                    if (await connection.execute(text("SELECT 1"))).scalar_one() != 1:
                        raise RuntimeError("Async SQLAlchemy query failed")
            finally:
                await engine.dispose()

        asyncio.run(check_async())
        checks["sqlalchemy_async_psycopg"] = "passed"
        report["ffmpeg"] = run("ffmpeg", "-version").splitlines()[0]
        report["systemd_pid1"] = run("ps", "-p", "1", "-o", "comm=")
        report["status"] = "passed"
    except Exception as exc:  # noqa: BLE001 - report dependency failures and exit nonzero
        report.update(status="failed", error=f"{type(exc).__name__}: {exc}")
        if isinstance(exc, subprocess.CalledProcessError):
            report["stderr"] = exc.stderr[-4000:]
    finally:
        if pg_started:
            try:
                run(str(pg_ctl), "-D", str(work / "pgdata"), "-m", "fast", "-w", "stop")
                checks["temporary_database_shutdown"] = "passed"
            except (OSError, subprocess.SubprocessError) as exc:
                report.update(status="failed", shutdown_error=str(exc))
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
