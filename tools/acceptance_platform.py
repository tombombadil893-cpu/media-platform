"""Installed-wheel acceptance through real HTTP and independent worker processes.

Run unprivileged in MediaPlatform-Dev. All fixtures, credentials, logs and databases
stay in a new private Linux directory. No household configuration is loaded.
"""

import argparse
import asyncio
import contextlib
import hashlib
import json
import os
import secrets
import shlex
import signal
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import psycopg
from pydantic import SecretStr

from media_platform import SCHEMA_REVISION, __version__
from media_platform.backup import PG, create, restore_database, validate
from media_platform.config import Settings
from media_platform.db import Database
from media_platform.downloads import Downloads
from media_platform.migrate import upgrade
from media_platform.schemas import UserCreate
from media_platform.security import Security

REASON = "Original generated acceptance fixture; no external acquisition or speech claim"


def require(condition, label):
    if not condition:
        raise AssertionError(label)


def wait_for(label, operation, timeout=180):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = operation()
        if value:
            return value
        time.sleep(1)
    raise AssertionError("Timed out: " + label)


def port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class Fixture:
    def __init__(self, media):
        self.media = media
        self.body = {}
        self.etag = '"announced"'
        self.status = 200
        self.feed_requests = []
        self.ranges = []
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                if self.path.startswith("/feed?"):
                    status = fixture.status
                    if status == 200 and self.headers.get("If-None-Match") == fixture.etag:
                        status = 304
                    fixture.feed_requests.append((time.monotonic(), status))
                    body = json.dumps(fixture.body).encode() if status == 200 else b""
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("ETag", fixture.etag)
                    self.send_header("Retry-After", "1")
                    self.end_headers()
                    with contextlib.suppress(OSError):
                        self.wfile.write(body)
                    return
                if not self.path.startswith("/media?"):
                    self.send_error(404)
                    return
                start = int(self.headers["Range"][6:-1]) if "Range" in self.headers else 0
                fixture.ranges.append((start, self.headers.get("If-Range")))
                self.send_response(206 if start else 200)
                self.send_header("Content-Length", str(len(media) - start))
                self.send_header("ETag", '"owned-original"')
                if start:
                    self.send_header(
                        "Content-Range", f"bytes {start}-{len(media) - 1}/{len(media)}"
                    )
                self.end_headers()
                with contextlib.suppress(OSError):
                    for offset in range(start, len(media), 65536):
                        self.wfile.write(media[offset : offset + 65536])
                        self.wfile.flush()
                        time.sleep(0.15)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.origin = f"http://127.0.0.1:{self.server.server_port}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


class Client:
    def __init__(self, api_port):
        self.origin = f"http://127.0.0.1:{api_port}"
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self.token = None
        self.responses = []

    def request(self, method, path, data=None, headers=None):
        request = urllib.request.Request(
            self.origin + path,
            method=method,
            data=json.dumps(data).encode() if data is not None else None,
            headers={"Content-Type": "application/json", **(headers or {})},
        )
        try:
            response = self.opener.open(request, timeout=15)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            return response.status, response.read(2097152).decode()

    def ready(self):
        try:
            return self.request("GET", "/health/ready")[0] == 200
        except OSError:
            return False

    def call(self, method, path, data=None, expected=None):
        headers = {"Authorization": "Bearer " + self.token} if self.token else {}
        status, body = self.request(method, "/api/v1" + path, data, headers)
        self.responses.append(body)
        require(
            status in (expected or range(200, 300)),
            f"API {method} {path}: HTTP {status}",
        )
        return json.loads(body) if body else None

    def login(self, username, password):
        self.token = self.call("POST", "/auth/login", {"username": username, "password": password})[
            "access_token"
        ]


async def bootstrap(settings, password):
    db = Database(settings)
    try:
        await Security(db, settings).create_user(
            UserCreate(username="acceptance-admin", password=SecretStr(password), role="admin"),
            bootstrap=True,
        )
        await Downloads(db, settings).init_storage()
    finally:
        await db.close()


class Acceptance:
    def __init__(self, work, report):
        self.work, self.report = work, report
        self.processes, self.handles, self.clients = [], [], []
        self.fixture = None
        self.pg_started = False
        self.socket = work / "socket"
        self.socket.mkdir(mode=0o700)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("MEDIA_")}
        self.env.pop("CREDENTIALS_DIRECTORY", None)
        self.binary = Path(sys.executable).parent / "media-platform"
        self.api_port = port()

    def run(self, *command):
        return subprocess.run(command, check=True, capture_output=True, timeout=120, cwd=self.work)

    def start(self, kind, config=None):
        handle = (self.work / f"{kind}-{len(self.processes)}.log").open("wb")
        self.handles.append(handle)
        env = self.env | {"MEDIA_CONFIG": str(config or self.config)}
        process = subprocess.Popen(
            [str(self.binary), kind],
            env=env,
            cwd=self.work,
            stdout=handle,
            stderr=handle,
            start_new_session=True,
        )
        self.processes.append(process)
        return process

    def stop(self, process):
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=10)

    def rows(self, query, params=(), dbname="acceptance"):
        with psycopg.connect(host=str(self.socket), dbname=dbname) as conn:
            return conn.execute(query, params).fetchall()

    def counts(self):
        return {
            table: self.rows(f"SELECT count(*) FROM {table}")[0][0]
            for table in ("transfers", "library_assets", "notifications")
        }

    def client(self, api_port=None):
        client = Client(api_port or self.api_port)
        self.clients.append(client)
        wait_for("HTTP readiness", client.ready, 45)
        return client

    def prepare(self):
        self.run(
            str(PG / "initdb"),
            "-D",
            str(self.work / "pgdata"),
            "--auth-local=peer",
            "--auth-host=reject",
            "--no-locale",
            "-E",
            "UTF8",
        )
        options = shlex.join(
            ["-c", "listen_addresses=", "-c", f"unix_socket_directories={self.socket}"]
        )
        self.run(
            str(PG / "pg_ctl"),
            "-D",
            str(self.work / "pgdata"),
            "-l",
            str(self.work / "postgres.log"),
            "-o",
            options,
            "-w",
            "start",
        )
        self.pg_started = True
        with psycopg.connect(host=str(self.socket), dbname="postgres", autocommit=True) as conn:
            conn.execute("CREATE DATABASE acceptance")
            conn.execute("CREATE DATABASE acceptance_restored")
        media_path = self.work / "original.mkv"
        self.run(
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
            str(media_path),
        )
        media = media_path.read_bytes()
        probe = json.loads(
            self.run(
                "/usr/bin/ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v",
                "-show_entries",
                "stream=codec_name,height,color_transfer",
                "-of",
                "json",
                str(media_path),
            ).stdout
        )["streams"][0]
        require(
            probe == {"codec_name": "h264", "height": 1080, "color_transfer": "bt709"},
            "generated video matches fixture's declared properties",
        )
        require(len(media) > 5 * 1024 * 1024, "fixture must span multiple durable checkpoints")
        self.sha = hashlib.sha256(media).hexdigest()
        self.fixture = Fixture(media)
        self.secret = secrets.token_hex(24)
        self.values = {
            "database_url": f"postgresql+psycopg:///acceptance?host={self.socket}",
            "api_port": self.api_port,
            "state_dir": str(self.work / "state"),
            "download_staging_dir": str(self.work / "staging"),
            "download_library_dir": str(self.work / "library"),
            "download_free_margin_bytes": 0,
            "download_origins": [self.fixture.origin],
            "download_allow_loopback_http": True,
            "provider_origins": [self.fixture.origin],
            "provider_allow_loopback_http": True,
            "worker_lease_seconds": 15,
            "worker_poll_seconds": 0.25,
            "provider_timeout_seconds": 3,
            "download_verify_timeout": 60,
            "download_attempt_timeout": 180,
        }
        self.settings = Settings(**self.values)
        self.config = self.work / "config.toml"
        self.write_config(self.config, self.values)
        upgrade(self.settings)
        self.password = secrets.token_urlsafe(32)
        asyncio.run(bootstrap(self.settings, self.password))
        self.api = self.start("serve")
        self.admin = self.client()
        self.admin.login("acceptance-admin", self.password)

    @staticmethod
    def write_config(path, values):
        path.write_text("\n".join(f"{k} = {json.dumps(v)}" for k, v in values.items()) + "\n")
        path.chmod(0o600)

    def configure(self):
        a, f = self.admin, self.fixture
        now = datetime.now(UTC)
        a.call("POST", "/users", {"username": "acceptance-member", "password": self.password})
        self.member = self.client()
        self.member.login("acceptance-member", self.password)
        self.first = a.call("POST", "/profiles", {"name": "Any Russian voice fixture"})["id"]
        self.second = self.member.call("POST", "/profiles", {"name": "Strict preferred fixture"})[
            "id"
        ]
        title = a.call(
            "POST",
            "/catalogue/titles",
            {"name": "Original acceptance lighthouse", "kind": "anime", "format": "series"},
        )["id"]
        part = a.call(
            "POST",
            f"/catalogue/titles/{title}/parts",
            {"kind": "season", "season": 1, "name": "Original fixture season"},
        )["id"]
        self.episode = a.call("POST", f"/catalogue/parts/{part}/episodes", {"number": 1})["id"]
        observation = {
            "provider": "owned-acceptance",
            "source_id": "original-lighthouse",
            "observed_at": now.isoformat(),
            "titles": [{"text": "Original acceptance lighthouse", "language": "en"}],
            "kind": "anime",
            "format": "series",
            "part": {"kind": "season", "season": 1},
            "episodes": [
                {
                    "source_episode_id": "episode-1",
                    "number": "1",
                    "kind": "regular",
                    "numbering": "local",
                }
            ],
        }
        source = a.call("POST", "/catalogue/observations", observation)["record_id"]
        a.call(
            "PUT",
            f"/catalogue/sources/{source}/mapping",
            {
                "state": "confirmed",
                "title_id": title,
                "part_id": part,
                "observation_revision": 1,
                "reason": REASON,
            },
        )
        a.call(
            "PUT",
            f"/catalogue/sources/{source}/episodes/episode-1/mapping",
            {
                "episode_id": self.episode,
                "observation_revision": 1,
                "mapping_version": 1,
                "reason": REASON,
            },
        )
        group = a.call("POST", "/planning/dub-groups", {"name": "Unavailable fixture voices"})["id"]
        a.call("PUT", "/planning/sources/owned-acceptance", {"allow_http": True, "reason": REASON})
        a.call(
            "PUT",
            f"/planning/profiles/{self.first}/policies/anime",
            {"rules": {"audio_mode": "any_voice", "automatic_enabled": True}},
        )
        self.member.call(
            "PUT",
            f"/planning/profiles/{self.second}/policies/anime",
            {
                "rules": {
                    "audio_mode": "preferred_only",
                    "preferred_group_id": group,
                    "automatic_enabled": True,
                }
            },
        )
        self.release = {
            "source_episode_id": "episode-1",
            "release_id": "original-1080",
            "observed_at": now.isoformat(),
            "valid_until": (now + timedelta(hours=2)).isoformat(),
            "availability": "announced",
            "protocol": "http",
            "content_sha256": self.sha,
            "container": "mkv",
            "size_bytes": len(f.media),
            "resolution": 1080,
            "video_codec": "h264",
            "hdr": "sdr",
            "quality_evidence": "trusted_metadata",
            "audio": [
                {
                    "track_id": "generated-tone",
                    "stream_index": 1,
                    "language": "rus",
                    "language_evidence": "trusted_metadata",
                    "kind": "multi_voice",
                    "kind_evidence": "trusted_metadata",
                    "codec": "aac",
                    "codec_evidence": "file_probe",
                }
            ],
        }
        f.body = {"schema_version": 1, "observation": observation, "releases": [self.release]}
        feed = a.call(
            "PUT",
            "/tracking/feeds",
            {
                "record_id": source,
                "endpoint": f.origin + "/feed?secret=" + self.secret,
                "interval_seconds": 60,
                "permission_basis": "owned",
                "permission_reason": REASON,
                "reviewed_at": now.isoformat(),
                "permission_expires_at": (now + timedelta(days=1)).isoformat(),
                "trust_release_metadata": True,
            },
        )
        self.feed = feed["id"]
        self.watch = a.call(
            "PUT",
            f"/tracking/profiles/{self.first}/watches",
            {"feed_id": self.feed, "title_id": title, "automatic": True},
        )["id"]
        self.strict_watch = self.member.call(
            "PUT",
            f"/tracking/profiles/{self.second}/watches",
            {"feed_id": self.feed, "title_id": title, "automatic": True},
        )["id"]
        self.worker = self.start("worker")

    def episode_state(self, client, watch):
        rows = client.call("GET", f"/tracking/watches/{watch}/status")["episodes"]
        return rows[0] if rows else {}

    def transfers(self):
        return self.admin.call("GET", f"/downloads/profiles/{self.first}")

    def workflow(self):
        f, a = self.fixture, self.admin
        wait_for(
            "announced episode",
            lambda: self.episode_state(a, self.watch).get("status") == "announced",
        )
        require(self.counts()["transfers"] == 0, "announcement must not start a transfer")
        self.report["announcement_does_not_download"] = True
        self.release = self.release | {
            "availability": "available",
            "observed_at": datetime.now(UTC).isoformat(),
            "url": f.origin + "/media?secret=" + self.secret,
            "url_expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
        }
        f.body = f.body | {"releases": [self.release]}
        f.etag = '"available"'

        def partial():
            rows = self.transfers()
            return (
                rows[0]
                if rows and 0 < rows[0]["bytes_downloaded"] < rows[0]["size_bytes"]
                else None
            )

        transfer = wait_for("durable download checkpoint", partial)
        self.transfer = transfer["id"]
        children = [
            int(x)
            for x in Path(f"/proc/{self.worker.pid}/task/{self.worker.pid}/children")
            .read_text()
            .split()
        ]
        require(children, "download child exists before parent crash")
        self.worker.kill()  # Parent only: exercise the child's parent-death protection.
        self.worker.wait(timeout=10)

        def dead(pid):
            try:
                return Path(f"/proc/{pid}/stat").read_text().split(") ", 1)[1].startswith("Z")
            except FileNotFoundError:
                return True

        wait_for(
            "children stop after worker SIGKILL", lambda: all(dead(pid) for pid in children), 10
        )
        self.worker = self.start("worker")

        def completed():
            row = a.call("GET", f"/downloads/{self.transfer}")
            require(
                row["state"] not in {"failed", "cancelled"},
                "transfer unexpectedly stopped: " + str(row["error_code"]),
            )
            return row["state"] == "completed"

        wait_for("resumed verified import", completed)
        wait_for(
            "downloaded tracking state",
            lambda: self.episode_state(a, self.watch).get("status") == "downloaded",
        )
        attempts = a.call("GET", f"/jobs/{transfer['job_id']}/attempts")
        outcomes = [row["outcome"] for row in attempts]
        require(
            outcomes == ["expired", "succeeded"], "expired attempt followed by successful recovery"
        )
        require(
            any(offset > 0 and etag == '"owned-original"' for offset, etag in f.ranges),
            "actual HTTP Range resume",
        )
        asset = a.call("GET", f"/downloads/{self.transfer}/asset")
        self.asset_path = Path(self.settings.download_library_dir) / asset["relative_name"]
        require(
            hashlib.sha256(self.asset_path.read_bytes()).hexdigest() == self.sha,
            "imported file hash",
        )
        require(asset["integrity_state"] == "healthy", "verified import health")
        require(asset["media_report"]["decode_checked"], "complete FFmpeg decode receipt")
        self.report["download_recovery"] = {
            "parent_sigkill": True,
            "children_stopped": True,
            "checkpoint_bytes": transfer["bytes_downloaded"],
            "attempt_outcomes": outcomes,
            "range_resume": True,
            "complete_decode_checked": True,
            "size_bytes": asset["size_bytes"],
            "sha256": self.sha,
            "generated_tones_are_not_speech_evidence": True,
        }
        strict = self.episode_state(self.member, self.strict_watch)
        require(
            strict.get("available") and not strict.get("eligible"),
            "strict DUB profile refuses unavailable group",
        )
        require(
            self.member.call("GET", f"/downloads/profiles/{self.second}") == [],
            "strict profile has no downloads",
        )
        for path in (
            f"/downloads/{self.transfer}",
            f"/downloads/{self.transfer}/asset",
            f"/tracking/watches/{self.watch}/status",
            f"/tracking/profiles/{self.first}/notifications",
            f"/planning/profiles/{self.first}/policies/anime",
        ):
            self.member.call("GET", path, expected={403, 404})
        require(
            [p["id"] for p in self.member.call("GET", "/profiles")] == [self.second],
            "profile listing isolation",
        )
        notifications = a.call("GET", f"/tracking/profiles/{self.first}/notifications")
        require(notifications, "durable notifications delivered")
        a.call("POST", f"/tracking/notifications/{notifications[0]['id']}/read")
        self.member.call(
            "POST", f"/tracking/notifications/{notifications[0]['id']}/read", expected={403, 404}
        )
        self.report["profile_isolation"] = {
            "accounts": 2,
            "profiles": 2,
            "strict_preferred_dub_blocks_fallback": True,
            "cross_profile_reads_and_notification_mutation_rejected": True,
        }

    def unattended(self, seconds):
        started = time.monotonic()
        baseline = self.counts()
        self.fixture.status = 503

        def feed():
            return next(
                x for x in self.admin.call("GET", "/tracking/feeds") if x["id"] == self.feed
            )

        failed = wait_for(
            "provider outage detected", lambda: v if (v := feed())["failures"] else None, 100
        )
        require(self.admin.ready(), "API stays ready during provider outage")
        require(
            self.counts()["transfers"] == 1, "provider failure did not duplicate completed download"
        )
        self.fixture.status = 200
        recovered = wait_for(
            "provider recovers on its own backoff",
            lambda: v if (v := feed())["failures"] == 0 else None,
            190,
        )
        outage_notices = self.rows(
            "SELECT profile_id, count(*) FROM notifications WHERE kind='provider_unavailable' GROUP BY profile_id"
        )
        require(
            {str(profile): count for profile, count in outage_notices}
            == {self.first: 1, self.second: 1},
            "exactly one legitimate provider-outage notification per profile",
        )
        baseline["notifications"] += 2
        checks = 0
        while time.monotonic() - started < seconds:
            require(
                self.worker.poll() is None and self.api.poll() is None, "unattended processes alive"
            )
            require(self.admin.ready(), "unattended API readiness")
            require(self.counts() == baseline, "no duplicate transfer, asset or notification")
            require(
                self.episode_state(self.admin, self.watch).get("status") == "downloaded",
                "stable completed state",
            )
            checks += 1
            time.sleep(min(10, max(0, seconds - (time.monotonic() - started))))
        statuses = [status for _, status in self.fixture.feed_requests]
        require(
            statuses.count(304) >= 3 and 503 in statuses,
            "real conditional polls and outage exercised",
        )
        self.report["unattended"] = {
            "seconds": round(time.monotonic() - started, 2),
            "health_and_duplicate_checks": checks,
            "provider_requests": len(statuses),
            "conditional_304": statuses.count(304),
            "provider_outage_code": failed["error_code"],
            "provider_recovered": recovered["error_code"] is None,
            "outage_notifications_per_profile": 1,
            "counts": self.counts(),
            "household_services_not_used": True,
        }

    def restart_and_scan(self):
        self.stop(self.worker)
        self.stop(self.api)
        self.api = self.start("serve")
        self.worker = self.start("worker")
        wait_for("API restart", self.admin.ready, 45)
        require(
            self.admin.call("GET", f"/downloads/{self.transfer}")["state"] == "completed",
            "completed history survives restart",
        )
        scan = self.admin.call("POST", "/operations/scans")
        result = wait_for(
            "worker library scan",
            lambda: (
                v
                if (v := self.admin.call("GET", f"/operations/scans/{scan['id']}"))["state"]
                == "completed"
                else None
            ),
        )
        require(
            result["summary"]["counts"]["healthy"] == 1, "one healthy imported asset after restart"
        )
        self.report["restart_and_scan"] = {"sessions_preserved": True, "scan": result["summary"]}

    def restore(self):
        self.stop(self.worker)
        self.stop(self.api)
        parent = self.work / "backups"
        parent.mkdir(mode=0o700)
        receipt = create(self.settings, self.config, parent, Path(sys.prefix).parent)
        bundle = Path(receipt["backup"])
        validate(bundle)
        target_url = f"postgresql+psycopg:///acceptance_restored?host={self.socket}"
        target = self.settings.model_copy(update={"database_url": SecretStr(target_url)})
        restored = restore_database(bundle, target)
        require(
            restored["counts"]
            == {
                "users": 2,
                "profiles": 2,
                "policies": 2,
                "watches": 2,
                "assets": 1,
                "runnable_jobs": 0,
            },
            "restored aggregate counts",
        )
        queries = {
            "profiles": "SELECT id, owner_id, name, anime_audio_language FROM profiles ORDER BY id",
            "policies": "SELECT profile_id, scope, rules FROM profile_policies ORDER BY profile_id, scope",
            "notifications": "SELECT id, profile_id, kind, details FROM notifications ORDER BY id",
            "read_markers": "SELECT notification_id, user_id, read_at FROM notification_reads ORDER BY notification_id, user_id",
            "history": "SELECT id, profile_id, state, asset_id FROM transfers ORDER BY id",
        }
        for name, query in queries.items():
            require(
                self.rows(query) == self.rows(query, dbname="acceptance_restored"),
                "restore preserves " + name,
            )
        for query in (
            "SELECT count(*) FROM provider_feeds WHERE enabled",
            "SELECT count(*) FROM watches WHERE enabled",
            "SELECT count(*) FROM auth_sessions WHERE revoked_at IS NULL",
            "SELECT count(*) FROM pg_constraint WHERE NOT convalidated",
        ):
            require(
                self.rows(query, dbname="acceptance_restored")[0][0] == 0,
                "restored safety and constraints",
            )
        restore_port = port()
        config = self.work / "restored.toml"
        self.write_config(
            config, self.values | {"database_url": target_url, "api_port": restore_port}
        )
        self.start("serve", config)
        client = self.client(restore_port)
        client.token = self.member.token
        client.call("GET", "/auth/me", expected={401})
        client.token = None
        client.login("acceptance-member", self.password)
        require(
            client.call("GET", "/profiles")[0]["id"] == self.second,
            "restored account login and profile",
        )
        require(
            client.call("GET", f"/planning/profiles/{self.second}/policies/anime")["stored_rules"][
                "audio_mode"
            ]
            == "preferred_only",
            "restored policy through HTTP",
        )
        require(
            hashlib.sha256(self.asset_path.read_bytes()).hexdigest() == self.sha,
            "source media unchanged by metadata restore",
        )
        self.report["metadata_restore"] = restored | {
            "exact_preservation": list(queries),
            "old_session_rejected": True,
            "fresh_login_and_policy_read": True,
            "bundle_files": receipt["files"],
            "source_media_untouched": True,
        }

    def redaction(self):
        log_text = "\n".join(p.read_text(errors="replace") for p in self.work.glob("*.log"))
        with psycopg.connect(host=str(self.socket), dbname="acceptance") as conn:
            # Inspect metadata/log boundaries, not private resource descriptors or auth replies.
            records = "\n".join(
                str(conn.execute(f"SELECT row_to_json(t) FROM {table} t").fetchall())
                for table in (
                    "jobs",
                    "job_attempts",
                    "audit_events",
                    "notifications",
                    "download_plans",
                    "release_candidates",
                )
            )
        require(
            self.secret not in log_text + records,
            "private fixture URL absent from logs and SQL metadata",
        )
        require(
            self.password not in log_text + records, "password absent from logs and SQL metadata"
        )
        for client in self.clients:
            require(
                not client.token or client.token not in log_text + records, "session token redacted"
            )
            require(
                self.secret not in "\n".join(client.responses),
                "private URL absent from API responses",
            )
        self.report["redaction"] = "passed"

    def close(self):
        for process in reversed(self.processes):
            self.stop(process)
        for handle in self.handles:
            handle.close()
        if self.fixture:
            self.fixture.close()
        if self.pg_started:
            self.run(
                str(PG / "pg_ctl"), "-D", str(self.work / "pgdata"), "-m", "fast", "-w", "stop"
            )
        self.report["temporary_processes_stopped"] = True


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--unattended-seconds", type=int, default=600)
    args = parser.parse_args()
    if sys.platform != "linux" or os.getuid() == 0 or args.unattended_seconds < 300:
        raise SystemExit(
            "Run unprivileged on Linux; unattended acceptance requires at least 300 seconds."
        )
    # Prevent ambient household configuration from overriding the isolated Settings object.
    for key in list(os.environ):
        if key.startswith("MEDIA_") or key == "CREDENTIALS_DIRECTORY":
            del os.environ[key]
    os.umask(0o077)
    base = Path.home() / "media-platform-acceptance"
    base.mkdir(mode=0o700, exist_ok=True)
    work = base / ("run-" + secrets.token_hex(8))
    work.mkdir(mode=0o700)
    require(
        not str(work.resolve()).startswith("/mnt/"), "runtime fixtures must use Linux filesystem"
    )
    report = {
        "timestamp": datetime.now(UTC).isoformat(),
        "application": __version__,
        "schema": SCHEMA_REVISION,
        "work_directory": str(work),
        "environment": "MediaPlatform-Dev WSL; installed wheel; isolated PostgreSQL 18",
        "harness_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "status": "failed",
    }
    started = time.monotonic()
    acceptance = Acceptance(work, report)
    try:
        for name in ("prepare", "configure", "workflow"):
            getattr(acceptance, name)()
            print(json.dumps({"stage": name, "status": "passed"}), flush=True)
        acceptance.unattended(args.unattended_seconds)
        print(json.dumps({"stage": "unattended", "status": "passed"}), flush=True)
        acceptance.restart_and_scan()
        acceptance.restore()
        acceptance.redaction()
        report["status"] = "passed"
    except (Exception, KeyboardInterrupt) as error:
        (work / "failure-private.log").write_text(traceback.format_exc())
        report["failure_type"] = type(error).__name__
        print(
            json.dumps(
                {
                    "status": "failed",
                    "failure_type": type(error).__name__,
                    "private_diagnostics": str(work),
                }
            ),
            flush=True,
        )
    finally:
        try:
            acceptance.close()
        except Exception as error:
            report["status"] = "failed"
            report["cleanup_failure_type"] = type(error).__name__
        report["duration_seconds"] = round(time.monotonic() - started, 2)
        args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2), flush=True)
    raise SystemExit(0 if report["status"] == "passed" else 1)


if __name__ == "__main__":
    main()
