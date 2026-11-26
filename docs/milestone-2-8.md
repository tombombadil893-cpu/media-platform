# Milestone 2.8 — Pre-UI backend and chat completion

Application **0.15.0**, schema **0017_transfer_notices**, is installed in `MediaPlatform-Dev` WSL on 26 November 2026. The user authorized the remaining pre-UI work and explicitly left movie/TV acquisition unconfigured. The planned development gate is complete; the [coverage review](phase-2-coverage.md) retains provider, maintenance and production limits. No graphical client was started. All work remains local and uncommitted; no GitHub/PR update was made.

## Delivered

- Reviewed saved global/title DUB, quality, provider and automation preferences; guided watches with explicit automatic grants; paginated progress/history and reviewed cancellation controls.
- Useful title/episode/DUB notices, per-connection delivery preferences and shared manual/watch completion receipts that survive restarts without duplicate notices.
- Credential-free TVmaze metadata, explicit canonical/episode onboarding, complete attributed English synopsis review, evidence-based plot/similar retrieval and mapped air dates.
- Guided AniLiberty multi-episode enrollment with explicit source episode-to-torrent-file selection, complete review, disabled save and separately reviewed polling activation.
- Broader strictly validated assistant intents routed to the normal guided selection/review flow. Storage answers use actual local records; worker/provider diagnostics remain profile-safe. No model execution authority was added.
- Migrations, matching backup/restore handling, installed acceptance and updated operating documentation. See the [controls guide](pre-ui-controls.md).

## Verification

| Check | Result | Evidence |
|---|---|---|
| Full regression and migrations | **441 passed**, three isolated PostgreSQL partitions in **461.10 seconds**; no schema drift; prior data preserved; migration round trips pass | [Full suite](evidence/milestone-2-8-tests.json) |
| Installed pre-UI workflow | **Passed in 142.13 seconds**: metadata child/API/bot, identity/episode/synopsis review, preferences, plot/schedule, assistant navigation, two-worker sequential downloads, crash/resume, notices, diagnostics and actual restore | [Pre-UI acceptance](evidence/milestone-2-8-pre-ui.json) |
| Prior combined Phase 2 workflow | **Passed in 151.09 seconds**, including authorization, failure/redaction, uncertain-send behavior and restore/reactivation | [Combined acceptance](evidence/milestone-2-8-end-to-end.json) |
| Live public metadata contract | Installed child searched TVmaze and previewed source 32956: twelve episodes and one synopsis candidate; no import/acquisition; disposable DB stopped | [Live metadata](evidence/milestone-2-8-live-metadata.json) |
| Build/static checks | **101 packaged files** match source; Ruff/format pass; mypy passes **80 source files** | [Build](evidence/milestone-2-8-build.json) |
| Native upgrade | API/worker ready at 0.15.0; libtorrent remains 2.0.12.0 | [Install](evidence/milestone-2-8-install.json), [services](evidence/milestone-2-8-services.json) |
| Household preservation | Configuration byte-for-byte unchanged; one transfer/asset, zero watches/batches/menus/assistant/bot state; real episode hash and completed torrent cleanup rechecked | [Configuration](evidence/milestone-2-8-household-config.json), [media](evidence/milestone-2-8-household-preserved.json) |
| Backup and separate restore | Prior 0.14 bundle retained; matching 0.15 ten-file metadata bundle restored with valid constraints, preserved data/receipts and invalidated approvals | [Before upgrade](evidence/milestone-2-8-before-upgrade.json), [backup](evidence/milestone-2-8-backup.json), [restore](evidence/milestone-2-8-household-restore.json) |
| Final consistency | Source/test/harness/wheel receipts agree, installed services ready, local documentation links checked | [Final receipt](evidence/milestone-2-8-final.json) |

Every full-suite case ran once against the final source/test hashes. The suite reports thirteen existing libtorrent `set_peer_id()` deprecation warnings, with no failures. New regression covers stale and replayed preference/watch approvals, source identity/episode/synopsis review, provider cooldowns, admin/profile isolation, model field restrictions, manual completion notices, exact shared-pack selections and concurrent provider approval replay. Independent installed processes execute actual generated-file downloads; the harness does not force queue completion. Fixture audio is not Russian speech.

Installed release: `/opt/media-platform/releases/247e2a54bd77e584`. Wheel SHA-256: `247e2a54bd77e584bc494ad3b74890b2552a5cf0499a8717db4a941bf8a9ece8`. Configuration SHA-256 remains `f557f5e826075939a8422797d653a1ad326d4bbd37f3644dbc306bf9fa075c51`.

Pre-upgrade bundle: `/var/backups/media-platform/backup-20261126T124948Z-05891bfa`. Matching bundle: `/var/backups/media-platform/backup-20261126T125232Z-c734f5d7`. These are local metadata backups and exclude media. The existing How to Keep a Mummy S1E1 file retains SHA-256 `f83de7e0edf567fa10c39857e2845bfc144632bd0fa1d3ca1d93918dd57b189a` and its Russian selected-audio receipt. No speech recognition was performed.

## Reproduction and remaining scope

Run `tools/acceptance_pre_ui.py --output docs/evidence/pre-ui-rerun.json` with `/opt/media-platform/current/venv/bin/python` as `media-dev` in explicitly selected `MediaPlatform-Dev`. It creates private fixtures and a separate PostgreSQL cluster. `tools/acceptance_phase2.py` repeats prior combined coverage. `tools/check_metadata_live.py --query 'How to Keep a Mummy' --output docs/evidence/metadata-rerun.json` makes explicit public read-only requests in another disposable DB; it stores no source prose in evidence. Do not aim fault tests at the household database.

Telegram/Gemini remain disabled/unconfigured; tests use local simulations, not real accounts. TMDB remains disabled. TVmaze passed a real metadata contract check, but the unchanged household configuration leaves it disabled until setup. Movie/TV acquisition remains unconfigured by explicit user choice. AniLiberty remains the only named acquisition adapter. No new household download/watch/batch was created.

This is WSL development acceptance, not ProLiant/storage/reboot/performance or long-term production evidence. Off-host/media backup, additional providers and the previously recorded maintenance backlog remain visible in the [coverage review](phase-2-coverage.md). The next step is UI design and client implementation; playback is still future client work.
