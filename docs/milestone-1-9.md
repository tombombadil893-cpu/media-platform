# Milestone 1.9 — Operations and tested metadata recovery

Application **0.8.0**, schema **0009_operations**, is installed and passes development acceptance on **24 November 2026** in Ubuntu 26.04.1 LTS under `MediaPlatform-Dev` WSL 2. **269 tests pass.** The native backup service has successfully backed up the household database, that bundle has been restored into an isolated PostgreSQL cluster, and a compatible release rollback has been exercised. Additional named-provider coverage and physical-server acceptance remain open.

## Delivered behavior

- Configurable immediate/overnight/weekly download windows with IANA time zones and explicit daylight-saving behavior. Closing a window checkpoints HTTP downloads or stops/flushes the torrent engine, then queues the transfer without consuming a failure retry.
- Shared download/upload payload budgets, stricter overlapping hourly caps and globally serialized download admission. HTTP and native torrent payload tests exercise actual limits, including loopback peers. Fixed shares trade unused capacity for a conservative aggregate cap. Existing per-title priorities and individual pause controls remain.
- Durable admin-only library scans. Known media is hashed; missing, corrupt, busy and unsafe files are reported. Root identity failures are distinguished from missing files. Manually added files/folders are inventoried and hash-matched without being deleted or silently assigned a title/DUB. Monitored episodes expose library attention requirements when no retained healthy version remains.
- Storage free-space/reservation reporting, low-space warnings and an explicit offline storage-reattachment command for reviewed restores. Reattachment preserves root IDs and refuses corrupt media or unreviewed missing media.
- Private metadata backups containing the database, configuration, referenced source descriptors and release artifacts. They exclude media and partial downloads, quiesce/restart native services and verify bundle hashes. Restore accepts only an empty separate database and disables automatic work/revokes sessions pending review.
- A daily native backup timer, retained wheel/service-unit artifacts, a shared maintenance lock, and a schema-aware rollback tool. Compatible rollback switches the release and checks readiness; incompatible schema rollback is refused without changing the running app.

Use the [operations guide](operations.md) for configuration, API/CLI commands, backup contents and recovery steps. The [download operations schema](contracts/download-operations.schema.json) documents the configuration contract. TMDB, Gemini and additional named sources remain disabled; this increment starts no new household download or watch.

## Installed state

The API and worker are active/enabled as the unprivileged `media-platform` account. The API still listens on `127.0.0.1:8765`. Existing configuration is byte-for-byte preserved; downloads remain immediate and unlimited, with two admitted download jobs. New schedule/rate controls are available but no arbitrary household restriction was imposed.

The library still contains **How to Keep a Mummy, season 1 episode 1**, with the previously verified Russian audio selection. The installed scan classified its single asset as healthy, deleted zero files and found no unmanaged additions. Its SHA-256 was rechecked after installation, backup and rollback; owned torrent data remains removed. There is still one account/profile, one asset/completed transfer and zero watches.

`media-platform-backup.timer` is **enabled and active**, scheduled for **03:15 Europe/London plus up to five minutes of jitter**. The observed next run is **25 November 2026 at 03:19:48 GMT**. WSL must be running; this does not wake Windows or validate future physical-server boot behavior.

The first verified configuration bundle is `/var/backups/media-platform/backup-20261124T145038Z-fcb3bd6c`, containing nine files with zero missing referenced descriptors. It includes **no media**. Its fresh restore preserved one account, one profile, two policies and one asset, with no runnable jobs. The isolated cluster was stopped afterwards. The working household database was not replaced.

## Validation evidence

| Check | Result | Evidence |
|---|---|---|
| Full suite and migrations | **269 passed in 581.35 seconds**; schema comparison and migration round trip pass; prior data preserved | [Full regression](evidence/milestone-1-9-tests.json) |
| Focused operations/integration checks | **67 passed** before the final scan-status regression; covers windows, DST, real HTTP/torrent throttling, pause/resume, global admission, scanning, restore, tracking and DUB behavior | [Focused suite](evidence/operations-final-focused-tests.json) |
| Configuration/build/static | Ruff passes; 81 application/test files formatted; mypy passes 49 modules; all **62 package files** match the wheel; example TOML validates | [Build/static](evidence/milestone-1-9-build-static.json) |
| Native installation | Version 0.8.0/schema 0009 ready; pinned libtorrent 2.0.12.0 and dependencies verified | [Install](evidence/milestone-1-9-install.json) |
| Installed library scan | One healthy asset, zero deletions; configuration and household watch state preserved | [Scan](evidence/milestone-1-9-live-scan.json) |
| Actual systemd backup | Private nine-file bundle passes checksums; source services restarted; no media duplicated | [Backup](evidence/milestone-1-9-backup.json) |
| Fresh household metadata restore | Separate PostgreSQL cluster; matching account/profile/policy/asset counts, valid constraints, automatic work disabled and sessions revoked; cluster stopped | [Restore](evidence/milestone-1-9-restore.json) |
| Compatible native rollback | Installed a second wheel with **identical package members and different ZIP timestamps**, then switched back to the original validated release; readiness passed and no DB/config changes | [Equivalent build](evidence/milestone-1-9-rollback-build.json), [alternate install](evidence/milestone-1-9-rollback-alternate-install.json), [applied rollback](evidence/milestone-1-9-rollback-applied.json) |
| Incompatible rollback and final state | Schema-0008 release refused; final release/units/configuration match expectations; timer active; 81 OpenAPI paths | [Final acceptance](evidence/milestone-1-9-acceptance.json) |
| Service/account boundaries | API/worker active/enabled, unprivileged DB role, localhost listener and unauthenticated route rejection preserved | [Services](evidence/milestone-1-9-services.json) |
| Real episode preservation | Library hash, prior full-decode receipt, stopped/imported/cleaned ordering and owned-data cleanup verified; installed 62 files match source | [Preservation](evidence/milestone-1-9-live-preserved.json) |

The installed release is `/opt/media-platform/releases/5d2c3fb9cd4ed20c`; full wheel SHA-256 is in build/install evidence. A private pre-upgrade database/configuration copy was also taken at **14:42:37 UTC**; see [that receipt](evidence/milestone-1-9-before-upgrade.json). The full suite reports 13 existing native-binding deprecation warnings for `set_peer_id()`. Deterministic regression tests use original generated media and disposable databases, not the household DB.

Native service validation found that this kernel rejects UID/GID transition when the root backup helper combines `NoNewPrivileges` with seccomp hardening. The root-only backup orchestration unit therefore uses `NoNewPrivileges=false` and retains filesystem/address-family restrictions; PostgreSQL child commands drop to the unprivileged peer user. API/worker units retain `NoNewPrivileges=true`. Failed backup attempts restarted both services and retained only private incomplete directories. The final deployed service completed successfully.

## Remaining limits and next milestone

This is a **metadata restore**, not a full server image or media-filesystem restore. Bundles remain local/private, are not encrypted, and have no automatic deletion policy. A separate protected/off-host destination and media backup policy are still needed for host-loss protection. The tested rollback switches two equivalent builds with the same schema; it does not prove arbitrary historical migration reversal. Schema changes require a matching backup and explicit restore review.

Unmanaged-file scans report candidates for review but do not infer canonical identity, DUB or playability from a filename. No automatic import of those files is claimed. Broader orphan-file retention and further permitted provider coverage remain follow-up work. AniLiberty remains the only named acquisition adapter; TMDB stays disabled by the user's instruction.

Next is **Milestone 1.10 development acceptance**: an end-to-end operational demonstration and unattended/recovery checks. Physical HP ProLiant storage, reboot, performance and backup-destination checks remain deferred until the server is available. Phase 2 Telegram and subsequent graphical/playback clients remain unapproved.
