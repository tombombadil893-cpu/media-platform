"""Check native services. Optional destructive process test is restricted to the empty WSL dev DB."""

import argparse
import datetime
import json
import os
import platform
import subprocess
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

API = "media-platform-api.service"
WORKER = "media-platform-worker.service"


def run(*args, **kwargs):
    return subprocess.run(args, check=True, text=True, capture_output=True, **kwargs).stdout.strip()


def sql(query):
    return run(
        "/usr/sbin/runuser",
        "-u",
        "postgres",
        "--",
        "/usr/bin/psql",
        "-X",
        "-A",
        "-t",
        "-v",
        "ON_ERROR_STOP=1",
        "-d",
        "media_platform",
        input=query,
    )


def request(path):
    try:
        with urllib.request.urlopen("http://127.0.0.1:8765" + path, timeout=3) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as exc:
        return exc.code, json.load(exc)


def await_ready():
    for _ in range(45):
        try:
            status, data = request("/health/ready")
            if status == 200:
                return data
        except OSError:
            pass
        time.sleep(1)
    raise RuntimeError("API did not become ready")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--exercise-recovery", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if os.geteuid() != 0:
        raise SystemExit("Run as root inside the named WSL development distribution.")
    report = {"timestamp": datetime.datetime.now(datetime.UTC).isoformat(), "api": await_ready()}
    assert request("/api/v1/users")[0] == 401
    report["unauthenticated_admin_route"] = 401
    report["services"] = {
        name: {
            "active": run("systemctl", "is-active", name),
            "enabled": run("systemctl", "is-enabled", name),
            "user": run("systemctl", "show", name, "--property=User", "--value"),
            "protect_system": run("systemctl", "show", name, "--property=ProtectSystem", "--value"),
            "no_new_privileges": run(
                "systemctl", "show", name, "--property=NoNewPrivileges", "--value"
            ),
        }
        for name in (API, WORKER)
    }
    assert all(
        value["user"] == "media-platform"
        and value["active"] == "active"
        and value["enabled"] == "enabled"
        for value in report["services"].values()
    )
    role = sql(
        "SELECT rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls FROM pg_roles WHERE rolname = 'media-platform';"
    )
    assert role == "f"
    report["database_role_unprivileged"] = True
    report["schema_revision"] = sql("SELECT version_num FROM alembic_version;")
    report["users"] = int(sql("SELECT count(*) FROM users;"))
    listeners = run("ss", "-H", "-ltn")
    report["api_listener"] = [
        line.split()[3] for line in listeners.splitlines() if ":8765 " in line
    ]
    assert report["api_listener"] == ["127.0.0.1:8765"]
    if args.exercise_recovery:
        if "microsoft" not in platform.release().lower() or report["users"] != 0:
            raise SystemExit("Recovery exercise requires WSL with no application accounts.")
        if sql("SELECT count(*) FROM jobs WHERE state IN ('queued','running');") != "0":
            raise SystemExit("Other work is queued; refusing to interrupt the worker.")
        key = "systemd-recovery-" + uuid.uuid4().hex
        job_id = uuid.UUID(
            run(
                "/usr/sbin/runuser",
                "-u",
                "media-platform",
                "--",
                "/usr/bin/env",
                "MEDIA_CONFIG=/etc/media-platform/config.toml",
                "/opt/media-platform/current/venv/bin/media-platform",
                "enqueue-ping",
                "--key",
                key,
                "--delay",
                "12",
            )
        )

        def job_state():
            return sql(f"SELECT state FROM jobs WHERE id = '{job_id}';")

        deadline = time.monotonic() + 30
        while job_state() != "running":
            if time.monotonic() > deadline:
                raise RuntimeError("Worker did not claim the diagnostic")
            time.sleep(0.25)
        before = run("systemctl", "show", WORKER, "--property=MainPID", "--value")
        run("systemctl", "kill", "--kill-whom=main", "--signal=SIGKILL", WORKER)
        deadline = time.monotonic() + 90
        while job_state() != "succeeded":
            if time.monotonic() > deadline:
                raise RuntimeError("Diagnostic did not recover")
            time.sleep(1)
        after = run("systemctl", "show", WORKER, "--property=MainPID", "--value")
        assert before != after and after != "0"
        outcomes = sql(
            f"SELECT outcome FROM job_attempts WHERE job_id = '{job_id}' ORDER BY number;"
        ).splitlines()
        assert outcomes == ["expired", "succeeded"]
        report["worker_sigkill_recovery"] = {
            "job_id": str(job_id),
            "attempt_outcomes": outcomes,
            "pid_changed": True,
        }
        run("systemctl", "restart", API)
        report["api_service_restart"] = await_ready()
    report["completed_diagnostics"] = int(
        sql("SELECT count(*) FROM jobs WHERE kind = 'maintenance.ping' AND state = 'succeeded';")
    )
    report["status"] = "passed"
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
