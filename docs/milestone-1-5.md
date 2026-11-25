# Milestone 1.5 — HTTP downloads and safe import

Completed and validated on 23 November 2026 in Ubuntu 26.04.1 under `MediaPlatform-Dev` WSL 2. Application **0.4.0** and schema **0004_downloads** are installed as native API/worker services. This milestone implements actual file transfers; the next milestone is **1.6: a permitted provider adapter and release tracking**. The unavailable HP ProLiant Gen8 remains unvalidated.

## Delivered behavior

- Explicit execution of an authorized plan, with current ownership, policy, mapping, candidate and acquisition-permission checks before queueing and during work.
- Private, expiring HTTP resources bound to candidate checksums. URLs stay out of returned models, plan/job payloads and audit history.
- HTTPS certificate verification, exact origin allowlists, validated/pinned destination addresses, no automatic redirects/proxies, bounded reads and wall-clock deadlines.
- Durable byte progress and speed, safe Range/If-Range resume, restart when a valid server ignores ranges, and rejection of changed objects or false ranges.
- Pause, resume, cancellation, bounded retries and explicit owned-partial cleanup through profile-aware controls.
- Explicit private storage enrollment, filesystem/inode/marker checks, symlink/hardlink protection, capacity reservations and fail-closed mount/space handling.
- Exact length/SHA-256 checks, container and selected-stream validation, and a full FFmpeg decode check before import. Original bytes are retained without transcoding.
- A journaled, flushed, non-overwriting import that works across filesystems and recovers from crashes around publication and database commit.
- Shared content-addressed media objects, exclusive filesystem locks, lease fencing and subprocess termination when the worker dies. Queue recovery recognizes an already committed import even on the final expired attempt.

The [download guide](downloads.md) explains setup, private resource input, execution, controls, storage identities, network behavior, verification and known limits. Installed staging/library directories are enrolled and contain only their identity markers. No test media, provider permission, download URL or default login was inserted into the household installation.

## Validation evidence

| Check | Result | Evidence |
|---|---|---|
| Combined regression suite | **122 passed in 159.66 seconds**, including the previous 86 checks and 36 HTTP/import checks | [Tests](evidence/downloads-tests.json) |
| Schema compatibility | Existing foundation account, catalogue title and DUB group preserved; schema comparison and disposable downgrade/re-upgrade passed | [Tests](evidence/downloads-tests.json) |
| Real transfer/import | Generated 1080p H.264/AAC fixture downloaded over a local HTTP server, checksum verified, fully decoded and imported with identical bytes | [Tests](evidence/downloads-tests.json) |
| Resume and transport faults | Disconnects, valid ranges, ignored ranges, changed validators, false ranges, redirects, encoding/length mismatches, corruption and trickling headers checked | [Tests](evidence/downloads-tests.json) |
| HTTPS and network restrictions | Untrusted certificate rejected; trusted local certificate accepted; blocked metadata-service address and disallowed origins checked | [Tests](evidence/downloads-tests.json) |
| Actual worker death | SIGKILL terminates the transfer child; a restarted worker resumes the checkpoint and completes with a second attempt | [Tests](evidence/downloads-tests.json) |
| Import recovery | Prepared journal, synced copy, published name and committed metadata crash boundaries replay successfully; last-attempt completion reconciles | [Tests](evidence/downloads-tests.json) |
| Storage safety | Separate-filesystem copy, missing/replaced root, symlinks, hard links, existing-name collision, insufficient capacity, ENOSPC and read-only failure checked | [Tests](evidence/downloads-tests.json) |
| Media validation | Matching checksum alone cannot approve non-media; wrong audio stream, HDR claims and container rejected | [Tests](evidence/downloads-tests.json) |
| Controls and isolation | Running pause/resume, cancel/discard, profile read/control permissions, stale authorization, permission revocation and expired-lease publication checked | [Tests](evidence/downloads-tests.json) |
| Deduplication | Concurrent plans obtain one verified library object and one HTTP fetch | [Tests](evidence/downloads-tests.json) |
| Static/package checks | Ruff passed; mypy passed for 29 modules; all 37 installed package files match source; pinned dependencies and OpenAPI generation passed | [Package checks](evidence/downloads-checks.json) |
| Earlier migrations | The three previous migration files are byte-for-byte unchanged | [Package checks](evidence/downloads-checks.json) |
| Native services | Version 0.4.0 ready; API and worker active/enabled as the unprivileged service user; API loopback-only | [Installation](evidence/downloads-install.json), [services](evidence/downloads-services.json) |
| Native media tools | FFmpeg and FFprobe 8.0.1-3ubuntu2 detected by the installer | [Installation](evidence/downloads-install.json) |
| Existing data | User/job/profile/title/plan counts preserved; provider permissions/resources/transfers/assets/journals empty | [Package checks](evidence/downloads-checks.json) |
| Storage enrollment | Two private roots enrolled; repeat initialization is idempotent | [Storage](evidence/downloads-storage.json) |
| WSL restart | Named distribution restart passed; services auto-started and enrolled storage identities remained valid | [Restart](evidence/downloads-wsl-restart.json), [post-restart services](evidence/downloads-restart-services.json) |
| Backup | Private pre-upgrade PostgreSQL archive created and archive listing read successfully | [Backup](evidence/downloads-backup.json) |

Tests use a disposable PostgreSQL cluster and original generated media on Linux storage. Generated tones and their language tags exercise metadata handling; they do not establish actual Russian speech. The backup archive was listed, not fully restored; full backup/restore acceptance remains Milestone 1.9. WSL distribution restart evidence does not establish physical-server or Windows reboot behavior.

## Remaining boundaries

This is an executable HTTP backend, not a connected live-provider tracker or graphical client. The installation permits no external download origin or acquisition provider by default. Actual source permission and a trusted expected checksum are required before execution. Automatic URL resolution, provider polling, new/missing episode detection and notifications are next in Milestone 1.6.

Current resources require direct URLs with exact lengths and no transfer encoding; redirect chains, cookie/header authentication and sources without expected SHA-256 digests are not supported yet. Candidates must specify real stream indices, a supported container and one video stream. Verification checks file integrity/decodability and declared media properties; voice/DUB truth still depends on trusted evidence bound to those bytes.

Library files use content hashes and retain canonical/profile links in the database. Human-friendly browse layouts and playback remain later work. Failed or interrupted post-commit cleanup can leave owned temporary files; comprehensive retention/orphan reconciliation remains operations work. No library media is automatically deleted.

Torrent downloading and the approved stop-uploading, verify/import, then remove-task-and-owned-metadata rule remain Milestone 1.7. Physical server storage/controller/network testing remains open. Phases 2 and later are not approved by completion of this milestone.
