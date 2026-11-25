# Milestone 1.2 — backend foundation

Completed and validated in `MediaPlatform-Dev` on 23 November 2026. This is development acceptance on Ubuntu 26.04.1 under WSL 2, not validation of the unavailable HP ProLiant Gen8. Phase 1 remains in progress; the next milestone is 1.3, catalogue and matching.

## Delivered

- Packaged Python application with a versioned FastAPI API and local CLI; TOML/environment configuration, secret fields and validated limits.
- PostgreSQL schema and immutable Alembic migration for users, sessions, profiles/memberships, audit events, rate counters, jobs/attempts and worker heartbeats.
- Argon2id passwords, opaque revocable sessions, password recovery, administrator/member roles and account deactivation. No default administrator or password was created.
- Explicit profile access and owner-only changes/sharing; version checks prevent stale preference writes. Anime audio, other audio and subtitle preferences are separate.
- Durable jobs with concurrent claims, idempotency conflict detection, leases, heartbeats, bounded retries, cancellation, attempt history and process-crash recovery.
- Separate API and worker systemd units running under an unprivileged OS account. PostgreSQL uses local peer authentication. Both services start automatically with the distribution.
- Structured logs and audit events that omit request bodies, tokens, passwords, query strings and raw exception details.
- Pinned runtime/development dependencies, built-wheel installation, reproducible isolated PostgreSQL tests and an [operating guide](foundation.md).

## Acceptance evidence

| Check | Observed result | Evidence |
|---|---|---|
| Authentication and profiles | Login, hashed storage, expiry/revocation, password changes, access controls, private/shared profiles and version conflicts passed | [Automated suite](evidence/foundation-tests.json) |
| Duplicate and concurrent work | Repeated enqueue returns one job, changed arguments conflict, concurrent workers claim distinct jobs | [Automated suite](evidence/foundation-tests.json) |
| Worker recovery | Stale attempts cannot complete; expiry, retry exhaustion, cancellation, graceful shutdown and actual child-process SIGKILL recovery passed | [Automated suite](evidence/foundation-tests.json) |
| Migrations | Fresh upgrade, model/schema comparison, downgrade and re-upgrade passed in a disposable database | [Automated suite](evidence/foundation-tests.json) |
| Test total | **25 passed**, final run 49.73 seconds; temporary PostgreSQL shut down cleanly | [Automated suite](evidence/foundation-tests.json) |
| Static and package checks | Ruff passed, mypy passed for 14 modules, dependency consistency passed, 19 installed package files matched source, OpenAPI generated | [Checks](evidence/foundation-checks.json) |
| Native installation | Built wheel installed into isolated release environment; API ready and both units active | [Installation](evidence/foundation-install.json) |
| systemd crash handling | Worker deliberately killed during a diagnostic; systemd restarted it; attempt history became `expired`, `succeeded`; API service restart passed | [Service exercise](evidence/foundation-services.json) |
| Distribution restart | Only `MediaPlatform-Dev` terminated and restarted; both enabled units returned, schema and completed diagnostic persisted | [WSL restart](evidence/foundation-wsl-restart.json) |
| Access boundary | API bound only `127.0.0.1:8765`, unauthenticated administrator route returned 401, services used `media-platform`, DB role had no superuser/create-role/create-DB privileges | [WSL restart](evidence/foundation-wsl-restart.json) |

The first test run found an intermediate ORM flush that violated the job lease constraint when completing a job. Completion now obtains its timestamp before changing state and clears the lease in the same database update. A further check ensures omitted versus explicitly supplied default diagnostic arguments use the same idempotency fingerprint. The final suite passes after those fixes. The installed package matches the final source; the service crash exercise used the same worker implementation before the default-argument normalization adjustment.

## Current limits

`maintenance.ping` is the only executable job. This milestone does not download, import, track releases, play media or operate torrents. Future handlers must implement idempotent external effects and recovery journals because the queue provides at-least-once execution. The user's torrent removal policy remains unchanged in [decisions](decisions.md), for implementation in Milestone 1.7.

The API is intentionally local during development. Trusted HTTPS LAN exposure and actual household network checks remain future deployment work. Session/audit/job-history retention, backup/restore and migration rollback procedures are Milestone 1.9 work. Dependencies are version-pinned but not signed release artifacts.

Physical server/storage validation and provider access/permissions from [Milestone 1.1](milestone-1-1.md) remain open. No live acquisition was enabled and no third-party media was downloaded. Phase 2 and later remain outside the approved scope.
