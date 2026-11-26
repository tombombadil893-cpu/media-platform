"""Installed API/bot/download processes, original media and disposable PostgreSQL only."""

import argparse
import hashlib
import json
import os
import re
import secrets
import sys
import time
import traceback
from datetime import UTC, datetime, timedelta
from pathlib import Path

from acceptance_platform import Acceptance, require, wait_for
from acceptance_telegram import Bot

from media_platform import __version__
from media_platform.db import SCHEMA_REVISION


def workflow(a, bot, report):
    a.prepare()
    before = a.admin.call("GET", "/integrations")
    require(
        before["telegram"]["state"] == before["gemini"]["state"] == "disabled", "defaults disabled"
    )
    a.configure()
    a.stop(a.worker)
    title = str(a.rows("SELECT title_id FROM catalogue_episodes WHERE id=%s", (a.episode,))[0][0])
    for profile, watch, client in (
        (a.first, a.watch, a.admin),
        (a.second, a.strict_watch, a.member),
    ):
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
    require(a.counts()["transfers"] == 0, "pre-confirmation transfer count")
    # Publish the generated local resource through ordinary administrative APIs.
    record, revision = a.rows(
        "SELECT id, revision FROM source_records WHERE provider='owned-acceptance'"
    )[0]
    rows = a.rows("SELECT version FROM release_candidates WHERE record_id=%s", (record,))
    release = a.release | {
        "record_id": str(record),
        "observation_revision": revision,
        "mapping_version": 1,
        "episode_mapping_version": 1,
        "observed_at": datetime.now(UTC).isoformat(),
        "availability": "available",
    }
    if rows:
        release["version"] = rows[0][0]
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
    # Stop polling this announced-only fixture after publishing the reviewed version.
    feed = next(x for x in a.admin.call("GET", "/tracking/feeds") if x["id"] == a.feed)
    a.admin.call(
        "POST", f"/tracking/feeds/{a.feed}/state", {"version": feed["version"], "enabled": False}
    )
    a.stop(a.api)
    secret = a.work / "telegram.token"
    secret.write_text("123456:" + secrets.token_urlsafe(32))
    secret.chmod(0o600)
    with a.config.open("a") as config:
        config.write("\n[telegram]\nenabled = true\npoll_seconds = 1\nallow_loopback_http = true\n")
        config.write("base_url = " + json.dumps(bot.origin) + "\n")
        config.write("credential_file = " + json.dumps(str(secret)) + "\n")
    a.api = a.start("serve")
    wait_for("API ready", a.admin.ready, 45)
    pairing = a.admin.call("POST", f"/integrations/telegram/profiles/{a.first}/pairing")
    process = a.start("telegram")
    number = 0

    def command(value):
        nonlocal number
        number += 1
        previous = len(bot.sends)
        bot.message(number, value)
        wait_for("chat reply", lambda: len(bot.sends) > previous, 40)
        return bot.sends[-1]["text"]

    require("Profile linked" in command("/link " + pairing["code"]), "pairing")
    require(title in command("/search Original acceptance lighthouse"), "title discovery")
    require(a.episode in command("/title " + title), "episode selection")
    require(candidate["id"] in command("/options " + a.episode), "candidate options")
    review = command(f"/select {a.episode} {candidate['id']}")
    require(
        "Original acceptance lighthouse" in review and "1080p" in review, "human readable review"
    )
    require(a.counts()["transfers"] == 0, "review alone does not queue")
    confirm = re.search(r"/confirm [^\n]+", review).group()
    require("Download queued" in command(confirm), "explicit confirmation queues")
    a.stop(process)
    process = a.start("telegram")
    require("Download queued" in command(confirm), "replay after process restart reuses transfer")
    require(a.counts()["transfers"] == 1, "single transfer")
    require(
        "Existing download preserved" in command(f"/select {a.episode} {candidate['id']}"),
        "repeat selection",
    )
    a.worker = a.start("worker")
    transfer = wait_for(
        "generated media verified and imported",
        lambda: next((t for t in a.transfers() if t["state"] == "completed"), None),
        150,
    )
    a.stop(a.worker)
    # Drain any completion notification before testing request/reply ordering.
    wait_for(
        "bot inbox drained",
        lambda: (
            a.rows(
                "SELECT count(*) FROM telegram_events WHERE state IN ('pending','ready','sending')"
            )[0][0]
            == 0
        ),
        30,
    )
    require(transfer["id"] in command("/library"), "chat library receipt")
    require(a.watch in command("/watches"), "watch list")
    review = command(f"/watchmode {a.watch} 2 future_only")
    require(
        "future_only" in command(re.search(r"/approve [^\n]+", review).group()),
        "versioned watch mode",
    )
    review = command(f"/unwatch {a.watch} 3")
    require(
        "enabled False" in command(re.search(r"/approve [^\n]+", review).group()), "disable watch"
    )
    require(
        a.rows("SELECT automatic, enabled FROM watches WHERE id=%s", (a.watch,))[0]
        == (False, False),
        "automatic stays off",
    )
    a.stop(process)
    binding = next(x for x in a.admin.call("GET", "/integrations/telegram/bindings") if x["active"])
    a.admin.call("DELETE", "/integrations/telegram/bindings/" + binding["id"])
    before_count = len(bot.sends)
    number += 1
    bot.message(number, confirm)
    process = a.start("telegram")
    wait_for("unlinked command acknowledged", lambda: any(x >= number + 1 for x in bot.offsets), 30)
    require(len(bot.sends) == before_count, "revoked link cannot reply or acquire")
    require(a.counts()["transfers"] == a.counts()["library_assets"] == 1, "one import")
    asset = a.rows("SELECT sha256, relative_name FROM library_assets")[0]
    require(
        asset[0] == a.sha
        and hashlib.sha256((a.work / "library" / asset[1]).read_bytes()).hexdigest() == a.sha,
        "imported generated bytes match",
    )
    a.redaction()
    logs = "\n".join(p.read_text(errors="replace") for p in a.work.glob("*.log"))
    require(
        secret.read_text() not in logs and confirm.split()[-1] not in logs,
        "chat credential redaction",
    )
    report.update(
        status="passed",
        optional_connections_unconfigured_by_default=True,
        real_api_bot_and_download_worker=True,
        search_episode_and_candidate_selection=True,
        review_does_not_download=True,
        explicit_confirmation_imported_generated_media=True,
        duplicate_commands_and_restart_one_transfer=True,
        versioned_watch_controls=True,
        revoked_link_blocks_commands=True,
        library_sha256_verified=True,
        real_external_messages_or_media=False,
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
    work = base / ("acquisition-" + secrets.token_hex(8))
    work.mkdir(mode=0o700)
    require(not str(work.resolve()).startswith("/mnt/"), "private Linux storage")
    report = {
        "timestamp": datetime.now(UTC).isoformat(),
        "application": __version__,
        "schema": SCHEMA_REVISION,
        "status": "failed",
        "work_directory": str(work),
        "environment": "MediaPlatform-Dev WSL; installed wheel; isolated PostgreSQL",
        "harness_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
    }
    acceptance, bot = Acceptance(work, report), Bot()
    started = time.monotonic()
    try:
        workflow(acceptance, bot, report)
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
