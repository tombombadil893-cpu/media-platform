"""Installed pre-UI acceptance: local metadata/model/bot, generated media, real restore."""

import argparse
import hashlib
import json
import os
import secrets
import sys
import threading
import time
import traceback
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from acceptance_assistant import Gemini
from acceptance_guided import GuidedSequences
from acceptance_platform import Acceptance, require, wait_for

import media_platform
from media_platform import SCHEMA_REVISION, __version__
from media_platform.config import Settings


class PublicMetadata:
    def __init__(self):
        self.requests = []
        fixture = self
        self.show = {
            "id": 31,
            "name": "Original metadata voyager",
            "premiered": "2026-01-01",
            "type": "Animation",
            "genres": ["Fantasy"],
            "summary": "<p>An original explorer crosses a portal into another world and discovers extraordinary powers while protecting a village.</p>",
        }

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                fixture.requests.append(self.path)
                if self.path.startswith("/search/"):
                    body = [{"score": 1, "show": fixture.show}]
                elif "/episodes" in self.path:
                    body = [
                        {
                            "id": i,
                            "season": 1,
                            "number": i,
                            "name": f"Original chapter {i}",
                            "airstamp": (datetime.now(UTC) + timedelta(days=i)).isoformat(),
                        }
                        for i in [1, 2]
                    ]
                else:
                    body = fixture.show
                data = json.dumps(body).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.http.daemon_threads = True
        self.thread = threading.Thread(target=self.http.serve_forever, daemon=True)
        self.thread.start()
        self.origin = f"http://127.0.0.1:{self.http.server_port}"

    def close(self):
        self.http.shutdown()
        self.http.server_close()
        self.thread.join(timeout=3)


class PreUI(GuidedSequences):
    def __init__(self, acceptance, report):
        super().__init__(acceptance, report)
        self.metadata, self.gemini = PublicMetadata(), Gemini()

    def prepare(self):
        super().prepare()
        a = self.a
        a.stop(self.telegram)
        a.stop(a.api)
        secret = a.work / "gemini.key"
        secret.write_text("original_fixture_" + secrets.token_urlsafe(32))
        secret.chmod(0o600)
        a.values["gemini"] = dict(
            enabled=True,
            base_url=self.gemini.origin,
            credential_file=str(secret),
            model="original-fixture-model",
            allow_loopback_http=True,
            timeout_seconds=3,
            min_interval_seconds=1,
        )
        a.values["metadata"] = dict(
            enabled=True, base_url=self.metadata.origin, allow_loopback_http=True
        )
        flat = {k: v for k, v in a.values.items() if not isinstance(v, dict)}
        a.write_config(a.config, flat)
        with a.config.open("a") as config:
            for name, values in a.values.items():
                if isinstance(values, dict):
                    config.write(
                        "\n["
                        + name
                        + "]\n"
                        + "\n".join(f"{k} = {json.dumps(v)}" for k, v in values.items())
                        + "\n"
                    )
        a.settings = Settings(**a.values)
        a.api = a.start("serve")
        wait_for("pre-UI API", a.admin.ready, 45)
        self.telegram = a.start("telegram")

    def preferences_and_metadata(self):
        a = self.a
        before = a.rows(
            "SELECT version FROM profile_policies WHERE profile_id=%s AND scope='anime'", (a.first,)
        )
        draft = self.chat("/preferences anime")
        reviewed = self.chat(self.button(draft, "Review preferences"), True)
        while any(
            b["text"] == "Continue review"
            for row in reviewed.get("reply_markup", {}).get("inline_keyboard", [])
            for b in row
        ):
            reviewed = self.chat(self.button(reviewed, "Continue review"), True)
        require(
            a.rows(
                "SELECT version FROM profile_policies WHERE profile_id=%s AND scope='anime'",
                (a.first,),
            )
            == before,
            "preference review does not save",
        )
        save = self.button(reviewed, "Save reviewed preferences")
        self.chat(save, True)
        require("Already applied" in self.chat(save, True)["text"], "saved preference replay")
        notice = self.chat("/notifications")
        notice = self.chat(self.button(notice, "important"), True)
        self.chat(self.button(notice, "Save notification preference"), True)
        require(
            a.rows("SELECT notice_mode FROM telegram_bindings")[0][0] == "important",
            "saved channel preference",
        )
        found = self.chat("/metadata Original metadata voyager")
        wait_for(
            "metadata pacing",
            lambda: a.rows(
                "SELECT next_allowed_at <= clock_timestamp() FROM provider_budgets WHERE provider='metadata.tvmaze'"
            )[0][0],
            10,
        )
        preview = self.chat(self.button(found, "Original metadata voyager"), True)
        imported = self.chat(self.button(preview, "Import reviewed"), True)
        source = self.chat(self.button(imported, "Review source identity"), True)
        title = self.chat(self.button(source, "Create distinct anime"), True)
        saved = self.chat(self.button(title, "Confirm identity"), True)
        source = self.chat(self.button(saved, "Continue onboarding"), True)
        outline = self.chat(self.button(source, "Review numbered season"), True)
        saved = self.chat(self.button(outline, "Save reviewed season"), True)
        source = self.chat(self.button(saved, "Source"), True)
        synopsis = self.chat(self.button(source, "Review English"), True)
        synopsis = self.chat(self.button(synopsis, "Synopsis 1"), True)
        require("extraordinary powers" in synopsis["text"], "actual fixture prose shown for review")
        self.chat(self.button(synopsis, "Confirm this is English"), True)
        matches = self.chat("/plot explorer portal powers")
        title = self.chat(self.button(matches, "Original metadata voyager"), True)
        calendar = self.chat(self.button(title, "Airing schedule"), True)
        require(
            "episode 1:" in calendar["text"]
            and "do not establish availability" in calendar["text"],
            "mapped air dates retain availability distinction",
        )
        require(a.counts()["transfers"] == 0, "onboarding does not acquire media")
        self.gemini.proposal = {
            "action": "request_batch",
            "query": "Original acceptance",
            "season": 1,
            "batch_mode": "all_known",
        }
        suggested = self.chat("/ask Download all known episodes of Original acceptance season 1")
        title_name = a.rows("SELECT name FROM catalogue_titles WHERE id=%s", (self.title,))[0][0]
        self.button(suggested, title_name)
        require(a.counts()["transfers"] == 0, "assistant only proposes title selection")
        require(len(self.gemini.requests) == 1, "only explicit assistant request reached fixture")
        self.report["pre_ui"] = dict(
            reviewed_preferences=True,
            saved_notification_preferences=True,
            credential_free_metadata_contract=True,
            explicit_source_identity=True,
            reviewed_episode_outline=True,
            reviewed_english_synopsis=True,
            plot_retrieval=True,
            attributed_air_dates=True,
            assistant_guided_batch=True,
            no_implicit_downloads=True,
        )

    def after_download(self):
        a = self.a
        wait_for(
            "manual completion notifications",
            lambda: (
                len([m for m in self.bot.sends if "Media update: download completed" in m["text"]])
                == 2
            ),
            30,
        )
        count = len([m for m in self.bot.sends if "Media update: download completed" in m["text"]])
        a.stop(self.telegram)
        self.telegram = a.start("telegram")
        self.chat("/progress")
        require(
            len([m for m in self.bot.sends if "Media update: download completed" in m["text"]])
            == count,
            "no notification replay after restart",
        )
        self.gemini.proposal = {"action": "show_largest"}
        answer = self.chat("/ask What takes the most space?")
        total = a.rows("SELECT sum(size_bytes) FROM library_assets")[0][0]
        require(
            f"Recorded unique physical bytes: {total}" in answer["text"],
            "storage answer agrees with actual records",
        )
        require(
            str(total) not in json.dumps(self.gemini.requests[-1]["contents"]),
            "storage totals stay local",
        )
        require(
            "Worker heartbeats" in self.chat("/diagnostics")["text"], "worker snapshot available"
        )
        self.report["pre_ui"].update(
            manual_completion_notifications=True,
            notification_restart_deduplication=True,
            data_grounded_storage=True,
            no_storage_context_to_model=True,
            worker_diagnostics=True,
        )

    def restore(self):
        super().restore()
        a = self.a
        require(
            a.rows(
                "SELECT count(*) FROM metadata_snapshots WHERE document <> '{}'::jsonb OR expires_at > clock_timestamp()",
                dbname="acceptance_restored",
            )[0][0]
            == 0,
            "metadata preview approvals invalidated",
        )
        require(
            a.rows("SELECT count(*) FROM metadata_documents", dbname="acceptance_restored")[0][0]
            == 1,
            "reviewed metadata preserved",
        )
        require(
            a.rows("SELECT count(*) FROM transfer_notices", dbname="acceptance_restored")[0][0]
            == 2,
            "notification receipts preserved",
        )
        require(
            a.rows("SELECT notice_mode FROM telegram_bindings", dbname="acceptance_restored")[0][0]
            == "important",
            "delivery preference preserved under revoked binding",
        )
        self.report["restore"].update(
            metadata_preview_approvals_invalidated=True,
            reviewed_metadata_preserved=True,
            transfer_notification_receipts_preserved=True,
            notification_preferences_preserved=True,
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
    work = Path.home() / "media-platform-acceptance" / ("pre-ui-" + secrets.token_hex(8))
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
            for name in [
                "acceptance_pre_ui.py",
                "acceptance_guided.py",
                "acceptance_sequences.py",
                "acceptance_phase2.py",
                "acceptance_assistant.py",
                "acceptance_platform.py",
            ]
        },
    )
    a = Acceptance(work, report)
    suite = PreUI(a, report)
    started = time.monotonic()
    try:
        for step in (
            suite.prepare,
            suite.preferences_and_metadata,
            suite.review,
            suite.download,
            suite.after_download,
            suite.restore,
        ):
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
            suite.bot.close()
            suite.metadata.close()
            suite.gemini.close()
        report["duration_seconds"] = round(time.monotonic() - started, 2)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
    raise SystemExit(0 if report["status"] == "passed" else 1)


if __name__ == "__main__":
    main()
