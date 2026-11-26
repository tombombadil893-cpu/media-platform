# Phase 2 acceptance and connection operations

The repeatable development test uses the installed application with local simulated Telegram/Gemini services, original generated media and a new disposable PostgreSQL database. It never loads the household configuration or sends a real external message. Both household connections remain disabled until the user elects to configure them.

## Repeat the combined workflow

From PowerShell in the repository:

```powershell
wsl.exe -d MediaPlatform-Dev -u media-dev -- /opt/media-platform/current/venv/bin/python tools/acceptance_phase2.py --output docs/evidence/phase-2-acceptance-repeat.json
```

The helper requires an installed wheel. It bootstraps private storage/accounts through the existing local setup services, then drives the API and separate bot/download processes. Database queries inspect outcomes; they do not forge commands, completion, authorization or delivery state.

The workflow covers ambiguous local title results, an explicitly chosen episode, strict DUB refusal in another profile, bounded assistant proposals, separate review/confirmation, versioned pause/resume, a download-parent crash and actual HTTP Range recovery, verification/import, completion notification, bot restart and replay, watch controls, Gemini outage, Telegram rate limiting, uncertain delivery and unlink protection. From 0.12.0 it also checks cancellation review/stale rejection, watch approval across restart/replay, health/storage authorization, complete reviewed synopsis pagination and profile-scoped missing/upcoming snapshots. It then creates a real metadata bundle, restores a separate database and checks connection quarantine and invalidated control receipts before any outbound request. Explicit local operator review, new pairing and a new assistant request exercise the restored connection lifecycle.

Private runtime material stays under `/home/media-dev/media-platform-acceptance/phase2-*`; it contains synthetic credentials, local source descriptors, test media and private diagnostic logs. Do not publish those directories. Only the redacted JSON receipt belongs in `docs/evidence`. The helper prints stage completion, exits nonzero on failure, and stops its own processes/database in cleanup. A failed run keeps a private traceback for diagnosis. Generated language-tagged tone audio is not evidence of Russian speech.

Targeted integration/migration regression can be run independently:

```powershell
wsl.exe -d MediaPlatform-Dev -u media-dev -- /home/media-dev/.venvs/media-platform/bin/python tools/test_foundation.py --output docs/evidence/phase-2-integration-repeat.json --pytest-args tests/test_telegram.py tests/test_acquisition.py tests/test_assistant.py tests/test_chat_tools.py tests/test_backup.py
```

Use the [backend acceptance guide](acceptance.md) for broader provider/transfer observation and read-only household checks. No fault-injection helper should target the household database. Test evidence is for WSL, not the unavailable physical ProLiant. The [coverage review](phase-2-coverage.md) identifies unimplemented requirements separately from test results.

## Connect later, when ready

1. Keep the app working through its local API first. Confirm readiness and an owned profile. Take a verified metadata backup before changing deployment settings.
2. Follow the [integration guide](integrations.md) to create private, service-owned credential files. Supply the chosen Telegram endpoint and/or Gemini API base/model in `/etc/media-platform/config.toml`. These values are operator choices; the application has no working defaults. Enable only the integration being connected. Do not put credentials in command arguments, this repository or chat.
3. Restart `media-platform-api.service` to load settings. Inspect local configuration status using the service account:

   ```bash
   sudo -u media-platform env MEDIA_CONFIG=/etc/media-platform/config.toml /opt/media-platform/current/venv/bin/media-platform integration-status
   ```

   `configured` reports local settings/credential readability, not a successful network connection. Check the authenticated integration-status API for Gemini restore suspension. A restored bot's worker also refuses to start until its documented operator review is complete.
4. For Telegram, explicitly start/enable `media-platform-telegram.service` after configuration. Link the profile using a fresh five-minute pairing code from the authenticated app, in a private chat with the configured bot. Verify `/help`, `/downloads` and `/library` before testing a permitted download. Never run two active deployments with the same bot connection.
5. For Gemini, issue one explicit `/ask` or authenticated proposal request. Review the suggestion. It must create no plan/transfer by itself. Ordinary selection and confirmation still apply. The chosen account/model's availability, structured-output compatibility and current limits need verification at this point; simulated acceptance cannot establish them.
6. When ready for live acquisition acceptance, select a permitted source and a reviewed episode/file mapping. Exercise search, ambiguity, DUB/quality selection, confirmation and progress. Verify the resulting file and completion notification. Record the result without credentials or private URLs. A successful model reply or provider search alone is not download acceptance.

These instructions describe future operator actions. Development acceptance does not configure or enable either household integration.

## Diagnose and recover

| Symptom | Meaning and next action |
|---|---|
| `disabled` | Expected until the operator enables that connection. Ordinary controls remain available. |
| Missing model/endpoint/credential or unsafe credential file | Correct the local settings/ownership/mode, then restart the affected processes. Avoid posting credential contents in diagnostics. |
| Bot identity mismatch or existing webhook | Review the configured bot/account and webhook deliberately. The worker does not remove someone else's webhook automatically. |
| No reply from an unlinked/expired/revoked chat | Sign in to the app and issue a new owner-bound pairing code. A previously revoked binding does not reactivate itself. |
| Telegram rate limit | The durable receipt waits for the provider's retry delay. Repeated manual submissions are unnecessary. |
| Delivery `uncertain` | A message may already have arrived. The app does not automatically resend it. Request `/status`, `/downloads`, `/review` or `/proposal` to inspect current state. |
| Gemini outage, malformed response or timeout | Use ordinary `/search`, `/options` and other commands. A repeated idempotency key reads the same receipt; a new model request must be explicit. |
| Stale proposal/review or version conflict | Read the current options/state and create a fresh review. Existing policy and permissions still apply. |
| Restored deployment refuses connections | Review the separate restored database/configuration and credentials; call the documented administrator reactivation endpoints. Re-pair profiles and make new assistant requests. Restored bindings, queued messages and proposals are not resumed. |

Inspect integration deliveries through the authenticated API and process logs with `journalctl -u media-platform-telegram.service`. Share only redacted status/error codes. To disconnect Telegram, set it disabled and stop/disable its worker; restart the API to load the change. To disable Gemini, change its setting and restart the API and any configured bot worker. Disabling a connection does not delete media.

The [operations guide](operations.md) covers matching-version backups, storage reattachment and rollback. Metadata bundles exclude library media and separately managed integration keys. Restoring a database does not restore those omitted files or prove off-host disaster recovery.

Milestone 2.6 also runs the [installed sequential-download helper](acceptance.md#sequential-batch-acceptance), covering two workers, actual transfer-boundary order, pause/resume, crash recovery and saved-order restore quarantine. The combined chat helper continues to check the existing interaction/authorization workflow. Milestone 2.7 adds guided chat batch requests; live optional connections stay user-deferred.

Milestone 2.7 adds the [guided installed-process helper](acceptance.md#guided-chat-batch-acceptance), combining actual inline callback navigation and bot restart/replay with the existing two-episode download/restore checks. The combined Phase 2 helper still checks the earlier commands, assistant boundaries, failures and restore/reactivation. Live Telegram/Gemini acceptance remains user-deferred.

## Pre-UI extension acceptance

The current [Milestone 2.8 report](milestone-2-8.md) supersedes earlier current-version pointers. Run `tools/acceptance_pre_ui.py` with the installed Python as `media-dev` in `MediaPlatform-Dev`. It extends guided sequential acceptance with simulated metadata and model services, reviewed onboarding/preferences, plot/calendar, completion notices, local storage answers and restored approval invalidation. It never sends real messages or calls a real model. `tools/check_metadata_live.py` separately makes explicitly requested public TVmaze search/preview calls in a disposable DB, without household writes/import/download. The combined prior Phase 2 workflow is also rerun against the same wheel.
