# Milestone 1.4 — policies and plans

Completed and validated on 23 November 2026 in Ubuntu 26.04.1 under `MediaPlatform-Dev` WSL 2. Application `0.3.0` and schema `0003_planning` are installed as the native API and worker services. The next milestone is **1.5: HTTP transfers and safe import**. The unavailable HP ProLiant Gen8 has not been validated.

## Delivered behavior

- Bounded release candidates tied to current, confirmed title and episode mappings, with availability, expiry, versions and separate audio/subtitle evidence.
- Canonical DUB groups and verified provider aliases, with strict preferred-only selection and no fallback in any selection mode.
- Independent profile category policies and full per-title overrides for audio, subtitles, quality, codecs, HDR, size, providers and protocols.
- Default-deny source acquisition permissions and rejection of torrent sources requiring post-completion seeding.
- Explained manual, assisted and explicitly enabled automatic plans, deterministic ranking and idempotent creation.
- Short-lived, session-bound, single-use confirmation tokens, stored only as hashes. Confirmation rechecks identity, candidate, policy, profile, permission and DUB dependencies; stale plans cannot be authorized.
- Owner-only writes and confirmation, shared-member reads, API endpoints, bounded local candidate import and safe CLI plan inspection.

The [planning guide](planning.md) documents policy defaults, evidence boundaries, request contracts, confirmation lifecycle, CLI commands and execution requirements for Milestone 1.5.

## Validation evidence

| Check | Result | Evidence |
|---|---|---|
| Combined regression suite | **86 passed in 70.21 seconds**, including the previous 52 foundation/catalogue checks | [Tests](evidence/planning-tests.json) |
| Migration compatibility | Foundation account and catalogue title preserved; model/schema comparison and disposable downgrade/re-upgrade passed | [Tests](evidence/planning-tests.json) |
| Audio evidence | Subtitles, stream tags, release labels, file-probe voice claims and mixed evidence across tracks cannot satisfy a voice requirement | [Tests](evidence/planning-tests.json) |
| Preferred DUB | Canonical verified aliases required; unavailable groups block manual/assisted/automatic plans without fallback | [Tests](evidence/planning-tests.json) |
| Eligibility | Quality, known size, expiry, availability, matching episode, permissions and seeding constraints checked | [Tests](evidence/planning-tests.json) |
| Confirmation | Rotation, wrong session/plan, concurrent replay, expiry, cancellation and session revocation checked | [Tests](evidence/planning-tests.json) |
| Changed dependencies | Policy, profile, provider permission, alias, group, release, observation and episode-mapping changes persist a stale plan and clear its token | [Tests](evidence/planning-tests.json) |
| API/CLI and privacy | Authenticated flow, title override, version conflicts, private profile boundary, shared-reader restrictions and real CLI subprocesses passed | [Tests](evidence/planning-tests.json) |
| Static/package checks | Ruff passed; mypy passed for 21 modules; all 28 installed package files match source; runtime dependencies and OpenAPI generation passed | [Package checks](evidence/planning-checks.json) |
| Existing migrations | `0001_foundation` and `0002_catalogue` byte-for-byte unchanged from the previous installed release | [Package checks](evidence/planning-checks.json) |
| Native upgrade | Version 0.3.0 ready; both services active/enabled under the unprivileged service account, API loopback-only | [Installation](evidence/planning-install.json), [services](evidence/planning-services.json) |
| Data preservation | Existing account/job/profile/title counts preserved; all six new planning tables empty; no acquisition permission or demonstration records installed | [Package checks](evidence/planning-checks.json) |
| Backup | Private PostgreSQL archive created; archive listing readable | [Backup](evidence/planning-backup.json) |

The backup was checked by listing its archive, not by restoring it. Full backup/restore acceptance remains Milestone 1.9. Schema reversal was tested only on a disposable database; reversing `0003_planning` on a used installation would delete planning data.

## Remaining boundaries

Plans return `execution_status: not_implemented`. Creating or confirming a plan does not enqueue a transfer, reserve storage, fetch a URL, write media or import files. The installed worker still executes only the existing diagnostic job. An authorized plan is a historical receipt; future execution must revalidate it before durable effects and support cancellation, permission changes, idempotency and crash recovery.

No live provider or media acquisition was performed. Source rights remain separate from metadata availability. Audio evidence is supplied by a trusted adapter or human reviewer; this milestone does not perform speech recognition or media probing. Generated fixtures test policy behavior without pretending that language tags establish spoken content.

The four DUB upgrade workflows and retained-original replacement rules remain Milestone 1.8. Torrent execution/cleanup remains Milestone 1.7, following the approved stop-uploading, verify/import, then remove-task-and-owned-metadata policy. The physical server/storage/network checks remain open. Phases 2 and later are not authorized by this milestone's completion.
