"""Restore a real private metadata backup into an isolated WSL PostgreSQL cluster."""

import argparse
import json
import os
import platform
import pwd
import shlex
import subprocess
import uuid
from pathlib import Path

from pydantic import SecretStr

from media_platform import SCHEMA_REVISION
from media_platform.backup import PG, restore_database, sql, validate
from media_platform.config import load_settings


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if os.geteuid() != 0 or "microsoft" not in platform.release().lower():
        raise SystemExit("This acceptance helper requires root inside MediaPlatform-Dev WSL.")
    settings = load_settings()
    validate(args.bundle)
    owner = pwd.getpwnam("media-dev")
    work = Path(owner.pw_dir) / "media-platform-restores" / ("run-" + uuid.uuid4().hex)
    work.parent.mkdir(mode=0o700, exist_ok=True)
    os.chown(work.parent, owner.pw_uid, owner.pw_gid)
    work.mkdir(mode=0o700)
    os.chown(work, owner.pw_uid, owner.pw_gid)
    socket = work / "socket"
    socket.mkdir(mode=0o700)
    os.chown(socket, owner.pw_uid, owner.pw_gid)

    def run(*command):
        return subprocess.run(
            list(command),
            user=owner.pw_uid,
            group=owner.pw_gid,
            extra_groups=[],
            check=True,
            capture_output=True,
            text=True,
            cwd=work,
            timeout=120,
        )

    data = work / "pgdata"
    run(
        str(PG / "initdb"),
        "-D",
        str(data),
        "-A",
        "peer",
        "-U",
        owner.pw_name,
        "--no-locale",
        "--encoding=UTF8",
    )
    options = shlex.join(["-c", "listen_addresses=", "-c", f"unix_socket_directories={socket}"])
    run(
        str(PG / "pg_ctl"),
        "-D",
        str(data),
        "-o",
        options,
        "-l",
        str(work / "postgres.log"),
        "-w",
        "start",
    )
    report = {}
    try:
        run(str(PG / "createdb"), "-h", str(socket), "restore_validation")
        target = settings.model_copy(
            update={
                "database_url": SecretStr(
                    f"postgresql+psycopg://{owner.pw_name}@/restore_validation?host={socket}"
                )
            }
        )
        report = restore_database(args.bundle, target)
        expected = json.loads(
            sql(
                settings,
                "SELECT json_build_object('users',(SELECT count(*) FROM users),'profiles',(SELECT count(*) FROM profiles),'policies',(SELECT count(*) FROM profile_policies),'watches',(SELECT count(*) FROM watches),'assets',(SELECT count(*) FROM library_assets));",
            )
        )
        assert all(report["counts"][key] == value for key, value in expected.items())
        assert sql(target, "SELECT count(*) FROM pg_constraint WHERE NOT convalidated;") == "0"
        assert sql(target, "SELECT count(*) FROM provider_feeds WHERE enabled;") == "0"
        assert sql(target, "SELECT count(*) FROM watches WHERE enabled;") == "0"
        if int(SCHEMA_REVISION.split("_")[0]) >= 11:
            assert sql(target, "SELECT suspended FROM assistant_control WHERE id=1;") == "t"
            assert (
                sql(
                    target,
                    "SELECT count(*) FROM assistant_turns WHERE state <> 'invalidated' OR proposal <> '{}'::jsonb;",
                )
                == "0"
            )
            report["assistant_quarantined"] = True
        if int(SCHEMA_REVISION.split("_")[0]) >= 12:
            assert (
                sql(
                    target,
                    "SELECT count(*) FROM chat_actions WHERE state <> 'invalidated' OR token_hash IS NOT NULL OR result IS NOT NULL;",
                )
                == "0"
            )
            report["chat_actions_invalidated"] = True
        if int(SCHEMA_REVISION.split("_")[0]) >= 13:
            assert (
                sql(
                    target,
                    "SELECT count(*) FROM download_batches WHERE sequential AND NOT sequence_suspended;",
                )
                == "0"
            )
            report["sequences_suspended"] = True
        if int(SCHEMA_REVISION.split("_")[0]) >= 14:
            assert (
                sql(
                    target,
                    "SELECT count(*) FROM chat_menus WHERE token_hash IS NOT NULL OR options <> '[]'::jsonb OR results <> '{}'::jsonb",
                )
                == "0"
            )
            assert (
                sql(target, "SELECT count(*) FROM telegram_events WHERE markup IS NOT NULL") == "0"
            )
            report["guided_menus_invalidated"] = True
        if int(SCHEMA_REVISION.split("_")[0]) >= 16:
            assert (
                sql(
                    target,
                    "SELECT count(*) FROM metadata_snapshots WHERE document <> '{}'::jsonb OR expires_at > clock_timestamp();",
                )
                == "0"
            )
            assert sql(target, "SELECT count(*) FROM metadata_documents;") == sql(
                settings, "SELECT count(*) FROM metadata_documents;"
            )
            report["metadata_approvals_invalidated"] = True
            report["metadata_documents_preserved"] = True
        if int(SCHEMA_REVISION.split("_")[0]) >= 17:
            assert sql(target, "SELECT count(*) FROM transfer_notices;") == sql(
                settings, "SELECT count(*) FROM transfer_notices;"
            )
            report["transfer_notice_receipts_preserved"] = True
        if int(SCHEMA_REVISION.split("_")[0]) >= 18:
            assert (
                sql(target, "SELECT count(*) FROM playback_sessions WHERE closed_at IS NULL;")
                == "0"
            )
            assert (
                sql(
                    target,
                    "SELECT count(*) FROM viewing_progress WHERE active_session_id IS NOT NULL;",
                )
                == "0"
            )
            for table in ("title_preferences", "viewing_progress"):
                assert sql(target, f"SELECT count(*) FROM {table};") == sql(
                    settings, f"SELECT count(*) FROM {table};"
                )
            report["viewing_history_preserved_players_closed"] = True
        report.update(
            status="passed",
            isolated_cluster=True,
            source_counts_preserved=True,
            all_constraints_valid=True,
            source_database_untouched=True,
            work_directory=str(work),
            backup=str(args.bundle),
        )
    finally:
        run(str(PG / "pg_ctl"), "-D", str(data), "-m", "fast", "-w", "stop")
        report["temporary_postgres_stopped"] = True
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
