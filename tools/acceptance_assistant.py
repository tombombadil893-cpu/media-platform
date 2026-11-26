"""Installed process acceptance using local Gemini/Bot simulators and generated media."""

import argparse
import hashlib
import json
import os
import re
import secrets
import sys
import threading
import time
import traceback
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from acceptance_platform import Acceptance, require, wait_for
from acceptance_telegram import Bot

import media_platform
from media_platform import SCHEMA_REVISION, __version__


class Gemini:
    def __init__(self):
        self.requests, self.mode = [], "normal"
        self.proposal = None
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fixture.requests.append(body)
                value = json.loads(body["contents"][0]["parts"][0]["text"])
                proposal = (
                    {"action": "review_candidate", "candidate_ref": "c0"}
                    if value["context"]["episode"]
                    else {"action": "search_local", "query": "Original acceptance lighthouse"}
                )
                proposal = fixture.proposal or proposal
                data = json.dumps(
                    {
                        "candidates": [
                            {
                                "finishReason": "STOP",
                                "content": {
                                    "role": "model",
                                    "parts": [{"text": json.dumps(proposal)}],
                                },
                            }
                        ]
                    }
                ).encode()
                self.send_response(200 if fixture.mode == "normal" else 503)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.http.daemon_threads = True
        self.thread = threading.Thread(target=self.http.serve_forever, daemon=True)
        self.thread.start()
        self.origin = f"http://127.0.0.1:{self.http.server_port}/v1beta"

    def close(self):
        self.http.shutdown()
        self.http.server_close()
        self.thread.join(timeout=3)


def prepare_media(a):
    a.configure()
    a.stop(a.worker)
    title = str(a.rows("SELECT title_id FROM catalogue_episodes WHERE id=%s", (a.episode,))[0][0])
    for profile, client in ((a.first, a.admin), (a.second, a.member)):
        client.call(
            "PUT",
            f"/tracking/profiles/{profile}/watches",
            {
                "feed_id": a.feed,
                "title_id": title,
                "version": 1,
                "enabled": False,
                "automatic": False,
            },
        )
    record, revision = a.rows(
        "SELECT id, revision FROM source_records WHERE provider='owned-acceptance'"
    )[0]
    previous = a.rows("SELECT version FROM release_candidates WHERE record_id=%s", (record,))
    release = a.release | {
        "record_id": str(record),
        "observation_revision": revision,
        "mapping_version": 1,
        "episode_mapping_version": 1,
        "observed_at": datetime.now(UTC).isoformat(),
        "availability": "available",
    }
    if previous:
        release["version"] = previous[0][0]
    candidate = a.admin.call("POST", "/planning/candidates", release)
    a.admin.call(
        "POST",
        "/downloads/resources",
        {
            "candidate_id": candidate["id"],
            "candidate_version": candidate["version"],
            "url": a.fixture.origin + "/media?secret=" + a.secret,
            "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
        },
    )
    feed = next(f for f in a.admin.call("GET", "/tracking/feeds") if f["id"] == a.feed)
    a.admin.call(
        "POST", f"/tracking/feeds/{a.feed}/state", {"version": feed["version"], "enabled": False}
    )
    require(a.counts()["transfers"] == 0, "no initial transfer")
    return title, candidate["id"]


def workflow(a, bot, gemini, report):
    a.prepare()
    status = a.admin.call("GET", "/integrations")
    require(
        status["telegram"]["state"] == status["gemini"]["state"] == "disabled", "defaults disabled"
    )
    require(status["gemini"]["implemented"], "assistant implemented")
    title, candidate = prepare_media(a)
    a.stop(a.api)
    bot_key, ai_key = a.work / "telegram.token", a.work / "gemini.key"
    bot_key.write_text("123456:" + secrets.token_urlsafe(32))
    ai_key.write_text(secrets.token_urlsafe(32))
    bot_key.chmod(0o600)
    ai_key.chmod(0o600)
    with a.config.open("a") as config:
        config.write("\n[telegram]\nenabled=true\npoll_seconds=1\nallow_loopback_http=true\n")
        config.write(
            "base_url="
            + json.dumps(bot.origin)
            + "\ncredential_file="
            + json.dumps(str(bot_key))
            + "\n"
        )
        config.write(
            '\n[gemini]\nenabled=true\nallow_loopback_http=true\nmodel="original-fixture-model"\nmin_interval_seconds=1\n'
        )
        config.write(
            "base_url="
            + json.dumps(gemini.origin)
            + "\ncredential_file="
            + json.dumps(str(ai_key))
            + "\n"
        )
    a.api = a.start("serve")
    wait_for("API ready", a.admin.ready, 45)
    pairing = a.admin.call("POST", f"/integrations/telegram/profiles/{a.first}/pairing")
    process = a.start("telegram")
    number = 0

    def command(text):
        nonlocal number
        number += 1
        previous = len(bot.sends)
        bot.message(number, text)
        wait_for("bot reply", lambda: len(bot.sends) > previous, 45)
        return bot.sends[-1]["text"]

    require("Profile linked" in command("/link " + pairing["code"]), "pairing")
    prompt = "Help me find the original lighthouse animation"
    require(
        "/search Original acceptance lighthouse" in command("/ask " + prompt), "search proposal"
    )
    require(
        title in command("/search Original acceptance lighthouse"), "user chooses suggested search"
    )
    require(a.episode in command("/title " + title), "explicit episode")
    suggestion = command(f"/askep {a.episode} Suggest a Russian audio release")
    require(f"/select {a.episode} {candidate}" in suggestion, "validated candidate suggestion")
    require(a.rows("SELECT count(*) FROM download_plans")[0][0] == 0, "AI did not create plans")
    require(a.counts()["transfers"] == 0, "AI did not queue media")
    require(len(gemini.requests) == 2, "two explicit model requests")
    wire = json.dumps(gemini.requests)
    for private in (
        a.first,
        a.second,
        a.episode,
        candidate,
        a.secret,
        a.password,
        ai_key.read_text(),
        bot_key.read_text(),
    ):
        require(private not in wire, "minimal model context")
    proposal_id = str(
        a.rows("SELECT id FROM assistant_turns WHERE episode_id=%s", (a.episode,))[0][0]
    )
    a.stop(process)
    process = a.start("telegram")
    require(candidate in command("/proposal " + proposal_id), "receipt survives bot restart")
    require(len(gemini.requests) == 2, "reading receipt made no model request")
    review = command(f"/select {a.episode} {candidate}")
    confirm = re.search(r"/confirm [^\n]+", review).group()
    require(a.counts()["transfers"] == 0, "review still requires explicit confirmation")
    require("Download queued" in command(confirm), "user confirmation queues")
    require("Download queued" in command(confirm), "confirmation replay reuses transfer")
    a.worker = a.start("worker")
    transfer = wait_for(
        "generated media imported",
        lambda: next((t for t in a.transfers() if t["state"] == "completed"), None),
        150,
    )
    a.stop(a.worker)
    wait_for(
        "notification delivery drained",
        lambda: (
            a.rows(
                "SELECT count(*) FROM telegram_events WHERE state IN ('pending','ready','sending')"
            )[0][0]
            == 0
        ),
        30,
    )
    gemini.mode = "outage"
    failure = command("/ask Find my next original story")
    require("gemini_unavailable" in failure, "fixed failure status")
    require(transfer["id"] in command("/library"), "ordinary controls survive model outage")
    require(len(gemini.requests) == 3, "no automatic model retries")
    require(a.counts()["transfers"] == a.counts()["library_assets"] == 1, "one completed import")
    asset = a.rows("SELECT sha256, relative_name FROM library_assets")[0]
    require(
        asset[0] == a.sha
        and hashlib.sha256((a.work / "library" / asset[1]).read_bytes()).hexdigest() == a.sha,
        "verified media bytes",
    )
    a.redaction()
    logs = "\n".join(p.read_text(errors="replace") for p in a.work.glob("*.log"))
    records = str(a.rows("SELECT row_to_json(t) FROM assistant_turns t")) + str(
        a.rows("SELECT payload FROM telegram_events")
    )
    for secret in (ai_key.read_text(), bot_key.read_text(), prompt, confirm.split()[-1]):
        require(
            secret not in logs + records,
            "secrets and raw prompt absent from completed receipts/logs",
        )
    report.update(
        status="passed",
        default_connections_disabled=True,
        installed_api_bot_and_download_processes=True,
        model_context_minimized=True,
        ai_alone_created_zero_plans_and_transfers=True,
        explicit_selection_and_confirmation_required=True,
        model_calls=3,
        no_automatic_model_retries=True,
        restart_reads_receipt_without_network=True,
        ordinary_controls_survive_model_outage=True,
        generated_media_import_verified=True,
        duplicate_confirmations_one_transfer=True,
        real_external_services_or_media=False,
        synthetic_audio_is_not_speech_evidence=True,
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if sys.platform != "linux" or os.getuid() == 0:
        raise SystemExit("Run as media-dev in MediaPlatform-Dev using the installed Python.")
    for key in list(os.environ):
        if key.startswith("MEDIA_") or key == "CREDENTIALS_DIRECTORY":
            del os.environ[key]
    os.umask(0o077)
    base = Path.home() / "media-platform-acceptance"
    base.mkdir(mode=0o700, exist_ok=True)
    work = base / ("assistant-" + secrets.token_hex(8))
    work.mkdir(mode=0o700)
    require(not str(work.resolve()).startswith("/mnt/"), "private Linux runtime storage")
    report = {
        "timestamp": datetime.now(UTC).isoformat(),
        "application": __version__,
        "schema": SCHEMA_REVISION,
        "status": "failed",
        "work_directory": str(work),
        "environment": "MediaPlatform-Dev WSL; isolated PostgreSQL",
        "installed_wheel": Path(media_platform.__file__)
        .resolve()
        .is_relative_to("/opt/media-platform/releases"),
        "harness_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
    }
    acceptance, bot, gemini = Acceptance(work, report), Bot(), Gemini()
    start = time.monotonic()
    try:
        workflow(acceptance, bot, gemini, report)
    except (Exception, KeyboardInterrupt) as error:
        (work / "failure-private.log").write_text(traceback.format_exc())
        report["failure_type"] = type(error).__name__
    finally:
        try:
            acceptance.close()
            bot.close()
            gemini.close()
        except Exception as error:
            report.update(status="failed", cleanup_failure_type=type(error).__name__)
        report["duration_seconds"] = round(time.monotonic() - start, 2)
        args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
    raise SystemExit(0 if report["status"] == "passed" else 1)


if __name__ == "__main__":
    main()
