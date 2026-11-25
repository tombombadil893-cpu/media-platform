# Milestone 2.3 — Optional Gemini assistant

Application **0.11.0**, schema **0011_assistant**, is installed and passes development acceptance on **25 November 2026** in `MediaPlatform-Dev` WSL. **Telegram and Gemini remain disabled and unconfigured on the household installation.** No personal endpoint, key, chat destination or Gemini model was added. All new network/download acceptance used local simulated services and original generated media.

## Delivered behavior

- Explicit API or `/ask` requests produce bounded search/navigation proposals. `/askep` can suggest an eligible release for the exact episode supplied by the user.
- The assistant receives minimal context and opaque candidate references. Strict validation rejects invented references, unsupported actions, tool calls, URLs and extra fields. It cannot change identities, permissions, policies or watches, or create plans/transfers.
- The app constructs the suggested command. The user separately selects a release, reviews the ordinary plan and confirms it through the existing acquisition controls. Current policy, permission, mapping and candidate dependencies remain mandatory.
- Durable receipts bind requests to owner/profile/login session and idempotency key. Reading/replaying a receipt makes no new model request. Rate limits, cooldowns, bounded child-process deadlines and uncertain-outcome handling prevent silent retries. Proposals expire and stale release choices are invalidated.
- Only explicit assistant requests send text; ordinary commands continue through model outages. Raw model bodies and completed prompts are absent from assistant receipts. Pending Telegram input is cleared when processed, dropped or unlinked; private backups can still contain pending queue text.
- Restore suspends new assistant calls and invalidates proposals until operator review. Schema downgrade refuses populated assistant state. Keys remain outside ordinary metadata bundles.

See the [assistant/API/setup guide](assistant.md), [ordinary acquisition flow](interactive-acquisition.md) and [connection guide](integrations.md). No new runtime package dependency was added. Real Gemini account/model compatibility and language quality remain unvalidated until the user chooses to connect a service.

## Validation

| Check | Result | Evidence |
|---|---|---|
| Full regression and migrations | **353 passed in 1294.00 seconds**; no schema drift; migration round trip and prior data preserved; 13 native-binding deprecation warnings | [Full suite](evidence/milestone-2-3-tests.json) |
| Build/static | Ruff passes; mypy passes **62 modules**; **77 package files** match the wheel; example integrations remain disabled/unconfigured | [Build](evidence/milestone-2-3-build.json) |
| Installed API/bot/download processes | **Passed in 68.37 seconds**: local model proposal creates zero plans/transfers; separate selection/confirmation downloads, verifies and imports generated media; repeated confirmation retains one transfer; bot restart reads a receipt without a model call; ordinary controls survive model outage | [Process acceptance](evidence/milestone-2-3-process-acceptance.json) |
| Household configuration/API | Configuration byte-for-byte preserved; both connections disabled; assistant request rejected without creating a receipt; zero assistant/Telegram/watch rows; ordinary reads work | [Native acceptance](evidence/milestone-2-3-native-acceptance.json) |
| Native installation/services | API/worker ready on 0.11.0; libtorrent remains pinned at 2.0.12.0; systemd units verify; optional Telegram unit inactive/disabled | [Installation](evidence/milestone-2-3-install.json), [services](evidence/milestone-2-3-services.json) |
| Household media preserved | Existing episode hash, verification receipt and completed torrent cleanup intact | [Preservation](evidence/milestone-2-3-household-preserved.json) |
| Backup and fresh restore | New matching metadata bundle, zero missing resource descriptors; isolated restore preserves household counts and quarantines assistant/automatic work; temporary database stopped | [Backup](evidence/milestone-2-3-backup.json), [restore](evidence/milestone-2-3-household-restore.json) |
| Final state | Evidence, documentation links, application readiness and native service state agree | [Final receipt](evidence/milestone-2-3-final.json) |

The assistant regression checks include simultaneous duplicate requests, profile/session isolation, revocation and policy changes during remote work, stale/expired proposals, rate/auth/outage failures, redirects, blocked/truncated/malformed/oversized responses, a trickling-response deadline, strict preferred DUB policy, disabled connection behavior and actual backup/restore quarantine. No application source changed after the passing full-suite run.

Installed release: `/opt/media-platform/releases/a165573f6e14053b`. Wheel SHA-256: `a165573f6e14053b64f0095b04c618c3114f9f394813316a94f17cc0818b8a42`. The 0.10.0 installation was backed up before upgrade to `/var/backups/media-platform/backup-20261125T153339Z-b3feb511`; see the [pre-upgrade receipt](evidence/milestone-2-3-before-upgrade.json). The matching 0.11.0 bundle is `/var/backups/media-platform/backup-20261125T155712Z-42e06a03`. These bundles exclude library media and separately managed integration keys.

## Scope and next step

The household library still contains **How to Keep a Mummy, season 1 episode 1**, with its previously verified Russian audio track. No new household acquisition, watch, external Telegram message or real Gemini request occurred. Generated tone tracks validate stream handling, not speech. WSL acceptance does not establish physical ProLiant behavior.

**Milestone 2.4** is next: consolidate Phase 2 end-to-end acceptance, recovery checks and operator connection instructions. Live Telegram/Gemini acceptance remains deferred until the user elects to configure them. New provider identities/file mappings remain explicit operator decisions; the Phase 1 report's deferred scope stays open. Phase 3 and later remain unapproved.
