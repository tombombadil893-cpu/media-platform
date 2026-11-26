# Optional Gemini assistant — Milestone 2.3

This page retains the initial assistant contract; [0.15.0 pre-UI controls](pre-ui-controls.md) add guided batch/watch/preferences intents and locally computed retrieval, storage and schedule answers.

Application 0.11.0 adds **read-only structured proposals** through the API and optional Telegram controls. Gemini and Telegram remain disabled and unconfigured on the household installation. No endpoint, personal key, destination or Gemini model is built into the defaults. Core search, policies, watches and downloads work independently of the assistant.

## What the assistant can suggest

- A local title search, or an AniLiberty search when requested.
- A release to review from the explicitly supplied canonical episode's current candidate options.
- Opening the episode's options to inspect eligibility/rejection reasons.
- Opening downloads, library or watches.
- Opening health, administrator-only storage, missing episodes or upcoming announcements (0.12.0). These are navigation suggestions; the model receives no corresponding private summaries and ordinary command authorization still applies.
- A fixed clarification when an episode is missing, the request is unclear, or an action is unsupported.

Gemini cannot create identities/mappings, grant permissions, change policy, add watches, control transfers or confirm downloads. Its response is parsed into a strict allowlisted contract; arbitrary commands, tool calls, URLs, extra fields and invented candidate references are rejected. No raw model explanation is rendered as an application instruction. The application builds the next command itself from validated data.

For release suggestions, the caller supplies an exact episode ID. Up to twenty current options are sent with opaque references such as `c0`, quality/audio summaries, saved policy constraints and rejection reasons. References bind only to that request's candidates. A suggested release must be eligible, and its current dependency fingerprint is checked again after the model call and when the receipt is read. A policy, identity, evidence or permission change invalidates a stale suggestion. A model suggestion cannot override preferred-only DUB requirements.

The user then sends the suggested ordinary command, reviews the resulting plan, and separately confirms it through [the existing acquisition flow](interactive-acquisition.md). An assistant call itself creates no plan or download. The final download worker still performs its normal runtime authorization and media verification.

## Explicit requests and privacy

Only an explicit assistant request sends text to Gemini. Ordinary Telegram messages and commands are not silently forwarded. Requests are independent; the assistant has no persistent conversation history. Include the necessary context in each request.

Input is limited to 1,000 characters. URLs and control characters are rejected. The outbound request includes that text and, only when an episode is explicitly supplied, its title/part/number and the bounded release/policy summaries. It excludes account/profile IDs, canonical/candidate UUIDs, login/confirmation tokens, source URLs, resource paths, unrelated library/watch history and private connection credentials. The API key is sent only in the authentication header to the configured endpoint.

Durable assistant receipts store a request fingerprint and validated proposal, not the raw prompt or raw provider response. A Telegram request temporarily keeps its bounded text in the pending command queue so it can be processed; processing, dropping or unlinking clears that payload. Pending text can remain while the bot worker is stopped, and private metadata backups can include pending queue data. Completed receipts are not a chat transcript. Existing broad history-retention work remains deferred.

## API and Telegram

Authenticated owner-only routes:

| Route | Contract |
|---|---|
| `POST /api/v1/assistant/profiles/{profile_id}/proposals` | `{message, episode_id?}` plus a unique `Idempotency-Key` header |
| `GET /api/v1/assistant/profiles/{profile_id}/proposals/{id}` | Read the receipt from its original login session; revalidate any release suggestion |
| `POST /api/v1/integrations/gemini/reactivate` | Administrator-only `{confirm: true}` after restore review and local connection configuration |

Proposal responses contain their ID, state, expiry, validated suggestion, application-generated command and a fixed error code when applicable. They always report `execution: human_review_required`. There is no assistant execution/confirmation endpoint.

When the optional bot is connected later:

| Command | Meaning |
|---|---|
| `/ask REQUEST` | Ask for a bounded navigation/search suggestion |
| `/askep EPISODE_ID REQUEST` | Ask about the explicitly selected episode's release options |
| `/proposal PROPOSAL_ID` | Inspect the existing receipt without another model request |

For example, `/ask Find an anime called My Example Title` can suggest `/search My Example Title`. After choosing an episode through `/title`, `/askep EPISODE_ID Suggest a Russian DUB` can suggest an ordinary `/select` command. That still leads to the normal review and `/confirm` step. This example is a workflow illustration, not an assertion that such media exists.

## Later connection setup

Use the same private service-owned credential-file rules as [Telegram setup](integrations.md). The file contains the API key, not a JSON credential document. It must be a regular private file owned by the service user; symlinks/hardlinks and unsafe permissions are rejected. The existing household configuration is unchanged. When ready, the operator supplies:

```toml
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

Replace the placeholders and explicitly enable the connection when ready, then restart the API and any configured Telegram worker. The base URL includes the API version path supported by the selected model. The app appends `/models/{model}:generateContent`; it uses `x-goog-api-key` authentication and JSON Schema structured output via `generationConfig.responseJsonSchema`. These follow Google's [generateContent reference](https://ai.google.dev/api/generate-content), [structured output guide](https://ai.google.dev/gemini-api/docs/structured-output) and [API key guide](https://ai.google.dev/gemini-api/docs/api-key), reviewed on 25 November 2026. Choose a model supporting this contract. Live account/model compatibility remains unvalidated until the user connects a real service.

`integration-status` and admin `GET /api/v1/integrations` read local configuration only. Missing model selection reports `gemini_model_required`; `configured` does not prove a successful network connection. The API status also exposes `restore_review_required`. No Gemini daemon, background conversation or scheduled model request is installed.

## Boundaries, failures and replay

Network work runs in a dedicated child process with parent-death termination and an overall deadline of the configured timeout plus five seconds. TLS is verified, environment proxies are disabled, redirects are refused, and response/input sizes are bounded. Incomplete, blocked or malformed model responses are not usable proposals. Tools and automatic retries are absent.

Requests reserve a durable receipt before outbound work. The same idempotency key and input return the same receipt without another model call; changed input/session/configuration requires a new key. A concurrent duplicate can see `requesting`. A crashed/interrupted request becomes `uncertain` after its deadline and is never retried automatically. Use ordinary controls or submit a new explicit request. HTTP errors/timeouts never queue media.

The default allowance is twenty requests per hour per owner, shared across that owner's profiles, with a global ten-second minimum interval. Provider rate-limit responses extend the shared cooldown. These are application limits, not claims about provider quotas or pricing. Proposals expire after ten minutes. Session/ownership revocation prevents publication to the revoked session; missing or unreadable credentials block new calls.

Schema `0011_assistant` adds `assistant_control` and `assistant_turns`. Restore suspends assistant calls, invalidates prior proposals and revokes sessions before use. Operator review/reactivation and new user input are required; restored requests never resume themselves. Populated assistant state refuses a lossy downgrade. API/bot shutdown, installation and backups retain the existing native maintenance workflow. Keys remain outside ordinary metadata bundles and must be managed separately.

Development acceptance uses local simulated Gemini/Bot HTTP services and original generated media. It validates protocol handling and application boundaries, not the language quality or availability of a real Gemini model.

## Broader guided intents in 0.15.0

Validated batch/missing/DUB, plot/similar, calendar, watch and preferences intents now open the existing guided selection/review flow. Exact title/episode mapping and separate acquisition/automation approval remain mandatory. `/assist TURN_ID` resumes a current actor/profile/session-bound proposal. Administrator storage and diagnostics answers are computed from local records, with no private totals or synopsis prose sent as model context. Plot/similar results use current reviewed English metadata and may be empty. See the [pre-UI controls](pre-ui-controls.md) for commands, limits and evidence. Live model quality remains untested while Gemini is unconfigured.
