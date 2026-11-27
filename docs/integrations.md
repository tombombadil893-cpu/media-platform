# Optional Telegram and Gemini connections

Milestone 2.1 introduces the Telegram foundation in application 0.9.0. **Neither integration is connected on the household installation.** The user will configure their own connections later. Both default to disabled, with no endpoint, credential file, Telegram destination or Gemini model supplied by the application. Existing downloads, tracking, profiles, API and CLI remain independent of these settings.

Milestone 2.3 adds the optional [Gemini proposal assistant](assistant.md). It suggests bounded searches or eligible release choices after an explicit request; it never executes application actions. No real Gemini connection is configured. Milestone 2.2 adds [interactive acquisition](interactive-acquisition.md): provider/local search, explicit episode and DUB/quality selection, reviewed download confirmations and watch management through deterministic commands.

## Configuration when ready

The optional blocks in `/etc/media-platform/config.toml` are:

```toml
[telegram]
enabled = false
poll_seconds = 20
binding_days = 30
# base_url = "YOUR_BOT_API_HTTPS_ENDPOINT"
# credential_file = "/var/lib/media-platform/integrations/telegram.token"

[gemini]
enabled = false
# base_url = "YOUR_GEMINI_HTTPS_API_BASE"
# credential_file = "/var/lib/media-platform/integrations/gemini.key"
# model = "YOUR_CHOSEN_MODEL"
timeout_seconds = 20
max_output_tokens = 512
requests_per_hour = 20
min_interval_seconds = 10
```

The commented values are placeholders to replace, not working defaults. The [official Telegram Bot API documentation](https://core.telegram.org/bots/api) identifies its public API endpoint and protocol. An explicitly configured compatible gateway is also supported. Supply the base endpoint without the `/botTOKEN/method` suffix; the transport adds that protocol path. URLs must use HTTPS and contain no username, password, query or fragment. Literal loopback HTTP requires a separate development-only flag and is used by the local tests. Environment overrides use the existing `MEDIA_` configuration mechanism, for example a JSON `MEDIA_TELEGRAM` object; do not place raw tokens in it.

Store each credential in its own **service-owned, mode-0600 regular file**, under a private directory. The Telegram file contains only the bot token, optionally followed by a newline. Symlinks, hardlinks, world/group-readable files and oversized/malformed credentials are rejected. Do not paste real credentials into chat or commit them. The original account credentials are never sent to the bot.

`media-platform integration-status` and authenticated admin `GET /api/v1/integrations` report redacted configuration state without contacting either external service. `configured` means local configuration can be read, not that a live connection has succeeded. `last_poll_at` records the most recent poll stored in the database. Invalid optional credentials do not prevent the main API or download worker from starting.

The installer places `media-platform-telegram.service` on disk but **does not enable or start it on a fresh installation**. Once the operator supplies and enables a connection, restart the API to load its settings and explicitly enable/start the optional worker. It runs separately as `media-platform`, using outbound long polling; no inbound/public application listener is added. Disabling the setting and stopping/disabling that service disconnects it. The worker refuses an already configured webhook rather than silently deleting someone else's webhook. Installation and backups quiesce an already-running Telegram worker and restore its previous active state.

## Link a profile

1. Log into the app through its existing authenticated API. As the **profile owner**, call `POST /api/v1/integrations/telegram/profiles/PROFILE_ID/pairing`.
2. The response contains a random, single-use code valid for five minutes. Send `/link CODE` to your configured bot in a private chat. The code is sensitive and should not be shared. Only its SHA-256 is stored in the database; raw message bodies and pairing codes are not retained in chat receipts or logs.
3. The issuing login must still be valid when the code is redeemed. The code is bound to the configured endpoint/bot identity and profile. Pairing creates a separate revocable application session, expiring after `binding_days`. Logging out of the original app login afterwards does not revoke that separate connection; password changes/session revocation do.
4. Inspect your connections with `GET /api/v1/integrations/telegram/bindings`. Delete an owned binding with `DELETE /api/v1/integrations/telegram/bindings/BINDING_ID`. Revocation, account disablement, lost profile membership/ownership or session expiry stops subsequent work and queued delivery. A message already in flight cannot be recalled.

Each private Telegram user/chat has one active profile per configured bot. Redeeming a new valid code replaces that chat's prior grant and fences its queued work. Telegram numeric IDs come from authenticated Bot API updates; no destination is hard-coded. Group chats, forwarded messages, bot senders, old commands and unlinked users are ignored without reply. Administrators do not inherit private-profile access.

## Commands and notifications

| Command | Behavior |
|---|---|
| `/help`, `/start` | Show supported commands after linking |
| `/downloads` | Up to ten recent transfers in the linked profile |
| `/library` | Up to ten completed transfer/library entries in the linked profile |
| `/status DOWNLOAD_ID` | Current state, bytes and control version |
| `/pause DOWNLOAD_ID VERSION` | Pause using the existing authorized transfer controls |
| `/resume DOWNLOAD_ID VERSION` | Resume only if the current policy/resource/storage checks pass |
| `/cancel DOWNLOAD_ID VERSION` | Review cancellation; a separate `/approve` applies it and preserves imported media and normal partial retention |
| `/approve REVIEW_ID TOKEN` | Confirm a reviewed cancellation or watch change within two minutes |
| `/health`, `/storage` | Service/database response and administrator-only storage summary |
| `/missing [OFFSET]`, `/upcoming [OFFSET]` | Timestamped, profile-scoped tracker snapshots |
| `/synopsis TITLE_ID [reveal [OFFSET]]` | Reviewed English synopsis, hidden until explicitly revealed |

See [everyday chat tools](chat-tools.md) for confirmation, pagination and restore behavior introduced in 0.12.0.

Use the current version shown by `/status`. Stale controls are rejected; an already consumed valid `/approve` returns its stored result without repeating the action. Commands cannot act on another profile, even another profile owned by the same app user. See the [acquisition command table](interactive-acquisition.md#telegram-commands-when-connected-later) for `/search`, `/provider`, `/select`, `/confirm` and watch controls. Optional `/ask`, `/askep` and `/proposal` commands are described in the [assistant guide](assistant.md); ordinary messages are never silently sent to Gemini.

New profile inbox events after linking are relayed with a fixed event label and optional canonical episode ID. Source URLs, notification details, media paths and untrusted error bodies are not forwarded. Delivery does not mark the app inbox as read. Replies use plain text with link previews disabled. Profile/notification-channel presentation and interactive buttons will be refined in later Phase 2 work.

Updates are acknowledged upstream only after a durable transaction advances the saved offset. Persisted receipts contain only command names, validated IDs/versions and bounded generated responses. Replayed updates do not repeat work. A database-session advisory lock prevents competing poller processes. Notification receipts prevent repeated polling from repeatedly delivering the same event.

The Bot API's `sendMessage` does not offer a client idempotency key. Before sending, the worker records `sending`. A lost connection or crash can leave delivery uncertain; it records `uncertain` and does **not** automatically resend that message. Explicit rate-limit responses retain the receipt for retry after the provided delay. `GET /api/v1/integrations/telegram/deliveries` exposes only the owner's receipt identifiers/kinds/states. Users can request current status again; no exactly-once external delivery guarantee is claimed. [Telegram API protocol](https://core.telegram.org/bots/api)

## Backups and restore

Metadata backups include connection bindings/receipts and configuration paths, but **do not copy these separately managed Telegram/Gemini credential files**. Preserve those privately or replace them during recovery. Normal bundles still exclude media.

Restore revokes chat sessions/bindings, consumes pending pairing codes, drops unsent chat work and suspends every restored bot state **before a restored worker can contact the external service**. This prevents a restored copy from acknowledging updates or sending queued messages for the original bot. Review configuration and the separate restored database before activating anything. The authenticated admin operation `POST /api/v1/integrations/telegram/reactivate` with `{"confirm": true}` releases the configured bot's restore suspension; users must link profiles again. Never run two deployments with the same bot token simultaneously.

The [operations guide](operations.md) remains the authority for database/media recovery. Populated Telegram history refuses a lossy schema downgrade; compatible rollback preserves whether the optional worker was active.

## Development validation

The [combined Phase 2 acceptance and operating guide](phase-2-acceptance.md) covers installed processes, crash recovery, delivery failures and fresh restore/reactivation using local fixtures. The [requirements review](phase-2-coverage.md) distinguishes current command support from the remaining chat/assistant features.

Run `tools/test_foundation.py --pytest-args tests/test_telegram.py tests/test_backup.py` in the Linux development environment against its disposable database. Tests use an original synthetic token, a local simulated HTTP Bot API and generated media. They do not create a real Telegram bot, contact Telegram/Gemini or send messages to people. WSL evidence does not establish live-service or physical-server acceptance.

Application 0.13.0 exposes sequential predecessor waits in the existing optional bot status commands. See [sequential downloads](sequential-downloads.md). Household connections remain disabled/unconfigured, and no live Telegram/Gemini acceptance is claimed.

Application 0.14.0 supports private inline callback queries in addition to ordinary messages. Menus are bound to the current bot/profile/login and expire; group/forwarded/unlinked callbacks cannot act. Restore invalidates every menu and clears outgoing keyboards. No new household connection setting is enabled. See the [guided chat contract](guided-chat.md).

## Pre-UI extension

Application 0.15.0 adds reviewed `/preferences`, `/monitor`, `/notifications`, `/progress`, `/history`, `/diagnostics`, administrator `/largest`, `/metadata`, `/sources`, `/anime`, `/plot`, `/similar` and `/calendar` flows. See [pre-UI controls](pre-ui-controls.md). Metadata is a separate opt-in public TVmaze connection without credentials, not a Gemini dependency or acquisition grant. Household connections remain unchanged/disabled. Notification modes filter delivery without deleting the persistent inbox; restore retains preferences under revoked bindings.


## Editable Gemini connection

Application 0.18.1 adds private runtime Gemini settings in the administrator UI. See [the connection, credential and recovery contract](gemini-settings.md). Native Telegram configuration is unchanged. The runtime Gemini document is separately managed credential material and excluded from metadata backup bundles.
