# Milestone 2.5 — Everyday chat tools and reviewed controls

Application **0.12.0**, schema **0012_chat_actions**, is installed in `MediaPlatform-Dev` WSL on 26 November 2026. Telegram and Gemini remain disabled and unconfigured. Work remains local: no commit, push, merge or GitHub/PR update was made for this increment.

## Delivered behavior

- `/health` reports the application/database response; `/storage` exposes redacted capacity totals only to administrators, with a second role check before queued delivery.
- `/missing` and `/upcoming` page through the linked profile's monitored tracker snapshots. Responses include last-check times and distinguish missing, announced, available and eligible states. No release dates are fabricated.
- `/synopsis` displays only reviewed English metadata from current confirmed mappings. Text stays hidden until an explicit reveal, with full attributed pagination.
- Cancellation and watch creation/mode/enable/disable commands show a two-minute review first. `/approve` revalidates the binding/session, ownership, target version and applicable feed/source/mapping dependencies. Effects and consumed receipts commit atomically; valid replay returns the stored result after restart. New watches remain notify-only and edits preserve saved automatic grants. No library media is deleted.
- Explicit Gemini requests may propose navigation to the new summaries. No new private context or execution authority is granted to the model.
- Restore invalidates control receipts and clears their token hashes/results. Populated control history refuses lossy downgrade.

See the [command guide](chat-tools.md) and [remaining Phase 2 scope](phase-2-coverage.md).

## Verification

| Check | Result | Evidence |
|---|---|---|
| Full regression and migrations | **381 passed in 771.72 seconds**; prior data preserved, migration round trip and no schema drift | [Regression receipt](evidence/milestone-2-5-tests.json) |
| Installed-process combined workflow | Passed in **147.79 seconds**; includes generated-media download crash recovery, new summaries, restart/replay, failures and actual backup/restore quarantine | [Acceptance receipt](evidence/milestone-2-5-end-to-end.json) |
| Build/static checks | All **80 package files** match the wheel; Ruff/format pass; mypy passes for **64 source files** | [Build receipt](evidence/milestone-2-5-build.json) |
| Native upgrade | 0.12.0 ready; API/worker active; native libtorrent remains 2.0.12.0 | [Install](evidence/milestone-2-5-install.json), [services](evidence/milestone-2-5-services.json) |
| Household configuration | Byte-for-byte preserved; one transfer/asset, zero watches/control/assistant/Telegram state | [Configuration receipt](evidence/milestone-2-5-household-config.json) |
| Existing Russian-DUB episode | Library SHA-256 rechecked; verification receipt and completed torrent cleanup preserved | [Media preservation](evidence/milestone-2-5-household-preserved.json) |
| Upgrade/restore recovery | Prior 0.11.0 backup retained; matching 0.12.0 ten-file metadata backup restored separately with accounts/profiles/policies/asset intact and automatic work quarantined | [Before upgrade](evidence/milestone-2-5-before-upgrade.json), [new backup](evidence/milestone-2-5-backup.json), [restore](evidence/milestone-2-5-household-restore.json) |
| Final evidence and documentation checks | Passed; current release ready, receipts consistent and local links valid | [Final receipt](evidence/milestone-2-5-final.json) |

New regression coverage exercises concurrent duplicate cancellation approvals, wrong/expired tokens, stale target/feed versions, revoked sessions/membership, replaced chat bindings, atomic effect/receipt rollback, bot restart, watch-grant preservation, administrator demotion before storage delivery, synopsis review/pagination/mapping invalidation, episode pagination/profile isolation, restore invalidation and lossy-downgrade refusal. Four assistant cases verify that summary suggestions create no plans, jobs, transfers or watches.

The full run emits 13 existing native libtorrent `set_peer_id()` deprecation warnings; there are no test failures. Native binding upgrades remain a separate change requiring fresh compatibility acceptance.

Installed release: `/opt/media-platform/releases/dbc39bc58495aa57`. Wheel SHA-256: `dbc39bc58495aa576048c6a54d7d05f335853c6b77ee1797feee95eeb6357105`. Pre-upgrade bundle: `/var/backups/media-platform/backup-20261126T100319Z-0796f725`; new matching bundle: `/var/backups/media-platform/backup-20261126T100543Z-2abdae28`. Metadata bundles exclude library media. Configuration SHA-256 remains `f557f5e826075939a8422797d653a1ad326d4bbd37f3644dbc306bf9fa075c51`.

## Limits and next step

This is WSL development evidence using local simulated integrations and generated tone audio. It is not live Telegram/Gemini or physical ProLiant acceptance. No new household download or monitoring was started; TMDB remains disabled. Health is a narrow response check, upcoming is an announcement snapshot, and synopsis availability depends on reviewed metadata.

The full original Phase 2 remains open. Next is Milestone 2.6: guided title/season/DUB selection and reviewed multi-episode/batch requests. Broader assistant intents, provider/metadata coverage, richer notifications and the other coverage-review gaps remain explicit. Phase 3 and later require separate approval. Continue keeping work local until the user authorizes Git updates.
