# Milestone 2.4 — Combined Phase 2 development acceptance

The implemented chat/assistant workflow passes consolidated acceptance on **26 November 2026**, using installed application **0.11.0**, schema **0011_assistant**, in `MediaPlatform-Dev` WSL. Application code, dependencies, schema and household configuration are unchanged. **Telegram and Gemini remain disabled and unconfigured on the household installation.**

This increment adds a repeatable installed-process demonstration, connection/recovery instructions and a requirement-by-requirement coverage review. It does **not** declare the whole original Phase 2 complete. See the [remaining requirements](phase-2-coverage.md) and [operating guide](phase-2-acceptance.md).

## Acceptance evidence

| Check | Result | Evidence |
|---|---|---|
| Combined installed-process workflow | **Passed in 104.34 seconds** with independent API, bot and download workers; local simulated services and generated media only | [Combined receipt](evidence/milestone-2-4-end-to-end.json) |
| Targeted integrations and backup regression | **68 passed in 150.84 seconds**; migration round trip, prior data preservation and no schema drift | [Regression receipt](evidence/milestone-2-4-integration-tests.json) |
| Household API and optional connections | Configuration byte-for-byte preserved; disabled assistant rejected without a receipt; one asset/transfer, zero watches, zero assistant/Telegram state | [Configuration receipt](evidence/milestone-2-4-household-config.json) |
| Installed code and existing episode | All 77 package files match source; existing library hash, verification receipt and completed torrent cleanup preserved | [Media preservation](evidence/milestone-2-4-household-preserved.json) |
| Native services | API/worker active and enabled; localhost listener, unprivileged database role, current schema | [Services](evidence/milestone-2-4-services.json) |
| Matching household backup and separate restore | Ten-file metadata bundle, zero missing resource descriptors; one user/profile, two policies and one asset preserved; assistant/automatic work quarantined | [Backup](evidence/milestone-2-4-backup.json), [restore](evidence/milestone-2-4-household-restore.json) |
| Final source/evidence checks | Harness hashes match the passing run, Ruff/format pass, local documentation links valid, application still ready | [Final receipt](evidence/milestone-2-4-final.json) |

The unchanged application's full regression baseline remains **353 passing tests** from [Milestone 2.3](evidence/milestone-2-3-tests.json). The 68 targeted checks above are a rerun of existing tests, not 68 additional tests. No application rebuild was necessary.

## What the demonstration establishes

Two identically named local titles stay separate until the user chooses an exact identity. Another profile cannot read the first profile's assistant receipt or download, and its strict preferred DUB selection stays blocked without a confirmation command. A blocked manual selection retains an audit plan; assistant requests create no additional plans or transfers.

The user separately reviews and confirms the suggested eligible release. Versioned pause/resume works, and stale control versions are rejected. The test kills the download worker after a **524,288-byte durable checkpoint**; its child stops, a new worker uses HTTP Range recovery, and the job records **expired → succeeded**. The resulting media is fully decoded and its hash matches. Confirmation replay after bot restart retains exactly one transfer and one asset.

A watch mode change preserves disabled state; explicit re-enabling retains notify-only acquisition. The completed download produces one completion notice for its owner and no duplicate after restart. The source fixture is local and the tone track's Russian language tag tests stream selection, not actual speech.

An unavailable model produces a fixed error while ordinary library/status commands work. The simulated Bot API's rate limit delays retry; a connection lost after accepting a message leaves an uncertain receipt and is not silently resent after restart. Revoking the other profile's binding prevents its next command/reply.

The restore test retains enabled fixture connection settings, so it proves quarantine rather than relying on disabled configuration. It backs up an unsent reply, restores a separate database, and checks revoked sessions/bindings, dropped work and invalidated assistant proposals. A restored bot refuses to run before any HTTP request; a fresh login cannot make a model request before operator review. Explicit reactivation still requires fresh profile pairing and a new assistant request. Source data/media remain intact, and all temporary processes/databases stop during cleanup.

During harness development, assertions were adjusted to the application's established blocked-plan receipt behavior and to wait for job completion after import. No application defect or source change was required.

## Preserved installation and next work

The release remains `/opt/media-platform/releases/a165573f6e14053b`, wheel SHA-256 `a165573f6e14053b64f0095b04c618c3114f9f394813316a94f17cc0818b8a42`. The new matching household bundle is `/var/backups/media-platform/backup-20261126T091346Z-06841627`. It excludes media and separately managed integration keys.

The existing **How to Keep a Mummy, season 1 episode 1** Russian-audio import is preserved. No new household download/watch, real Telegram message, Gemini request, provider acquisition or physical-server validation occurred.

Next is **Milestone 2.5: everyday chat requirement gaps**, starting with health/storage summaries, missing/upcoming episode views, reviewed English synopsis display and confirmation for cancellation/monitoring changes. Guided selection, batches, broader assistant intents and provider/metadata coverage remain explicit in the coverage review. Real connection acceptance stays deferred until the user configures services. Phase 3 web/desktop work remains unapproved.
