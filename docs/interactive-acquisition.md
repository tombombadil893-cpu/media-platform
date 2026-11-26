# Interactive acquisition — Milestone 2.2

Application 0.10.0 introduced a deterministic search, selection and confirmation workflow to the authenticated API and optional Telegram worker, reusing the existing catalogue, policies, plan challenges, download queue and watches. Application 0.11.0/schema `0011_assistant` adds optional [Gemini proposals](assistant.md) without changing this explicit review/confirmation path. Telegram and Gemini remain disabled/unconfigured on the household installation.

## Search and review

Local search returns up to ten distinct canonical title matches with years and IDs. Similar titles are suggestions, never identity confirmations. Choose the exact title, then its season/cour/special and episode. Episode pages contain ten entries and a next offset. Options show candidate IDs, provider, resolution, codec, byte size, selected audio/DUB group and policy rejection reasons. Selecting an exact candidate cannot override a preferred-only DUB rule, source permission or missing identity evidence. Change saved policy explicitly through the existing planning API when desired.

AniLiberty discovery uses the official [`GET /app/search/releases?query=...` contract](https://api.anilibria.app/api/docs/v1/) (publisher OpenAPI inspected on 25 November 2026). It requires an enabled, unexpired reviewed AniLiberty feed, enrolled storage and the existing provider-origin allowlist. Search runs in a dedicated child process with parent-death termination, bounded transport/output, no redirects/proxy credentials, and the same cross-process provider lock and cooldown used by polling. A request reserves at least 60 seconds of shared provider budget; provider Retry-After extends it. Local catalogue search remains available during provider outages/cooldown.

Remote results are transient, sanitized title/year/provider-ID data. Search neither stores a live catalogue dump nor downloads metainfo/media. Only an exact provider record ID with a current confirmed local mapping links to a canonical title. Other matches say `review_required`; similar names never create mappings. Even a confirmed title result has `acquisition_ready: false`: episode mappings, reviewed file selection, fresh candidate/resource evidence, policy and confirmation remain separate requirements.

**New provider titles still require operator onboarding through the existing catalogue/feed APIs.** For AniLiberty this includes explicit release, episode, torrent and file selection as described in [the adapter guide](aniliberty.md). Milestone 2.2 does not infer torrent file numbers, import an entire remote season automatically or add another named provider. The interactive acquisition path uses the releases already reviewed and published into the app.

## Confirmation and duplicate handling

Selection creates an idempotent manual plan and starts no transfer. Read the review and request a challenge. The existing two-minute, one-use, login-session-bound challenge applies. Submit its raw token only in the confirmation JSON body; the chat parser hashes it before persisting a command. The short-lived outgoing Telegram review necessarily contains that challenge until delivery; delivery/uncertain/drop processing clears the reply. Personal connection credentials are never included.

The new acquisition confirmation endpoint authorizes the plan and enqueues its selected resource in one database transaction. It repeats ownership/session, current policy, identity, DUB, source permission and resource/storage checks. A missing resource rolls the transaction back without consuming the challenge. Changed dependencies invalidate the plan; stale selections require a new review. Queue workers retain their ordinary runtime validation.

Profile locking serializes competing selections. Repeated commands, concurrent confirmations and replay after a process restart cannot create another interactive transfer for the same profile/episode. An existing completed, active, paused, cancelled or failed transfer is returned for inspection rather than replaced. This workflow is not the separate DUB-upgrade operation. An already accepted plan may return its existing transfer receipt to its currently authorized owner without consuming a new token; this never creates new work.

## API

All routes begin `/api/v1/acquisition/profiles/{profile_id}` and require a bearer login. Owner authorization protects acquisition and watch changes. Options retain the existing shared-profile read permission. There is no administrator bypass of profile ownership.

| Method and suffix | Request / result |
|---|---|
| `POST /search` | `{query, provider: "local" or "aniliberty"}`; distinct matches |
| `GET /titles/{title_id}?offset=0` | Explicit parts/episodes and currently mapped feed IDs |
| `GET /episodes/{episode_id}/options` | Existing policy evaluation, selected audio, quality and rejection reasons |
| `POST /selections` | `{episode_id, candidate_id}` plus `Idempotency-Key`; plan or existing transfer |
| `POST /plans/{plan_id}/challenge` | `{version}`; one-time token and expiry |
| `POST /plans/{plan_id}/confirm` | `{version, token}`; atomic confirmation/queue and transfer receipt |
| `GET /watches` | Profile watches and current versions |
| `PUT /watches` | Existing `WatchSet` contract; automatic defaults false |
| `PATCH /watches/{watch_id}` | Versioned enable/disable or monitoring-mode change |

No source URL, private resource path or connection credential appears in these responses. Existing lower-level planning/download/tracking endpoints remain available.

## Telegram commands when connected later

Link a private chat to an owned profile using [the integration guide](integrations.md). The bot uses deterministic commands, not natural-language interpretation or interactive buttons.

| Command | Action |
|---|---|
| `/search TITLE` | Search the local catalogue |
| `/provider TITLE` | Search the configured AniLiberty API; unmapped results require review |
| `/title TITLE_ID [OFFSET]` | Choose an explicit episode/part and inspect feed IDs |
| `/options EPISODE_ID [OFFSET]` | Five release options per reply, including DUB/quality/reasons |
| `/select EPISODE_ID CANDIDATE_ID` | Review the exact eligible selection and obtain a confirmation command |
| `/review PLAN_ID` | Refresh a proposed plan's challenge, invalidating its old token |
| `/confirm PLAN_ID VERSION TOKEN` | Confirm exactly the reviewed choice and queue it |
| `/watch FEED_ID TITLE_ID MODE` | Review creation of a notification-only watch; automatic acquisition stays off |
| `/watches` | List watches and versions |
| `/watchmode WATCH_ID VERSION MODE` | Review a change to the watch's monitoring mode |
| `/unwatch WATCH_ID VERSION` | Review disabling monitoring without cancelling downloads or deleting media |
| `/rewatch WATCH_ID VERSION` | Review re-enabling monitoring with the saved grants |
| `/approve REVIEW_ID TOKEN` | Apply the separately reviewed monitoring change within two minutes |

From 0.12.0, each watch mutation requires a separate durable approval. Reviews show the resulting enabled/mode/automatic state, revalidate dependencies when approved and survive restarts. See [everyday chat tools](chat-tools.md) for expiry, replay and restore behavior. The authenticated API retains its existing versioned contracts.

Modes are `existing_only`, `future_only`, or `existing_and_future`. Changing a mode preserves whether the watch is enabled; `/rewatch` is the explicit enable action. Existing watch edits retain the separate automatic grant and notification preference. Automatic acquisition still needs both explicit watch and policy opt-ins through the app. Repeated watch creation cannot duplicate a watch, and old versions cannot overwrite newer changes. Unlinking/revoking the paired session prevents future commands, including queued confirmations; accepted downloads retain their ordinary controls. Chat lists show up to fifteen watches; the existing tracking API provides paginated access to longer lists.

Provider outages return a fixed error without leaking upstream responses. Delivery uncertainty retains the foundation's no-blind-resend policy; use `/review`, `/status`, `/downloads` or `/watches` to inspect the committed state. A new review can rotate an expired/undelivered challenge while the underlying plan remains valid.

For guided selection without copying IDs, use the [0.14.0 inline menu flow](guided-chat.md). It layers title/season/episode and eligible release/DUB choices onto existing canonical identities and batch planning. Provider discovery and operator mapping remain separate; no remote result automatically becomes an identity or authorized download.

## Guided source enrollment in 0.15.0

`/anime TITLE` now previews AniLiberty release/torrent files and builds an explicitly reviewed multi-episode selection. Existing selections are retained, every source episode/file pair is chosen explicitly, canonical dependencies are rechecked and saving disables polling. Separate reviewed activation preserves the existing acquisition permission and automatic watch/policy boundaries. `/sources` offers explicit identity/episode/synopsis review; `/metadata TITLE` uses opt-in TVmaze observations only. The new read-only `POST /api/v1/acquisition/profiles/{profile_id}/provider-preview` accepts release/torrent IDs and returns sanitized preview evidence. See [the operating guide](pre-ui-controls.md); no household feed expansion was performed.
