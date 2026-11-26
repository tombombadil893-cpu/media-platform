"""Installed multi-worker sequential downloads; private generated media and local HTTP only."""

import argparse
import hashlib
import json
import os
import secrets
import sys
import time
import traceback
from datetime import UTC, datetime, timedelta
from pathlib import Path

from acceptance_assistant import prepare_media
from acceptance_platform import Acceptance, Fixture, require, wait_for
from pydantic import SecretStr

import media_platform
from media_platform import SCHEMA_REVISION, __version__
from media_platform.backup import create, restore_database, validate
from media_platform.config import Settings


class Sequences:
    def __init__(self, acceptance, report):
        self.a, self.report, self.extra = acceptance, report, None

    def prepare(self):
        a = self.a
        a.prepare()
        self.title, original_candidate = prepare_media(a)
        # Remux our generated fixture with different metadata so both episodes must
        # actually transfer distinct bytes; sharing one library object cannot mask order.
        other = a.work / "original-second.mkv"
        a.run(
            "/usr/bin/ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-i",
            str(a.work / "original.mkv"),
            "-map",
            "0",
            "-c",
            "copy",
            "-metadata",
            "title=Original second episode fixture",
            str(other),
        )
        self.extra = Fixture(other.read_bytes())
        self.second_sha = hashlib.sha256(self.extra.media).hexdigest()
        require(self.second_sha != a.sha, "distinct original fixture bytes")
        a.stop(a.api)
        a.values["download_origins"].append(self.extra.origin)
        a.values["worker_concurrency"] = 2
        a.write_config(a.config, a.values)
        a.settings = Settings(**a.values)
        a.api = a.start("serve")
        wait_for("configured API ready", a.admin.ready, 45)
        part = a.rows("SELECT part_id FROM catalogue_episodes WHERE id=%s", (a.episode,))[0][0]
        self.second_episode = a.admin.call(
            "POST", f"/catalogue/parts/{part}/episodes", {"number": 2}
        )["id"]
        observation = dict(a.fixture.body["observation"])
        observation["observed_at"] = datetime.now(UTC).isoformat()
        observation["episodes"] = observation["episodes"] + [
            {
                "source_episode_id": "episode-2",
                "number": "2",
                "kind": "regular",
                "numbering": "local",
            }
        ]
        record = a.admin.call("POST", "/catalogue/observations", observation)["record_id"]
        resolution = a.admin.call("GET", f"/catalogue/sources/{record}/resolution")
        a.admin.call(
            "PUT",
            f"/catalogue/sources/{record}/episodes/episode-2/mapping",
            {
                "episode_id": self.second_episode,
                "observation_revision": resolution["observation_revision"],
                "mapping_version": resolution["mapping_version"],
                "reason": "Original owned sequence fixture.",
            },
        )
        previous_version = a.rows(
            "SELECT version FROM release_candidates WHERE id=%s", (original_candidate,)
        )[0][0]
        self.candidates = []
        for number, fixture, sha, version in (
            (1, a.fixture, a.sha, previous_version),
            (2, self.extra, self.second_sha, 0),
        ):
            candidate = a.admin.call(
                "POST",
                "/planning/candidates",
                a.release
                | {
                    "record_id": record,
                    "source_episode_id": f"episode-{number}",
                    "release_id": f"original-sequence-{number}"
                    if number == 2
                    else a.release["release_id"],
                    "observation_revision": resolution["observation_revision"],
                    "mapping_version": resolution["mapping_version"],
                    "episode_mapping_version": 1,
                    "version": version,
                    "observed_at": datetime.now(UTC).isoformat(),
                    "availability": "available",
                    "content_sha256": sha,
                    "size_bytes": len(fixture.media),
                },
            )
            self.candidates.append(candidate["id"])
            a.admin.call(
                "POST",
                "/downloads/resources",
                {
                    "candidate_id": candidate["id"],
                    "candidate_version": candidate["version"],
                    "url": fixture.origin + "/media?secret=" + a.secret,
                    "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
                },
            )
        self.boundary_states = []
        original_get = self.extra.server.RequestHandlerClass.do_GET

        def checked_get(handler):
            state = a.rows("SELECT state FROM transfers WHERE id=%s", (self.first,))[0][0]
            self.boundary_states.append(state)
            original_get(handler)

        self.extra.server.RequestHandlerClass.do_GET = checked_get
        status = a.admin.call("GET", "/integrations")
        require(
            status["telegram"]["state"] == status["gemini"]["state"] == "disabled",
            "no optional connection configured",
        )

    def review(self):
        a = self.a
        request = {"profile_id": a.first, "title_id": self.title, "scope": "season", "season": 1}
        status, body = a.admin.request(
            "POST",
            "/api/v1/batches",
            request,
            {
                "Authorization": "Bearer " + a.admin.token,
                "Idempotency-Key": "original-ordered-season",
            },
        )
        require(status == 201, "batch review created")
        row = json.loads(body)
        self.batch = row["id"]
        require(
            [i["episode_id"] for i in row["items"]] == [a.episode, self.second_episode],
            "reviewed episode order",
        )
        require(
            row["sequence"]["mode"] == "sequential" and a.counts()["transfers"] == 0,
            "review has no downloads",
        )
        challenge = a.admin.call(
            "POST", f"/batches/{self.batch}/challenge", {"version": row["version"]}
        )
        row = a.admin.call(
            "POST",
            f"/batches/{self.batch}/confirm",
            {"version": challenge["version"], "token": challenge["token"]},
        )
        self.execute = {"version": row["version"]}
        row = a.admin.call("POST", f"/batches/{self.batch}/execute", self.execute)
        self.first, self.second = [i["transfer"]["id"] for i in row["items"]]
        require(
            row["items"][1]["transfer"]["waiting_for_episode_id"] == a.episode,
            "explicit waiting status",
        )
        a.admin.call("POST", f"/batches/{self.batch}/execute", self.execute)
        require(a.counts()["transfers"] == 2, "execute replay is idempotent")
        a.member.call("GET", f"/batches/{self.batch}", expected={404})
        self.report["review"] = dict(
            numeric_order=True,
            confirmation_before_queue=True,
            all_accepted_atomically=True,
            replay_no_duplicates=True,
            profile_isolation=True,
        )

    def download(self):
        a = self.a
        workers = [a.start("worker"), a.start("worker")]

        def first_progress():
            row = a.admin.call("GET", f"/downloads/{self.first}")
            return row if 0 < row["bytes_downloaded"] < row["size_bytes"] else None

        progress = wait_for("episode one checkpoint", first_progress, 90)
        paused = a.admin.call(
            "POST",
            f"/downloads/{self.first}/actions",
            {"version": progress["version"], "action": "pause"},
        )
        for _ in range(3):
            later = a.admin.call("GET", f"/downloads/{self.second}")
            require(
                later["attempts"] == later["bytes_downloaded"] == 0 and not self.extra.ranges,
                "pause holds episode two without attempts",
            )
            time.sleep(0.4)
        a.admin.call(
            "POST",
            f"/downloads/{self.first}/actions",
            {"version": paused["version"], "action": "resume"},
        )
        wait_for(
            "resumed range request", lambda: any(offset > 0 for offset, _ in a.fixture.ranges), 45
        )
        children = []
        for process in workers:
            children += [
                int(pid)
                for pid in Path(f"/proc/{process.pid}/task/{process.pid}/children")
                .read_text()
                .split()
            ]
            process.kill()
            process.wait(timeout=10)

        def dead(pid):
            try:
                return Path(f"/proc/{pid}/stat").read_text().split(") ", 1)[1].startswith("Z")
            except FileNotFoundError:
                return True

        require(children, "download child existed before crash")
        wait_for("parent-death termination", lambda: all(dead(pid) for pid in children), 15)
        self.workers = [a.start("worker"), a.start("worker")]
        wait_for(
            "two verified imports",
            lambda: all(row["state"] == "completed" for row in a.transfers()),
            180,
        )
        wait_for(
            "download jobs acknowledged",
            lambda: (
                a.rows(
                    "SELECT count(*) FROM jobs WHERE kind IN ('http.download','torrent.download') AND state='running'"
                )[0][0]
                == 0
            ),
            30,
        )
        require(
            self.extra.ranges and all(state == "completed" for state in self.boundary_states),
            "every episode two request follows episode one import",
        )
        require(
            a.counts()["library_assets"] == a.counts()["transfers"] == 2,
            "two distinct assets and transfers",
        )
        self.assets = []
        for transfer, sha in ((self.first, a.sha), (self.second, self.second_sha)):
            asset = a.admin.call("GET", f"/downloads/{transfer}/asset")
            path = a.work / "library" / asset["relative_name"]
            require(
                hashlib.sha256(path.read_bytes()).hexdigest() == sha
                and asset["media_report"]["decode_checked"],
                "verified retained file",
            )
            self.assets.append((path, sha))
        final = a.admin.call("GET", f"/batches/{self.batch}")
        require(
            final["sequence"]["completed"] == 2 and final["sequence"]["next_episode_id"] is None,
            "sequence completed",
        )
        a.admin.call("POST", f"/batches/{self.batch}/execute", self.execute)
        require(a.counts()["transfers"] == 2, "replay after crash does not duplicate")
        self.report["downloads"] = dict(
            worker_processes=2,
            slots_per_worker=2,
            distinct_generated_assets=2,
            first_import_before_second_http_request=True,
            pause_holds_later_without_attempts=True,
            actual_range_resume=True,
            worker_crash_recovered=True,
            parent_death_stopped_child=True,
            hashes_and_decode_verified=True,
        )

    def restore(self):
        a = self.a
        for worker in self.workers:
            a.stop(worker)
        a.stop(a.api)
        parent = a.work / "backups"
        parent.mkdir(mode=0o700)
        receipt = create(a.settings, a.config, parent, Path(sys.prefix).parent)
        bundle = Path(receipt["backup"])
        validate(bundle)
        target = a.settings.model_copy(
            update={
                "database_url": SecretStr(
                    f"postgresql+psycopg:///acceptance_restored?host={a.socket}"
                )
            }
        )
        restore_database(bundle, target)
        require(
            a.rows(
                "SELECT count(*) FROM download_batches WHERE sequential AND sequence_suspended",
                dbname="acceptance_restored",
            )[0][0]
            == 1,
            "restored sequence quarantined",
        )
        require(
            a.rows(
                "SELECT count(*) FROM jobs WHERE state IN ('queued','running')",
                dbname="acceptance_restored",
            )[0][0]
            == 0,
            "no runnable restored work",
        )
        query = "SELECT batch_id, episode_id, position, order_key, skipped, transfer_id FROM batch_items ORDER BY position"
        require(
            a.rows(query) == a.rows(query, dbname="acceptance_restored"),
            "order and transfer references preserved",
        )
        require(
            a.rows("SELECT sequence_suspended FROM download_batches WHERE id=%s", (self.batch,))[0][
                0
            ]
            is False,
            "source database unchanged",
        )
        require(
            all(hashlib.sha256(path.read_bytes()).hexdigest() == sha for path, sha in self.assets),
            "source media unchanged",
        )
        self.report["restore"] = dict(
            actual_backup_restore=True,
            saved_order_and_references_preserved=True,
            sequences_suspended=True,
            no_runnable_jobs=True,
            source_media_untouched=True,
        )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    require(sys.platform == "linux" and os.getuid() != 0, "run as media-dev in MediaPlatform-Dev")
    require(
        Path(media_platform.__file__).resolve().is_relative_to("/opt/media-platform/releases"),
        "installed wheel required",
    )
    for key in list(os.environ):
        if key.startswith("MEDIA_") or key == "CREDENTIALS_DIRECTORY":
            del os.environ[key]
    os.umask(0o077)
    work = Path.home() / "media-platform-acceptance" / ("sequences-" + secrets.token_hex(8))
    work.mkdir(mode=0o700, parents=True)
    report = dict(
        timestamp=datetime.now(UTC).isoformat(),
        application=__version__,
        schema=SCHEMA_REVISION,
        status="failed",
        environment="MediaPlatform-Dev WSL; installed wheel; isolated PostgreSQL",
        installed_wheel=True,
        work_directory=str(work),
        real_external_services_or_media=False,
        harness_hashes={
            name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
            for name in (
                "acceptance_sequences.py",
                "acceptance_assistant.py",
                "acceptance_platform.py",
            )
        },
    )
    a = Acceptance(work, report)
    suite = Sequences(a, report)
    started = time.monotonic()
    try:
        for step in (suite.prepare, suite.review, suite.download, suite.restore):
            step()
            print(json.dumps({"stage": step.__name__, "status": "passed"}), flush=True)
        report["status"] = "passed"
    except (Exception, KeyboardInterrupt) as error:
        (work / "failure-private.log").write_text(traceback.format_exc())
        report["failure_type"] = type(error).__name__
    finally:
        try:
            a.close()
        finally:
            if suite.extra:
                suite.extra.close()
        report["duration_seconds"] = round(time.monotonic() - started, 2)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
    raise SystemExit(0 if report["status"] == "passed" else 1)


if __name__ == "__main__":
    main()
