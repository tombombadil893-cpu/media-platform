# Milestone 2.1 — Optional connection and Telegram foundation

Application **0.9.0**, schema **0010_telegram**, is installed and passes foundation acceptance on **25 November 2026** in `MediaPlatform-Dev` WSL. The user approved Phase 2 while explicitly deferring connection setup. **Telegram and Gemini remain disabled and unconfigured on the household installation.** The application has no built-in connection URL, personal token, Telegram destination or Gemini model selection. No real Telegram/Gemini service was contacted during acceptance.

## Delivered behavior

- Separate optional connection settings and redacted API/CLI status. Credentials are loaded from explicitly configured private service-owned files, with no additional runtime library dependency. Missing optional credentials do not block ordinary API/download operation.
- One-time, five-minute profile linking codes, bound to the app login, profile and configured bot identity. Private chats only; owner authorization, separate expiring/revocable sessions, account/membership checks and unlinking are enforced.
- Profile-scoped download/library lists and status. Versioned pause/resume/cancel reuse existing download policy, resource and storage controls. Replayed commands cannot repeat a committed control or act on a different profile.
- Durable inbound receipts/cursor and profile-notification delivery records. Replayed updates and repeated notification scans do not duplicate work. Rate limits defer delivery; ambiguous sends become `uncertain` and are not blindly resent. Raw command bodies, pairing codes, tokens and source URLs are not written to logs or command payloads.
- A separately installed optional native worker, left stopped/disabled. Backups/installations/compatible rollbacks preserve its prior active state, including a worker still starting or reloading. Restores revoke bindings and suspend restored bot states before network access; explicit review and new pairing are required.

See the [connection and command guide](integrations.md) for later setup, API routes, delivery guarantees and restore procedures. Gemini configuration fields are reserved, but **Gemini execution is not implemented yet**; it belongs to Milestone 2.3. New media searches/download confirmations/watch conversations belong to Milestone 2.2. This is the first Phase 2 increment, not completion of Phase 2.

## Validation

| Check | Result | Evidence |
|---|---|---|
| Full regression and migrations | **301 passed in 594.59 seconds**; no schema drift; migration round trip and earlier data preservation pass; 13 existing native-binding deprecation warnings | [Full suite](evidence/milestone-2-1-tests.json) |
| Final focused checks | **36 passed in 49.11 seconds**; optional configuration, credential protection, pairing/isolation/revocation, versioned controls, notifications, duplicate/crash delivery, rate limits, bot identity and restore quarantine | [Focused suite](evidence/milestone-2-1-focused-tests.json) |
| Build/static | Ruff passes, mypy passes **53 modules**, all **67 package files** match the final wheel, example settings leave both integrations unconfigured | [Build](evidence/milestone-2-1-build.json) |
| Actual API and bot processes | **Passed in 18.15 seconds**, using the installed wheel and isolated PostgreSQL/local simulated Bot API: profile link/read, cursor recovery after restart, exactly three replies, unlink stops replies, redacted logs, all processes stopped | [Process acceptance](evidence/milestone-2-1-process-acceptance.json) |
| Native installation | API/worker ready on application 0.9.0/schema 0010; libtorrent pin unchanged | [Install](evidence/milestone-2-1-install.json), [services](evidence/milestone-2-1-services.json) |
| Disabled household connections and maintenance | Configuration byte-for-byte preserved; admin API reports both disabled; optional service inactive/disabled; zero household Telegram rows; disabled CLI exits without configuration; a real temporary `activating` systemd service is correctly recognized and then stopped | [Native acceptance](evidence/milestone-2-1-native-acceptance.json) |
| Existing episode preserved | Original media hash/verification receipt and torrent cleanup retained; installed package matches source | [Household preservation](evidence/milestone-2-1-household-preserved.json) |
| Matching metadata backup and fresh restore | Ten-file schema-0010 bundle verifies with no missing descriptors; isolated restoration preserves the household account/profile, two policies and single asset | [Backup receipt](evidence/milestone-2-1-native-acceptance.json), [restore](evidence/milestone-2-1-household-restore.json) |
| Final state | Installed wheel matches the validated build; core services/backup timer active; evidence consistent; ten documentation files have valid local links | [Final receipt](evidence/milestone-2-1-final.json) |

The full suite ran before a final narrowly scoped maintenance change to recognize `activating`/`reloading` systemd services. The final focused suite, installed-package comparison, actual startup-state check, native backup and restore cover the final code. The 36 tests are a rerun/subset, not 36 additional tests to add to the full-suite total.

The installed release is `/opt/media-platform/releases/d6b1876643df2ab5`, wheel SHA-256 `d6b1876643df2ab57430592fa7758765818d798f30fc4e7b6c2c7f8ced738054`. Before upgrading, the 0.8.0 installation was backed up to `/var/backups/media-platform/backup-20261125T140322Z-905c2505`; see [the pre-upgrade receipt](evidence/milestone-2-1-before-upgrade.json). Existing app data and configuration were preserved. The new matching metadata bundle is `/var/backups/media-platform/backup-20261125T141006Z-c7ab34fe`.

## Remaining scope

The current Telegram foundation lists/controls existing transfers and relays new profile inbox events. It does not yet search external catalogues, queue a new acquisition from a chat conversation, provide interactive buttons, or interpret natural language. Notification text is deliberately minimal. Telegram/Gemini credential files are separately managed and excluded from ordinary metadata bundles; no such files were created in the household state directory.

Live-service acceptance will wait until the user chooses to configure connections. The actual household episode remains **How to Keep a Mummy, season 1 episode 1**, with its previously verified Russian track; no new real download/watch/automatic upgrade was enabled. Physical ProLiant validation, off-host/media backups, broader provider coverage and the Phase 1 report's deferred work remain open. Phase 3 and later remain unapproved.

Next within the approved phase is **Milestone 2.2: provider discovery and interactive, explicitly confirmed acquisition**, retaining optional connections and local-service tests until the user connects a bot.
