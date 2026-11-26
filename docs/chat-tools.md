# Everyday chat tools — Milestone 2.5

The commands below remain available. [0.15.0 pre-UI controls](pre-ui-controls.md) add guided preferences/monitoring, progress/history buttons, notification modes, metadata and source review, plot/similar retrieval, schedules and deeper diagnostics.

Application 0.12.0 adds summaries and reviewed controls to the optional Telegram worker. Connections remain disabled and unconfigured on the household installation. These commands become available after the user configures a bot and links an owned profile using the [integration guide](integrations.md).

| Command | Result |
|---|---|
| `/health` | Application version and a successful service/database response. It does not claim the download worker, provider or disks are healthy. |
| `/storage` | Administrator-only free/total capacity, reserved bytes and managed library bytes by storage kind, with low-space/unavailable indicators. No filesystem paths or private resource identifiers are sent. Shared filesystem totals are not additive. |
| `/missing [OFFSET]` | Five monitored, missing episodes from the linked profile's current tracker snapshot; follow the supplied command for another page. |
| `/upcoming [OFFSET]` | Five monitored episodes that the tracker knows are announced but unavailable. No release dates are invented. |
| `/synopsis TITLE_ID` | Whether a current reviewed English synopsis exists; the text stays hidden for spoilers. |
| `/synopsis TITLE_ID reveal [OFFSET]` | Explicitly reveal the synopsis in attributed pages of up to 1,200 characters. Follow the supplied next command for the complete text. |
| `/approve REVIEW_ID TOKEN` | Apply exactly the reviewed cancellation or monitoring change. The token expires after two minutes. |

Missing does not mean available or eligible under the saved DUB policy. Episode views show the last reconciliation time, paused monitoring and provider attention where applicable. They can be incomplete or outdated; only current confirmed title mappings are displayed. Catalogue synopses are shared metadata, while episode tracking remains profile-scoped. A source language tag alone never approves English text; the existing catalogue review process still applies. No new metadata source or automatic translation is enabled.

## Review cancellation and monitoring changes

`/cancel`, `/watch`, `/watchmode`, `/unwatch` and `/rewatch` now return a description and an `/approve` command without changing anything. Read the title/episode, current version or monitoring mode, proposed state and automatic-download flag before sending that approval. Pause and resume retain their existing versioned immediate controls. Download selection still uses its separate `/confirm` flow.

The approval belongs to the original chat binding and login session. The app checks current ownership, membership, session validity, target version and relevant feed/source/mapping dependencies again. A stale, expired, revoked or replaced connection cannot apply it. Repeat the original command with current IDs/versions to obtain a fresh review; `/status` and `/watches` show the current state.

The state change and its consumed receipt commit in one database transaction. A repeated valid approval returns its stored outcome without applying the change again, including after a worker restart. The raw token exists only in the short-lived outgoing review; persistent control input stores its hash. Like other replies, uncertain external sends are not blindly repeated. Inspect current state before requesting another review.

Cancellation preserves library media and retained partial files. Watch changes preserve downloads and media. New chat watches remain notification-only; editing a watch preserves its saved automatic grant and notification preference. Re-enabling an existing automatic watch can resume automatic acquisition under the existing policy, which the review explicitly shows. This milestone adds no way to create an automatic grant through chat.

## Assistant and recovery

An explicitly requested Gemini proposal may suggest `/health`, `/storage`, `/missing` or `/upcoming`. The model receives no storage totals or additional profile history and does not execute the command. The ordinary handler checks access when the user sends it; a storage suggestion cannot grant administrator access.

Schema `0012_chat_actions` adds durable control receipts. Upgrade from 0.11.0 after taking a metadata backup. A populated receipt table refuses lossy downgrade. Restores invalidate every pending/executed control receipt and clear token hashes/results, alongside existing session revocation and integration quarantine. An old approval cannot become active after fresh pairing. Use a matching release/backup and the [restore procedure](operations.md).

The [milestone report](milestone-2-5.md) records regression, installed-process and household-preservation evidence. Live Telegram/Gemini and physical-server acceptance remain deferred.

Application 0.13.0 adds predecessor waiting information to `/downloads` and `/status`. The compact list says which episode is blocking the transfer; individual status includes its saved season/part label. Application 0.14.0 adds guided review/skip buttons for these [sequential batch downloads](sequential-downloads.md).

Application 0.14.0 adds `/browse TITLE` (or `/browse`) and `/batches`, with inline buttons for guided selection, release/DUB choices, ordered batch review, separate confirmation, progress and reviewed skipping. See the [guided chat guide](guided-chat.md). Existing explicit commands remain supported, and saved profile policy still applies.
