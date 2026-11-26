"""Installed guided buttons -> reviewed sequence -> real fixture downloads and restore."""

import argparse
import hashlib
import json
import os
import secrets
import sys
import time
import traceback
from datetime import UTC, datetime
from pathlib import Path

from acceptance_phase2 import LocalBot
from acceptance_platform import Acceptance, require, wait_for
from acceptance_sequences import Sequences

import media_platform
from media_platform import SCHEMA_REVISION, __version__
from media_platform.config import Settings


class GuidedSequences(Sequences):
    def __init__(self, acceptance, report):
        super().__init__(acceptance, report)
        self.bot = LocalBot()

    def prepare(self):
        super().prepare()
        a = self.a
        a.stop(a.api)
        secret = a.work / "telegram.token"
        secret.write_text("123456:" + secrets.token_urlsafe(32))
        secret.chmod(0o600)
        a.values["telegram"] = dict(
            enabled=True,
            base_url=self.bot.origin,
            credential_file=str(secret),
            allow_loopback_http=True,
            poll_seconds=1,
        )
        a.write_config(a.config, {k: v for k, v in a.values.items() if k != "telegram"})
        with a.config.open("a") as config:
            config.write(
                "\n[telegram]\n"
                + "\n".join(f"{k} = {json.dumps(v)}" for k, v in a.values["telegram"].items())
                + "\n"
            )
        a.settings = Settings(**a.values)
        a.api = a.start("serve")
        wait_for("configured API", a.admin.ready, 45)
        self.telegram = a.start("telegram")
        pairing = a.admin.call("POST", f"/integrations/telegram/profiles/{a.first}/pairing")
        self.chat("/link " + pairing["code"])

    def chat(self, value, click=False):
        before = len(self.bot.sends)
        if click:
            self.bot.number += 1
            number = self.bot.number
            self.bot.updates.append(
                {
                    "update_id": number,
                    "callback_query": {
                        "id": f"original-click-{number}",
                        "from": {"id": 111, "is_bot": False},
                        "data": value,
                        "message": {
                            "message_id": 1,
                            "date": int(time.time()),
                            "chat": {"id": 111, "type": "private"},
                            "from": {"id": 123456, "is_bot": True},
                        },
                    },
                }
            )
        else:
            number = self.bot.submit(value)

        def delivered():
            rows = self.a.rows(
                "SELECT state FROM telegram_events WHERE event_key=%s", (f"update:{number}",)
            )
            return rows and rows[0][0] == "sent"

        wait_for("guided reply delivery", delivered, 45)
        replies = [r for r in self.bot.sends[before:] if not r["text"].startswith("Media update:")]
        require(len(replies) == 1, "one guided response")
        require(len(replies[0]["text"].encode("utf-16-le")) // 2 <= 4096, "bounded text")
        return replies[0]

    def button(self, reply, prefix):
        matches = [
            b
            for row in reply.get("reply_markup", {}).get("inline_keyboard", [])
            for b in row
            if b["text"].startswith(prefix)
        ]
        require(len(matches) == 1, "unambiguous guided button: " + prefix)
        require(len(matches[0]["callback_data"].encode()) <= 64, "bounded callback")
        return matches[0]["callback_data"]

    def review(self):
        a = self.a
        reply = self.chat("/browse Original acceptance")
        # Select the exact canonical title returned by the seeded local catalogue.
        title_name = a.rows("SELECT name FROM catalogue_titles WHERE id=%s", (self.title,))[0][0]
        reply = self.chat(self.button(reply, title_name), True)
        reply = self.chat(self.button(reply, "Season 1"), True)
        reply = self.chat(self.button(reply, "Select all"), True)
        reply = self.chat(self.button(reply, "Choose releases"), True)
        reply = self.chat(self.button(reply, "DUB / release: S1 / episode 1"), True)
        # Release metadata is displayed; its provider comes from our original fixture.
        options = [
            b
            for row in reply["reply_markup"]["inline_keyboard"]
            for b in row
            if b["text"].startswith("owned-acceptance")
        ]
        require(len(options) == 1, "one eligible original release")
        reply = self.chat(options[0]["callback_data"], True)
        reply = self.chat(self.button(reply, "Review ordered"), True)
        require(a.counts()["transfers"] == 0, "review creates no downloads")
        require("one episode at a time" in reply["text"], "visible order")
        confirm = self.button(reply, "Confirm sequential")
        a.stop(self.telegram)
        self.telegram = a.start("telegram")
        reply = self.chat(confirm, True)
        require("Waiting for" in reply["text"], "waiting predecessor shown")
        self.chat(confirm, True)
        require(a.counts()["transfers"] == 2, "restart/replay cannot duplicate downloads")
        self.batch = str(a.rows("SELECT id FROM download_batches")[0][0])
        row = a.admin.call("GET", f"/batches/{self.batch}")
        self.first, self.second = [i["transfer"]["id"] for i in row["items"]]
        self.execute = {"version": row["version"]}
        a.member.call("GET", f"/batches/{self.batch}", expected={404})
        require(
            a.rows("SELECT count(*) FROM chat_menus WHERE token_hash IS NOT NULL")[0][0] > 0,
            "durable menus",
        )
        require(
            a.rows(
                "SELECT count(*) FROM telegram_events WHERE state='sent' AND COALESCE(markup, 'null'::jsonb) <> 'null'::jsonb"
            )[0][0]
            == 0,
            "outgoing tokens cleared after send",
        )
        self.report["guided"] = dict(
            title_season_episode_buttons=True,
            explicit_release_dub_choice=True,
            reviewed_order=True,
            no_download_before_confirmation=True,
            restart_and_duplicate_confirmation=True,
            waiting_status=True,
            profile_isolation=True,
            private_tokens_cleared=True,
        )

    def restore(self):
        self.a.stop(self.telegram)
        super().restore()
        require(
            self.a.rows(
                "SELECT count(*) FROM chat_menus WHERE token_hash IS NOT NULL OR options <> '[]'::jsonb OR results <> '{}'::jsonb",
                dbname="acceptance_restored",
            )[0][0]
            == 0,
            "all restored menus invalidated",
        )
        require(
            self.a.rows(
                "SELECT count(*) FROM telegram_events WHERE markup IS NOT NULL",
                dbname="acceptance_restored",
            )[0][0]
            == 0,
            "restored keyboards cleared",
        )
        self.report["restore"]["guided_menus_invalidated"] = True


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
    work = Path.home() / "media-platform-acceptance" / ("guided-" + secrets.token_hex(8))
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
                "acceptance_guided.py",
                "acceptance_sequences.py",
                "acceptance_phase2.py",
                "acceptance_assistant.py",
                "acceptance_platform.py",
            )
        },
    )
    a = Acceptance(work, report)
    suite = GuidedSequences(a, report)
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
            suite.bot.close()
        report["duration_seconds"] = round(time.monotonic() - started, 2)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
    raise SystemExit(0 if report["status"] == "passed" else 1)


if __name__ == "__main__":
    main()
