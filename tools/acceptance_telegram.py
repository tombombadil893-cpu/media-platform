"""Real installed API + Telegram CLI processes, using only a local simulated Bot API."""

import argparse
import hashlib
import json
import os
import secrets
import sys
import threading
import time
import traceback
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from acceptance_platform import Acceptance, require, wait_for

from media_platform import SCHEMA_REVISION, __version__


class Bot:
    def __init__(self):
        self.updates, self.sends, self.offsets = [], [], []
        bot = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                method = self.path.rsplit("/", 1)[-1]
                if method == "getMe":
                    result = {"id": 123456, "is_bot": True}
                elif method == "getWebhookInfo":
                    result = {"url": ""}
                elif method == "getUpdates":
                    bot.offsets.append(body["offset"])
                    result = [u for u in bot.updates if u["update_id"] >= body["offset"]]
                elif method == "sendMessage":
                    bot.sends.append(body)
                    result = {"message_id": len(bot.sends)}
                else:
                    self.send_error(404)
                    return
                data = json.dumps({"ok": True, "result": result}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.origin = f"http://127.0.0.1:{self.server.server_port}"

    def message(self, number, value):
        self.updates.append(
            {
                "update_id": number,
                "message": {
                    "message_id": number,
                    "date": int(time.time()),
                    "text": value,
                    "from": {"id": 111, "is_bot": False},
                    "chat": {"id": 111, "type": "private"},
                },
            }
        )

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if sys.platform != "linux" or os.getuid() == 0:
        raise SystemExit("Run as media-dev in MediaPlatform-Dev, using the installed Python.")
    for key in list(os.environ):
        if key.startswith("MEDIA_") or key == "CREDENTIALS_DIRECTORY":
            del os.environ[key]
    os.umask(0o077)
    base = Path.home() / "media-platform-acceptance"
    base.mkdir(mode=0o700, exist_ok=True)
    work = base / ("telegram-" + secrets.token_hex(8))
    work.mkdir(mode=0o700)
    require(not str(work.resolve()).startswith("/mnt/"), "Use private Linux runtime storage")
    report = {
        "timestamp": datetime.now(UTC).isoformat(),
        "application": __version__,
        "schema": SCHEMA_REVISION,
        "status": "failed",
        "work_directory": str(work),
        "environment": "MediaPlatform-Dev WSL; installed wheel; isolated PostgreSQL",
        "harness_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "shared_harness_sha256": hashlib.sha256(
            Path(__file__).with_name("acceptance_platform.py").read_bytes()
        ).hexdigest(),
    }
    acceptance = Acceptance(work, report)
    bot = Bot()
    started = time.monotonic()
    try:
        acceptance.prepare()
        before = acceptance.admin.call("GET", "/integrations")
        require(
            before["telegram"]["state"] == before["gemini"]["state"] == "disabled",
            "default connections disabled",
        )
        acceptance.stop(acceptance.api)
        secret = work / "telegram.token"
        secret.write_text("123456:" + secrets.token_urlsafe(32))
        secret.chmod(0o600)
        with acceptance.config.open("a") as config:
            config.write(
                "\n[telegram]\nenabled = true\npoll_seconds = 1\nallow_loopback_http = true\n"
            )
            config.write("base_url = " + json.dumps(bot.origin) + "\n")
            config.write("credential_file = " + json.dumps(str(secret)) + "\n")
        acceptance.api = acceptance.start("serve")
        wait_for("API configured with local fixture", acceptance.admin.ready, 45)
        profile = acceptance.admin.call("POST", "/profiles", {"name": "Local chat fixture"})["id"]
        challenge = acceptance.admin.call(
            "POST", f"/integrations/telegram/profiles/{profile}/pairing"
        )
        bot.message(1, "/link " + challenge["code"])
        process = acceptance.start("telegram")
        wait_for("real bot process pairs profile", lambda: len(bot.sends) == 1, 40)
        bot.message(2, "/downloads")
        wait_for("real process reads profile", lambda: len(bot.sends) == 2, 30)
        require(bot.sends[-1]["text"] == "No entries in this profile.", "profile reply")
        acceptance.stop(process)
        process = acceptance.start("telegram")
        bot.message(3, "/library")
        wait_for("polling cursor survives process restart", lambda: len(bot.sends) >= 3, 30)
        require(len(bot.sends) == 3, "restart did not duplicate a reply")
        bindings = acceptance.admin.call("GET", "/integrations/telegram/bindings")
        require(len(bindings) == 1 and bindings[0]["active"], "one active profile binding")
        acceptance.admin.call("DELETE", "/integrations/telegram/bindings/" + bindings[0]["id"])
        bot.message(4, "/downloads")
        wait_for(
            "unlinked update acknowledged", lambda: any(offset >= 5 for offset in bot.offsets), 30
        )
        require(len(bot.sends) == 3, "unlinked user received no further reply")
        receipts = acceptance.admin.call("GET", "/integrations/telegram/deliveries")
        require(
            len(receipts) == 3 and all(r["state"] == "sent" for r in receipts),
            "durable delivery receipts",
        )
        logs = "\n".join(p.read_text(errors="replace") for p in work.glob("*.log"))
        require(secret.read_text() not in logs and challenge["code"] not in logs, "log redaction")
        report.update(
            status="passed",
            default_connections_disabled=True,
            separate_api_and_bot_processes=True,
            pairing_and_profile_reads=True,
            process_restart_preserves_cursor=True,
            duplicate_replies=0,
            unlink_stops_replies=True,
            sent_receipts=3,
            logs_redacted=True,
            real_telegram_or_gemini_contacted=False,
        )
    except (Exception, KeyboardInterrupt) as error:
        (work / "failure-private.log").write_text(traceback.format_exc())
        report["failure_type"] = type(error).__name__
    finally:
        try:
            acceptance.close()
            bot.close()
        except Exception as error:
            report.update(status="failed", cleanup_failure_type=type(error).__name__)
        report["duration_seconds"] = round(time.monotonic() - started, 2)
        args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
    raise SystemExit(0 if report["status"] == "passed" else 1)


if __name__ == "__main__":
    main()
