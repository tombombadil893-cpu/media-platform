# Milestone 2.7 — Guided chat selection and batch requests

Application **0.14.0**, schema **0014_guided_chat**, is installed in `MediaPlatform-Dev` WSL on 26 November 2026. The user authorized this increment while requiring local work. No commits, pushes, merges or GitHub/PR updates were made. Household Telegram and Gemini remain disabled and unconfigured.

## Delivered behavior

- `/browse TITLE` or `/browse` provides buttons for exact local titles, seasons/parts and individual or all known episodes. Selection captures episode IDs and does not grow with later catalogue additions.
- Release/DUB buttons display available provider, quality, audio language/type and reviewed voice group. Ineligible releases show reasons; saved policy still applies. An explicit release selection can be reset to saved policy without editing preferences.
- Paginated review shows ordered episodes, chosen releases, existing transfers, gaps and skips. Gaps require resolution or explicit skipping and re-review. Separate short-lived confirmation appears on the final review page.
- Batch confirmation, enqueue, consumed menu result and outgoing response commit atomically. Repeated confirmation/restart preserves the same transfers. The sequence backend still waits for verified import before advancing.
- `/batches` reopens progress and waits, versioned pause/resume and separately reviewed skips. Skipping requires stopped work and never deletes media or cancels shared transfers.
- Opaque callback capabilities are bound to the bot/profile/login, checked against current authority and expiry, and removed from outgoing records after sent/dropped/uncertain delivery. Restore invalidates menus and keyboards along with existing authorization and sequence quarantine.

See the [guided flow and operating contract](guided-chat.md).

## Verification

| Check | Result | Evidence |
|---|---|---|
| Full regression and migrations | **421 passed**, three isolated partitions in **487.25 seconds elapsed**; prior data preserved, migration round trip and no schema drift | [Full-suite receipt](evidence/milestone-2-7-tests.json) |
| Focused guided/batch/sequence/Telegram regression | **86 passed in 263.31 seconds** | [Focused receipt](evidence/milestone-2-7-focused.json) |
| Installed guided download workflow | Passed in **92.32 seconds**; callback navigation, explicit release choice, bot restart/replay, two-worker ordered download, crash recovery and actual restore | [Guided acceptance](evidence/milestone-2-7-guided.json) |
| Existing combined Phase 2 workflow | Passed in **168.73 seconds**; prior chat/assistant commands, authorization, failure/redaction and restore/reactivation | [Combined acceptance](evidence/milestone-2-7-end-to-end.json) |
| Build/static checks | **84 package files** match the wheel; Ruff/format pass; mypy passes for **66 source files** | [Build receipt](evidence/milestone-2-7-build.json) |
| Native upgrade | 0.14.0 ready; API/worker active; validated libtorrent remains 2.0.12.0 | [Install](evidence/milestone-2-7-install.json), [services](evidence/milestone-2-7-services.json) |
| Household preservation | Configuration byte-for-byte unchanged; one transfer/asset and zero watches/batches/menus/chat/assistant/Telegram state; existing Russian-DUB episode hash and completed torrent cleanup verified | [Configuration](evidence/milestone-2-7-household-config.json), [media](evidence/milestone-2-7-household-preserved.json) |
| Recovery | Prior 0.13.0 bundle retained; matching 0.14.0 ten-file metadata bundle restored separately with accounts/profiles/policies/asset intact, menu capabilities cleared and automatic work quarantined | [Before upgrade](evidence/milestone-2-7-before-upgrade.json), [backup](evidence/milestone-2-7-backup.json), [restore](evidence/milestone-2-7-household-restore.json) |
| Final evidence and documentation checks | Passed; current release ready, receipts consistent and local links valid | [Final receipt](evidence/milestone-2-7-final.json) |

The new regression cases exercise actual callback navigation, DUB choice and eligibility, zero transfers before confirmation, sequential verified import, bot restart and duplicate/concurrent confirmations, gaps and later catalogue additions, expiry/tampering/profile replacement/group/forwarded messages, resource-failure rollback/retry, changed candidates/policy, reviewed stop-before-skip behavior, ambiguity/Unicode/callback bounds, pagination, uncertain delivery, rejection of internal token-hash fields through the API, actual restored-menu invalidation and refusal of lossy downgrade.

The full suite is partitioned by test file across three isolated PostgreSQL clusters, with every case executed once and unchanged source/test hashes retained in the aggregate receipt. Installed acceptance uses only its private generated media and local simulated services. The shared batch helpers retain their API contract; borrowed-session and token-hash parameters are internal Python arguments.

The suite emits 13 existing native libtorrent `set_peer_id()` deprecation warnings, with no test failures. Native binding upgrades remain a separate compatibility change.

Installed release: `/opt/media-platform/releases/14fc197242db6072`. Wheel SHA-256: `14fc197242db6072aa75e5832df3610cf1f4b34263cbd598753df6c5c33c05bf`. Pre-upgrade bundle: `/var/backups/media-platform/backup-20261126T112823Z-202b8895`; matching bundle: `/var/backups/media-platform/backup-20261126T113323Z-15316129`. Metadata backups exclude media. Configuration SHA-256 remains `f557f5e826075939a8422797d653a1ad326d4bbd37f3644dbc306bf9fa075c51`.

## Remaining scope

This is WSL development acceptance, not a live bot/model connection or physical ProLiant test. No new household media/watch/batch was created. TMDB remains disabled. Guided search covers local canonical titles; existing provider discovery and explicit operator mapping remain separate. Global DUB/quality policy editing through chat, richer progress/cancellation buttons, recommendations, broader assistant intents, provider/metadata coverage and notification improvements remain in the [coverage review](phase-2-coverage.md).

The full original Phase 2 remains open, and Phase 3 remains unapproved. The user can configure real optional connections later. Keep all development local until Git updates are explicitly authorized.
