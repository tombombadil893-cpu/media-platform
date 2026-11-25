# Milestone 1.2 operating guide

The foundation contains the API, local administration CLI, PostgreSQL migrations, accounts, profiles, audit events and durable worker. [Milestone 1.3](catalogue.md) adds catalogue matching, [Milestone 1.4](planning.md) adds policies/plans, [Milestone 1.5](downloads.md) adds HTTP execution and safe import, and [Milestone 1.6](tracking.md) adds configured provider polling, watchlists and notifications. The worker handles diagnostics, HTTP/torrent child processes, torrent cleanup, provider polling and watch reconciliation. No provider or download origin is enabled by installation. [Milestone 1.7](torrents-and-batches.md) adds torrents, batches and monitoring modes. Graphical clients remain later phases.

## Installed development service

The Windows checkout is the source of truth. The application runs from a built wheel on the Linux filesystem in `MediaPlatform-Dev`, with its own isolated virtual environment. Source edits do not automatically modify the installed services.

| Item | Location |
|---|---|
| HTTP readiness | `http://127.0.0.1:8765/health/ready` inside WSL |
| API / worker units | `media-platform-api.service`, `media-platform-worker.service` |
| Release | `/opt/media-platform/releases/<wheel-sha256-prefix>/` |
| Active release symlink | `/opt/media-platform/current` |
| Configuration | `/etc/media-platform/config.toml` |
| Private runtime directory | `/var/lib/media-platform` |
| Database / OS account | `media_platform` / `media-platform` |
| Development Python | `/home/media-dev/.venvs/media-platform/bin/python` |

Both services use the unprivileged `media-platform` account. PostgreSQL authenticates that account over its local Unix socket using peer authentication; no database password is installed. The database role cannot create roles/databases, bypass row security, replicate, or act as a superuser. The units restrict filesystem writes, privileges and memory and restart failed processes. WSL and Windows sleep still interrupt availability.

From PowerShell, enter the designated distribution as root for local administration:

```powershell
wsl.exe -d MediaPlatform-Dev -u root
```

Then, inside Ubuntu:

```bash
systemctl status media-platform-api media-platform-worker --no-pager
journalctl -u media-platform-api -u media-platform-worker --since '10 minutes ago' --no-pager
runuser -u media-platform -- env MEDIA_CONFIG=/etc/media-platform/config.toml /opt/media-platform/current/venv/bin/media-platform status
```

No default administrator or password is created. To set your own first login locally:

```bash
runuser -u media-platform -- env MEDIA_CONFIG=/etc/media-platform/config.toml /opt/media-platform/current/venv/bin/media-platform bootstrap-admin tombo
```

The terminal prompts for and confirms a hidden password (12–256 characters). Do not put passwords in command arguments or shell history. Usernames contain 3–64 lowercase letters, digits, dots, underscores or hyphens, starting with a letter or digit. A second bootstrap is rejected. Administrators can create further accounts through the API. Local recovery uses `reset-password USERNAME` with the same hidden prompt and revokes all of that user's sessions. Windows administrator/root access is a trusted host-administration boundary.

To queue a new diagnostic:

```bash
runuser -u media-platform -- env MEDIA_CONFIG=/etc/media-platform/config.toml /opt/media-platform/current/venv/bin/media-platform enqueue-ping --key manual-check-001
```

Reusing a key with identical arguments returns the existing job. Use a fresh key for a new execution. There is no retry button that silently re-executes a completed job.

## API contract

All application routes use `/api/v1`. Login returns an opaque bearer token, expiry and safe account details. Send the token in `Authorization: Bearer TOKEN`; never in a URL. Only its SHA-256 digest is stored. Passwords use Argon2id. Sessions expire after 24 hours by default and can be revoked immediately. Password changes revoke all sessions; disabling an account revokes its sessions and prevents new logins.

| Routes | Access / behavior |
|---|---|
| `GET /health/live`, `GET /health/ready` | Unauthenticated process / database-schema health |
| `POST /auth/login` | JSON `username`, `password`; IP and account rate limits |
| `GET /auth/me`, `GET /auth/sessions` | Current account and own sessions |
| `POST /auth/logout`, `DELETE /auth/sessions/{id}` | Revoke current / own selected session |
| `POST /auth/password` | `current_password`, `new_password`; revokes every session |
| `POST /users`, `GET /users`, `PATCH /users/{id}` | Admin account creation/listing and `active` status; cannot disable self |
| `POST /profiles`, `GET /profiles`, `GET /profiles/{id}` | Own creation and explicitly authorized profiles only |
| `PUT /profiles/{id}` | Owner-only full preference update; include latest `version` |
| `PUT` / `DELETE /profiles/{id}/members/{user_id}` | Owner grants/revokes read access; owner membership cannot be removed |
| `POST /jobs` | Admin; `Idempotency-Key` header required; only `maintenance.ping` |
| `GET /jobs`, `GET /jobs/{id}`, `GET /jobs/{id}/attempts` | Admin job state and sanitized attempt history |
| `POST /jobs/{id}/cancel` | Admin diagnostic cancellation; HTTP/torrent jobs use download controls; provider/tracker jobs use feed/watch enable controls |
| `GET /workers`, `GET /audit-events` | Admin operational heartbeat/audit visibility |

List routes for users, profiles, jobs and audit events accept `limit` (1–100) and `offset`. Session lists show the most recent 100 sessions. Profiles have separate anime-audio, other-audio and subtitle language preferences. Defaults are Russian anime audio and English other audio/subtitles; `subtitle_language: null` disables the subtitle preference. The planning policy engine inherits these preferences unless a category/title policy explicitly supplies a language. Sharing a profile grants read access; it does not share account credentials or imply permission to edit. Administrators do not automatically read private profiles through profile endpoints; their operational audit access includes profile IDs and membership actions.

Errors have `error.code`, `error.message` and `error.request_id`. Validation reports field locations/types without reflecting submitted values. Responses carry `Cache-Control: no-store` and a generated request ID. Requests have a 64 KiB body limit. Login and authenticated-request rate counters are shared in PostgreSQL, so restarting the API does not reset them. `429` responses include `Retry-After`. There is no browser cookie authentication or CORS permission in this milestone.

The service only binds loopback. API documentation is disabled unless `docs_enabled = true`; this enables local `/docs` and `/openapi.json`. LAN exposure awaits a trusted HTTPS reverse proxy, explicit LAN restrictions and forwarded-client-IP configuration. Never send login credentials over unencrypted LAN HTTP. Do not create router port forwards. Health checks can be made inside WSL without assuming Windows localhost forwarding works.

## Jobs and recovery

Enqueueing is transactional and unique per caller scope and idempotency key. Reusing a key with changed arguments returns `409`. PostgreSQL `FOR UPDATE SKIP LOCKED` allows multiple workers to claim different jobs. Each attempt has a fresh lease token, heartbeat and recorded outcome. A stale worker cannot finish or extend an expired/replaced attempt. Failures retry with bounded exponential delays until the attempt budget is exhausted; an expired final attempt becomes failed. Cancellation removes the lease so a worker stops at its next heartbeat. SIGTERM allows a configured grace period and requeues unfinished work; SIGKILL recovery waits for lease expiry.

This is **at-least-once execution**. Future download/import handlers must make their effects idempotent and persist their own recovery state. Database lease checks do not magically undo external effects. The diagnostic has no filesystem/network side effects. Torrent completion and deletion policy remains recorded in [decisions](decisions.md) and is implemented by [Milestone 1.7](torrents-and-batches.md).

JSON logs use static event names, request IDs, route templates, statuses and durations. They omit bodies, bearer tokens, query strings, passwords, raw exceptions and arbitrary extra fields. Database audit events record trusted identifiers/actions, not payloads or signed URLs. Automatic retention/cleanup of sessions, rate buckets, audit history, old releases and test clusters remains outstanding; currently these records are retained. Milestone 1.9 added backup/restore and compatible rollback, without automatic pruning.

## Reproduce development validation

Inside Ubuntu as `media-dev`:

```bash
cd '/mnt/c/Users/tombo/Documents/ChatGPT/Media Server'
python3 -m venv /home/media-dev/.venvs/media-platform
/home/media-dev/.venvs/media-platform/bin/python -m pip install -r requirements-dev.lock
/home/media-dev/.venvs/media-platform/bin/python -m pip install --no-deps -e .
/home/media-dev/.venvs/media-platform/bin/ruff check src tests tools/test_foundation.py tools/lock_dependencies.py tools/install_native.py tools/check_services.py
/home/media-dev/.venvs/media-platform/bin/mypy src/media_platform
/home/media-dev/.venvs/media-platform/bin/python tools/test_foundation.py --output .local/foundation-tests.json
```

The test runner creates a fresh peer-authenticated PostgreSQL 18 cluster under `/home/media-dev/media-platform-tests/run-*`, with no TCP listener. It checks migration upgrade/schema drift/downgrade/re-upgrade, proves foundation/catalogue/planning data survives, runs the tests, and stops the cluster in cleanup. Tests refuse any database not explicitly named `media_platform_test`. They exercise the foundation, catalogue, planning, actual HTTP/torrent transfers, media verification, import recovery, batch overlap, monitoring cutoffs and authorization. Generated media and temporary artifacts are retained under the run directory on ext4; a bounded cross-filesystem test uses and cleans its own temporary directory on `/dev/shm`. To run a targeted subset, append `--pytest-args tests/test_downloads.py -x` to the runner command.

## Build and install

Build as `media-dev`:

```bash
cd '/mnt/c/Users/tombo/Documents/ChatGPT/Media Server'
/home/media-dev/.venvs/media-platform/bin/python -m build --wheel --outdir /home/media-dev/media-platform-builds .
```

Install as root in the same named WSL distribution:

```bash
python3 '/mnt/c/Users/tombo/Documents/ChatGPT/Media Server/tools/install_native.py' --wheel /home/media-dev/media-platform-builds/media_platform-0.9.0-py3-none-any.whl
```

The installer expects Ubuntu 26.04, Python 3.14 with venv, a running native PostgreSQL 18 cluster, `/usr/bin/ffmpeg` plus `/usr/bin/ffprobe` from the native FFmpeg package, and Ubuntu's `python3-libtorrent` binding version 2.0.12.0. It records media-tool versions, installs pinned Python dependencies, validates them with `pip check`, installs the local wheel, applies packaged migrations, switches the release symlink and enables both services. Existing configuration and accounts are preserved. Incomplete release directories are retained and cause a clear refusal to retry until inspected. Dependencies are version-pinned, not hash-locked; package-index integrity and build provenance are not yet a release-signing system.

Configuration uses `MEDIA_CONFIG` for the TOML path. Matching `MEDIA_` environment variables override the file; `MEDIA_ALLOWED_HOSTS` uses a JSON array. Database URLs are secret fields. A systemd credential named `database-url` can supply a URL when the TOML file omits it; native peer authentication is the tested default. Unknown TOML fields and unsafe bind/path settings are rejected.

For a read-only check of installed services, run `tools/check_services.py --output REPORT.json` as root inside WSL. Its optional `--exercise-recovery` deliberately kills **only** the project worker and restarts the API; it refuses to run unless WSL has zero application accounts and no queued/running jobs. It creates a diagnostic job and checks that its attempt history changes from expired to succeeded.

Before any later schema upgrade with real data, take and verify a database backup. The initial migration's downgrade drops the foundation tables and is for disposable testing only. A code symlink rollback does not reverse a schema migration. The [operations guide](operations.md) documents the installed backup timer, separate-database restore and schema-compatible rollback. The [acceptance guide](acceptance.md) runs a complete workflow in an isolated database using the installed wheel.
