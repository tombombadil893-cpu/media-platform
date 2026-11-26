"""Combined Phase 2 acceptance; installed processes, disposable DB and local fixtures only."""

import argparse
import contextlib
import hashlib
import json
import os
import re
import secrets
import socket
import sys
import threading
import time
import tomllib
import traceback
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from acceptance_assistant import Gemini, prepare_media
from acceptance_platform import Acceptance, port, require, wait_for
from pydantic import SecretStr

import media_platform
from media_platform import SCHEMA_REVISION, __version__
from media_platform.backup import create, restore_database, validate
from media_platform.config import Settings


class LocalBot:
    def __init__(self):
        self.updates, self.sends, self.attempts, self.calls = [], [], [], []
        self.mode, self.number = "normal", 0
        bot = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                method = self.path.rsplit("/", 1)[-1]
                bot.calls.append(method)
                if method == "getMe":
                    result = {"id": 123456, "is_bot": True}
                elif method == "getWebhookInfo":
                    result = {"url": ""}
                elif method == "getUpdates":
                    result = [u for u in bot.updates if u["update_id"] >= body["offset"]]
                elif method == "answerCallbackQuery":
                    result = True
                elif method == "sendMessage":
                    bot.attempts.append((time.monotonic(), bot.mode, body))
                    if bot.mode in {"rate_limit", "rate_limit_once"}:
                        if bot.mode == "rate_limit_once":
                            bot.mode = "normal"
                        data = json.dumps(
                            {"ok": False, "error_code": 429, "parameters": {"retry_after": 2}}
                        ).encode()
                        self.send_response(429)
                        self.send_header("Content-Length", str(len(data)))
                        self.end_headers()
                        self.wfile.write(data)
                        return
                    bot.sends.append(body)
                    if bot.mode == "uncertain_once":
                        bot.mode = "normal"
                        self.close_connection = True
                        with contextlib.suppress(OSError):
                            self.connection.shutdown(socket.SHUT_RDWR)
                        self.connection.close()
                        return
                    result = {"message_id": len(bot.sends)}
                else:
                    self.send_error(404)
                    return
                data = json.dumps({"ok": True, "result": result}).encode()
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

    def submit(self, text, chat=111):
        self.number += 1
        self.updates.append(
            {
                "update_id": self.number,
                "message": {
                    "message_id": self.number,
                    "date": int(time.time()),
                    "text": text,
                    "from": {"id": chat, "is_bot": False},
                    "chat": {"id": chat, "type": "private"},
                },
            }
        )
        return self.number

    def close(self):
        self.http.shutdown()
        self.http.server_close()
        self.thread.join(timeout=5)


class Phase2:
    def __init__(self, acceptance, bot, gemini, report):
        self.a, self.bot, self.gemini, self.report = acceptance, bot, gemini, report

    def receipt(self, number, dbname="acceptance"):
        rows = self.a.rows(
            "SELECT state FROM telegram_events WHERE event_key=%s",
            (f"update:{number}",),
            dbname=dbname,
        )
        return rows[0][0] if rows else None

    def command(self, text, chat=111, dbname="acceptance"):
        before = len(self.bot.sends)
        number = self.bot.submit(text, chat)
        wait_for("command delivery receipt", lambda: self.receipt(number, dbname) == "sent", 45)
        replies = [
            message["text"]
            for message in self.bot.sends[before:]
            if message["chat_id"] == chat and not message["text"].startswith("Media update:")
        ]
        require(len(replies) == 1, "one reply to this command")
        return replies[0]

    def prepare(self):
        a = self.a
        a.prepare()
        status = a.admin.call("GET", "/integrations")
        require(
            status["telegram"]["state"] == status["gemini"]["state"] == "disabled",
            "connections disabled by default",
        )
        self.title, self.candidate = prepare_media(a)
        self.other_title = a.admin.call(
            "POST",
            "/catalogue/titles",
            {
                "name": "Original acceptance lighthouse",
                "kind": "anime",
                "format": "series",
                "year": 2000,
            },
        )["id"]
        a.stop(a.api)
        self.bot_key, self.ai_key = a.work / "telegram.token", a.work / "gemini.key"
        self.bot_key.write_text("123456:" + secrets.token_urlsafe(32))
        self.ai_key.write_text(secrets.token_urlsafe(32))
        for path in (self.bot_key, self.ai_key):
            path.chmod(0o600)
        with a.config.open("a") as config:
            config.write(
                "\n[telegram]\nenabled=true\npoll_seconds=1\nallow_loopback_http=true\n"
                f"base_url={json.dumps(self.bot.origin)}\ncredential_file={json.dumps(str(self.bot_key))}\n"
                "\n[gemini]\nenabled=true\nallow_loopback_http=true\n"
                'model="original-fixture-model"\nmin_interval_seconds=1\n'
                f"base_url={json.dumps(self.gemini.origin)}\ncredential_file={json.dumps(str(self.ai_key))}\n"
            )
        a.api = a.start("serve")
        wait_for("configured API ready", a.admin.ready, 45)
        self.process = a.start("telegram")
        for profile, client, chat in ((a.first, a.admin, 111), (a.second, a.member, 222)):
            pairing = client.call("POST", f"/integrations/telegram/profiles/{profile}/pairing")
            require("Profile linked" in self.command("/link " + pairing["code"], chat), "pairing")

    def approved_control(self, command):
        before = self.a.rows(
            "SELECT id, version, enabled, monitoring_mode, automatic FROM watches ORDER BY id"
        )
        review = self.command(command)
        require("No change yet" in review, "control requires separate review")
        require(
            before
            == self.a.rows(
                "SELECT id, version, enabled, monitoring_mode, automatic FROM watches ORDER BY id"
            ),
            "review has no watch effects",
        )
        approval = re.search(r"/approve [^\n]+", review).group()
        self.a.stop(self.process)
        self.process = self.a.start("telegram")
        result = self.command(approval)
        after = self.a.rows(
            "SELECT id, version, enabled, monitoring_mode, automatic FROM watches ORDER BY id"
        )
        require(self.command(approval) == result, "duplicate approval returns durable receipt")
        require(
            after
            == self.a.rows(
                "SELECT id, version, enabled, monitoring_mode, automatic FROM watches ORDER BY id"
            ),
            "duplicate approval has no watch effects",
        )
        return result

    def download(self):
        a = self.a
        prompt = "Help me find the original lighthouse animation"
        require("/search" in self.command("/ask " + prompt), "explicit search proposal")
        require(
            a.rows("SELECT count(*) FROM download_plans")[0][0] == 0
            and a.counts()["transfers"] == 0,
            "search proposal creates no plan or transfer",
        )
        matches = self.command("/search Original acceptance lighthouse")
        require(
            self.title in matches and self.other_title in matches, "ambiguous titles kept separate"
        )
        require(a.episode in self.command("/title " + self.title), "explicit episode selection")
        require(
            "not_found"
            in self.command(
                "/proposal " + str(a.rows("SELECT id FROM assistant_turns")[0][0]), 222
            ),
            "other profile cannot read proposal",
        )
        strict = self.command(f"/select {a.episode} {self.candidate}", 222)
        require(
            "blocked" in strict and "/confirm" not in strict,
            "preferred DUB cannot fall back",
        )
        plans_before_ai = a.rows("SELECT count(*) FROM download_plans")[0][0]
        suggestion = self.command(f"/askep {a.episode} Suggest a Russian audio release")
        require(
            f"/select {a.episode} {self.candidate}" in suggestion, "eligible candidate proposal"
        )
        require(
            a.rows("SELECT count(*) FROM download_plans")[0][0] == plans_before_ai,
            "AI creates no plans",
        )
        require(a.counts()["transfers"] == 0, "AI creates no transfers")
        wire = json.dumps(self.gemini.requests)
        for private in (
            a.first,
            a.second,
            a.episode,
            self.candidate,
            a.password,
            a.secret,
            self.bot_key.read_text(),
            self.ai_key.read_text(),
        ):
            require(private not in wire, "minimal model context")
        proposal = str(
            a.rows("SELECT id FROM assistant_turns WHERE episode_id=%s", (a.episode,))[0][0]
        )
        a.stop(self.process)
        self.process = a.start("telegram")
        require(
            self.candidate in self.command("/proposal " + proposal), "proposal survives restart"
        )
        require(len(self.gemini.requests) == 2, "receipt read never calls model")
        review = self.command(f"/select {a.episode} {self.candidate}")
        self.confirm = re.search(r"/confirm [^\n]+", review).group()
        require(a.counts()["transfers"] == 0, "review alone cannot queue")
        require("Download queued" in self.command(self.confirm), "explicit confirmation")
        transfer = a.transfers()[0]
        a.transfer = transfer["id"]
        require("not_found" in self.command("/status " + a.transfer, 222), "profile isolation")
        cancellation = self.command(f"/cancel {a.transfer} {transfer['version']}")
        require(
            "No change yet" in cancellation and a.transfers()[0]["state"] == "queued",
            "cancel requires review",
        )
        cancellation = re.search(r"/approve [^\n]+", cancellation).group()
        require("not_found" in self.command(cancellation, 222), "approval cannot cross profiles")
        require(
            "paused" in self.command(f"/pause {a.transfer} {transfer['version']}"),
            "pause queued transfer",
        )
        require("Request stopped:" in self.command(cancellation), "stale cancellation rejected")
        require(a.transfers()[0]["state"] == "paused", "stale cancellation preserves transfer")
        require(
            "Request stopped:" in self.command(f"/resume {a.transfer} {transfer['version']}"),
            "stale control rejected",
        )
        transfer = a.transfers()[0]
        require(
            "queued" in self.command(f"/resume {a.transfer} {transfer['version']}"),
            "resume current version",
        )
        a.worker = a.start("worker")
        checkpoint = wait_for(
            "durable checkpoint",
            lambda: next(
                (r for r in a.transfers() if 0 < r["bytes_downloaded"] < r["size_bytes"]), None
            ),
            90,
        )
        children = [
            int(pid)
            for pid in Path(f"/proc/{a.worker.pid}/task/{a.worker.pid}/children")
            .read_text()
            .split()
        ]
        require(children, "live transfer child")
        a.worker.kill()
        a.worker.wait(timeout=10)

        def dead(pid):
            try:
                return Path(f"/proc/{pid}/stat").read_text().split(") ", 1)[1].startswith("Z")
            except FileNotFoundError:
                return True

        wait_for("child parent-death termination", lambda: all(dead(pid) for pid in children), 10)
        a.worker = a.start("worker")
        wait_for(
            "completed recovered import", lambda: a.transfers()[0]["state"] == "completed", 180
        )
        wait_for(
            "recovered job completion",
            lambda: (
                a.rows("SELECT state FROM jobs WHERE id=%s", (checkpoint["job_id"],))[0][0]
                == "succeeded"
            ),
            30,
        )
        require(any(offset > 0 for offset, _ in a.fixture.ranges), "actual HTTP range recovery")
        outcomes = [
            r["outcome"] for r in a.admin.call("GET", f"/jobs/{checkpoint['job_id']}/attempts")
        ]
        require(outcomes == ["expired", "succeeded"], "one recovered download job")
        asset = a.admin.call("GET", f"/downloads/{a.transfer}/asset")
        a.asset_path = a.work / "library" / asset["relative_name"]
        require(hashlib.sha256(a.asset_path.read_bytes()).hexdigest() == a.sha, "import hash")
        require(asset["media_report"]["decode_checked"], "full decode verified")
        a.stop(self.process)
        self.process = a.start("telegram")
        require("completed" in self.command(self.confirm), "confirmation replay after restart")
        require(a.counts()["transfers"] == a.counts()["library_assets"] == 1, "one asset/transfer")
        require(
            "enabled False" in self.approved_control(f"/watchmode {a.watch} 2 existing_and_future"),
            "mode edit keeps watch disabled",
        )
        require(
            "enabled True" in self.approved_control(f"/rewatch {a.watch} 3"),
            "explicit monitoring activation",
        )
        wait_for(
            "completion notification",
            lambda: any("Media update: download completed" in m["text"] for m in self.bot.sends),
            90,
        )
        notices = [m for m in self.bot.sends if "Media update: download completed" in m["text"]]
        require(
            len(notices) == 1 and notices[0]["chat_id"] == 111, "one owner-only completion notice"
        )
        require(
            a.rows("SELECT automatic FROM watches WHERE id=%s", (a.watch,))[0][0] is False,
            "watch remains notify-only",
        )
        wait_for(
            "deliveries drained",
            lambda: (
                a.rows(
                    "SELECT count(*) FROM telegram_events WHERE state IN ('pending','ready','sending')"
                )[0][0]
                == 0
            ),
            45,
        )
        self.report["workflow"] = dict(
            ambiguous_titles_explicit=True,
            strict_dub_and_profile_isolation=True,
            ai_creates_zero_plans_or_transfers=True,
            explicit_confirmation=True,
            versioned_pause_resume=True,
            parent_crash_child_stopped=True,
            checkpoint_bytes=checkpoint["bytes_downloaded"],
            range_resume=True,
            job_attempts=outcomes,
            verified_import=True,
            duplicate_confirmation_one_transfer=True,
            notify_only_watch=True,
            monitoring_review_restart_and_replay=True,
            cancellation_review_and_stale_rejection=True,
            completion_notices=1,
        )

    def chat_summaries(self):
        a = self.a
        require("database available" in self.command("/health", 222), "member health summary")
        storage = self.command("/storage")
        require("GiB" in storage and str(a.work) not in storage, "redacted administrator storage")
        require("forbidden" in self.command("/storage", 222), "member cannot read shared storage")
        require("No matching episodes" in self.command("/upcoming", 222), "empty profile snapshot")
        source, part = a.rows(
            "SELECT record_id, part_id FROM title_mappings WHERE title_id=%s", (self.title,)
        )[0]
        second = a.admin.call("POST", f"/catalogue/parts/{part}/episodes", {"number": 2})["id"]
        synopsis = "An original lighthouse keeper follows a signal across the sea. " * 30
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
        observation["synopses"] = [
            {
                "text": synopsis,
                "language": "en",
                "attribution": "Original acceptance fixture, written for this test.",
            }
        ]
        a.admin.call("POST", "/catalogue/observations", observation)
        resolution = a.admin.call("GET", f"/catalogue/sources/{source}/resolution")
        a.admin.call(
            "PUT",
            f"/catalogue/sources/{source}/episodes/episode-2/mapping",
            {
                "episode_id": second,
                "observation_revision": resolution["observation_revision"],
                "mapping_version": resolution["mapping_version"],
                "reason": "Original owned acceptance episode.",
            },
        )
        a.admin.call(
            "POST",
            "/planning/candidates",
            a.release
            | {
                "record_id": str(source),
                "source_episode_id": "episode-2",
                "release_id": "original-announced-2",
                "observation_revision": resolution["observation_revision"],
                "mapping_version": resolution["mapping_version"],
                "episode_mapping_version": 1,
                "observed_at": datetime.now(UTC).isoformat(),
            },
        )
        require(
            "No current reviewed" in self.command(f"/synopsis {self.title} reveal"),
            "unreviewed English hidden",
        )
        candidate = a.admin.call("GET", f"/catalogue/sources/{source}/synopses")[0]
        a.admin.call(
            "PUT",
            f"/catalogue/synopses/{candidate['id']}/review",
            {"review": "verified_english", "version": candidate["version"]},
        )
        hidden = self.command(f"/synopsis {self.title}")
        require("hidden" in hidden and "keeper" not in hidden, "spoiler default")
        pages = [
            self.command(f"/synopsis {self.title} reveal {offset}")
            for offset in range(0, len(synopsis.strip()), 1200)
        ]
        recovered = "".join(
            page.split("synopsis\n", 1)[1].split("\nSource:", 1)[0] for page in pages
        )
        require(recovered == synopsis.strip(), "full synopsis without truncation")
        require(
            all(
                "Original acceptance fixture" in page and len(page.encode("utf-16-le")) // 2 < 4096
                for page in pages
            ),
            "attributed bounded pages",
        )
        wait_for(
            "announced episode reconciled",
            lambda: (
                a.rows(
                    "SELECT count(*) FROM tracking_episodes WHERE watch_id=%s AND episode_id=%s AND status='announced'",
                    (a.watch, second),
                )[0][0]
                == 1
            ),
            90,
        )
        missing, upcoming = self.command("/missing"), self.command("/upcoming")
        require(
            second in missing
            and second in upcoming
            and "Last checked" in upcoming
            and "release dates are not supplied" in upcoming,
            "timestamped missing and announced views",
        )
        require(second not in self.command("/missing", 222), "episode snapshot profile isolation")
        require(
            a.counts()["transfers"] == a.counts()["library_assets"] == 1,
            "summaries create no downloads",
        )
        self.report["chat_summaries"] = dict(
            health=True,
            admin_storage_redacted=True,
            member_storage_forbidden=True,
            synopsis_review_and_spoilers=True,
            synopsis_complete_pagination=True,
            missing_upcoming_profile_scoped=True,
            snapshots_labelled=True,
            no_extra_transfers=True,
        )

    def failures(self):
        a, bot = self.a, self.bot
        self.gemini.mode = "outage"
        require(
            "gemini_unavailable" in self.command("/ask Find another original story"),
            "fixed model outage",
        )
        require(a.transfer in self.command("/library"), "ordinary controls survive outage")
        require(len(self.gemini.requests) == 3, "no automatic model retry")
        bot.mode = "rate_limit_once"
        before = len(bot.attempts)
        require(a.transfer in self.command("/downloads"), "rate-limited reply eventually delivered")
        attempts = bot.attempts[before:]
        require(
            len(attempts) == 2 and attempts[1][0] - attempts[0][0] >= 1.9, "Retry-After respected"
        )
        bot.mode = "uncertain_once"
        before = len(bot.attempts)
        number = bot.submit("/library")
        wait_for("uncertain delivery durable", lambda: self.receipt(number) == "uncertain", 45)
        require(len(bot.attempts) == before + 1, "single uncertain send attempt")
        a.stop(self.process)
        self.process = a.start("telegram")
        require(
            a.transfer in self.command("/status " + a.transfer), "ordinary control after restart"
        )
        require(len(bot.attempts) == before + 2, "uncertain send not replayed")
        bindings = a.member.call("GET", "/integrations/telegram/bindings")
        a.member.call("DELETE", "/integrations/telegram/bindings/" + bindings[0]["id"])
        sent = len(bot.sends)
        number = bot.submit("/downloads", 222)
        wait_for(
            "revoked update consumed",
            lambda: a.rows('SELECT max("offset") FROM telegram_states')[0][0] > number,
            30,
        )
        require(len(bot.sends) == sent, "revoked chat receives no reply")
        require(
            len([m for m in bot.sends if "Media update: download completed" in m["text"]]) == 1,
            "restart never duplicated completion notice",
        )
        self.report["failures"] = dict(
            model_outage_ordinary_controls_work=True,
            model_calls=3,
            no_automatic_model_retries=True,
            bot_retry_after_respected=True,
            uncertain_delivery_not_replayed=True,
            revoked_profile_silent=True,
        )

    def restore(self):
        a, bot = self.a, self.bot
        a.stop(a.worker)
        bot.mode = "rate_limit"
        before = len(bot.attempts)
        number = bot.submit("/library")
        wait_for(
            "queued unsent reply",
            lambda: len(bot.attempts) > before and self.receipt(number) == "ready",
            45,
        )
        a.stop(self.process)
        a.stop(a.api)
        bot.mode = "normal"
        settings = Settings(**tomllib.loads(a.config.read_text()))
        parent = a.work / "backups"
        parent.mkdir(mode=0o700)
        receipt = create(settings, a.config, parent, Path(sys.prefix).parent)
        bundle = Path(receipt["backup"])
        validate(bundle)
        target_url = f"postgresql+psycopg:///acceptance_restored?host={a.socket}"
        target = settings.model_copy(update={"database_url": SecretStr(target_url)})
        restored = restore_database(bundle, target)
        require(
            restored["counts"]["assets"] == 1 and restored["counts"]["profiles"] == 2,
            "restored data",
        )
        for table, predicate in (
            ("auth_sessions", "revoked_at IS NULL"),
            ("telegram_bindings", "revoked_at IS NULL"),
            ("telegram_states", "NOT suspended"),
            ("assistant_control", "NOT suspended"),
            ("assistant_turns", "state <> 'invalidated' OR proposal <> '{}'::jsonb"),
            (
                "chat_actions",
                "state <> 'invalidated' OR token_hash IS NOT NULL OR result IS NOT NULL",
            ),
            ("telegram_events", "state IN ('pending','ready','sending')"),
            ("watches", "enabled"),
            ("provider_feeds", "enabled"),
        ):
            require(
                a.rows(
                    f"SELECT count(*) FROM {table} WHERE {predicate}", dbname="acceptance_restored"
                )[0][0]
                == 0,
                "restored quarantine: " + table,
            )
        require(
            self.receipt(number, "acceptance_restored") == "dropped",
            "unsent reply dropped on restore",
        )
        require(self.receipt(number) == "ready", "source database unmodified")
        for query in (
            "SELECT id, owner_id, name FROM profiles ORDER BY id",
            "SELECT profile_id, scope, rules FROM profile_policies ORDER BY profile_id, scope",
            "SELECT id, profile_id, state, asset_id FROM transfers ORDER BY id",
            "SELECT id, sha256, size_bytes FROM library_assets ORDER BY id",
            "SELECT id, profile_id, kind FROM notifications ORDER BY id",
        ):
            require(
                a.rows(query) == a.rows(query, dbname="acceptance_restored"), "exact data preserved"
            )
        restore_port = port()
        config = a.work / "restored.toml"
        config.write_text(
            a.config.read_text()
            .replace(json.dumps(a.values["database_url"]), json.dumps(target_url), 1)
            .replace(f"api_port = {a.api_port}", f"api_port = {restore_port}", 1)
        )
        config.chmod(0o600)
        a.start("serve", config)
        client = a.client(restore_port)
        client.token = a.admin.token
        client.call("GET", "/auth/me", expected={401})
        client.token = None
        client.login("acceptance-admin", a.password)
        bot_calls, model_calls = len(bot.calls), len(self.gemini.requests)
        restored_bot = a.start("telegram", config)
        wait_for("restored bot refuses to run", lambda: restored_bot.poll() is not None, 30)
        require(
            restored_bot.returncode != 0 and len(bot.calls) == bot_calls,
            "restore blocks bot before network",
        )
        status, body = client.request(
            "POST",
            f"/api/v1/assistant/profiles/{a.first}/proposals",
            {"message": "Find an original title"},
            {
                "Authorization": "Bearer " + client.token,
                "Idempotency-Key": "restored-explicit-request",
            },
        )
        require(
            status == 409
            and json.loads(body)["error"]["code"] == "assistant_restore_review_required",
            "restore blocks assistant",
        )
        require(len(self.gemini.requests) == model_calls, "no model network before review")
        require(
            client.call("GET", "/integrations")["gemini"]["restore_review_required"],
            "restore status visible",
        )
        client.call("POST", "/integrations/telegram/reactivate", {"confirm": True})
        client.call("POST", "/integrations/gemini/reactivate", {"confirm": True})
        require(
            len(bot.calls) == bot_calls and len(self.gemini.requests) == model_calls,
            "review itself performs no network",
        )
        require(
            all(not b["active"] for b in client.call("GET", "/integrations/telegram/bindings")),
            "reactivation does not revive old bindings",
        )
        self.gemini.mode = "normal"
        self.process = a.start("telegram", config)
        pairing = client.call("POST", f"/integrations/telegram/profiles/{a.first}/pairing")
        require(
            "Profile linked"
            in self.command("/link " + pairing["code"], dbname="acceptance_restored"),
            "fresh pairing required",
        )
        require(
            a.transfer in self.command("/library", dbname="acceptance_restored"),
            "restored history through chat",
        )
        require(
            "/search" in self.command("/ask Find an original title", dbname="acceptance_restored"),
            "new explicit request after review",
        )
        require(len(self.gemini.requests) == model_calls + 1, "only fresh model request sent")
        a.stop(self.process)
        require(
            hashlib.sha256(a.asset_path.read_bytes()).hexdigest() == a.sha, "source media preserved"
        )
        self.report["restore"] = dict(
            backup_validated=True,
            profiles_policies_history_preserved=True,
            source_database_and_media_untouched=True,
            old_sessions_revoked=True,
            unsent_reply_dropped=True,
            assistant_proposals_invalidated=True,
            chat_actions_invalidated=True,
            both_integrations_blocked_before_network=True,
            explicit_review_then_fresh_pairing=True,
            fresh_request_only=True,
            automatic_work_disabled=True,
        )

    def redaction(self):
        a = self.a
        a.redaction()
        logs = "\n".join(p.read_text(errors="replace") for p in a.work.glob("*.log"))
        records = "".join(
            str(a.rows(query, dbname=dbname))
            for dbname in ("acceptance", "acceptance_restored")
            for query in (
                "SELECT row_to_json(t) FROM assistant_turns t",
                "SELECT payload, reply FROM telegram_events",
            )
        )
        for secret in (
            self.bot_key.read_text(),
            self.ai_key.read_text(),
            self.confirm.split()[-1],
            "Help me find the original lighthouse animation",
        ):
            require(secret not in logs + records, "credentials/prompts/confirmation token redacted")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True, type=Path)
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
    work = Path.home() / "media-platform-acceptance" / ("phase2-" + secrets.token_hex(8))
    work.mkdir(mode=0o700, parents=True)
    require(not str(work.resolve()).startswith("/mnt/"), "private Linux storage")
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
                "acceptance_phase2.py",
                "acceptance_assistant.py",
                "acceptance_platform.py",
            )
        },
    )
    acceptance, bot, gemini = Acceptance(work, report), LocalBot(), Gemini()
    suite = Phase2(acceptance, bot, gemini, report)
    started = time.monotonic()
    try:
        for step in (
            suite.prepare,
            suite.download,
            suite.chat_summaries,
            suite.failures,
            suite.restore,
            suite.redaction,
        ):
            step()
            print(json.dumps({"stage": step.__name__, "status": "passed"}), flush=True)
        report["status"] = "passed"
    except (Exception, KeyboardInterrupt) as error:
        (work / "failure-private.log").write_text(traceback.format_exc())
        report["failure_type"] = type(error).__name__
    finally:
        for cleanup in (acceptance.close, bot.close, gemini.close):
            try:
                cleanup()
            except Exception as error:
                report.update(status="failed", cleanup_failure_type=type(error).__name__)
        report["duration_seconds"] = round(time.monotonic() - started, 2)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
    raise SystemExit(0 if report["status"] == "passed" else 1)


if __name__ == "__main__":
    main()
