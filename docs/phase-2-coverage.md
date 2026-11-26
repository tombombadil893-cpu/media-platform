# Phase 2 coverage against the original brief

Reviewed on 26 November 2026 against sections 15 and 24 of the [original brief](project-brief.md). Application 0.11.0/schema `0011_assistant` is the baseline. Passing development acceptance covers the implemented behavior; it does not close every original Phase 2 requirement. Real Telegram and Gemini connections remain intentionally unconfigured.

| Requirement | Delivered behavior | Remaining work |
|---|---|---|
| Authorized Telegram users and profile separation | Private-chat pairing, expiring/revocable grants, owner/session checks, ignored unlinked/group traffic | Real-account connection acceptance when the user chooses |
| Interactive search and ambiguous results | Local title search returns separate identities; explicit title/episode/candidate commands; AniLiberty title discovery | Buttons and simpler selection flow; operator onboarding of new provider episode/file mappings |
| Anime, movies and TV | Local catalogue can represent/search all three types; AniLiberty is the named acquisition adapter | Named movie/TV providers and broader anime coverage; no claim of live movie/TV acquisition |
| English synopses | Backend stores provenance and serves reviewed English text | Bot synopsis command, richer live metadata source and review workflow; TMDB remains disabled |
| Season/episode selection | Explicit parts and paginated episodes, individual candidate review; batch backend exists | Bot season/multi-episode selection and batch confirmation |
| Russian DUB, provider and quality choices | Candidate options expose available evidence; selection enforces saved policy; strict preferred DUB never falls back | Editing DUB/quality preferences within chat; clearer provider/quality navigation |
| Downloads after confirmation | Separate selection, short-lived review/challenge and atomic confirm/enqueue; replay preserves one transfer | Real-service acceptance; easier interaction without copying IDs |
| Progress, pause, resume and cancel | Profile-scoped status/bytes/version; explicit versioned control commands | A separate review/confirmation step for cancellation, as requested in the broader brief; improved progress presentation |
| Watchlists and monitoring | Notify-only creation, mode changes, explicit enable/disable; automatic grants remain separately controlled | Guided confirmation of automation-rule changes and setting automatic grants through chat |
| Missing and upcoming episodes | Backend distinguishes announced/available/eligible/downloaded and tracks missing episodes | Dedicated chat queries, presentation and bounded assistant intents |
| Storage and health | Backend readiness, storage status and scans | Owner/admin-appropriate chat summaries and assistant read-only queries |
| Download and preferred-DUB notifications | Durable per-profile inbox, generic fixed-label Telegram relay, restart deduplication; uncertain sends are not blindly repeated | More useful title/episode/DUB wording, channel preferences and live delivery acceptance |
| Recent history | Recent profile downloads/library and durable backend audit/history | Richer chat history/filtering; broad retention remains separate operations work |
| Natural-language assistance | Explicit `/ask` proposes a bounded search/navigation step; `/askep` proposes an eligible release for a supplied episode | Multi-step title/episode resolution, missing-episode/batch requests, storage questions and confirmed watch/configuration intents |
| Plot-based discovery and recommendations | Not implemented | Suitable metadata and a separately validated retrieval/recommendation flow |
| AI cannot act without confirmation | Strict proposal contract, no model execution authority, normal selection/review/confirmation still required | Maintain these boundaries as additional intents are added |
| Prompt injection and service failures | Strict output validation, no arbitrary tools/commands, minimal context, deadlines, rate limits, durable uncertainty; ordinary controls work independently | Live model quality/contract and account-limit checks after configuration |
| Backup and restore | Separate database restore revokes sessions/bindings, drops unsent messages, invalidates proposals and suspends connections before network use | Physical-server/off-host/media backup acceptance remains open |

## Next development increment

Milestone 2.5 should address the everyday chat gaps first: health/storage summaries, missing/upcoming episodes, reviewed English synopsis display, and confirmation for cancellation and monitoring changes. Continue with guided title/season/DUB selection and batch requests. Broader natural-language discovery/recommendations depend on metadata coverage and should remain explicit outstanding items until implemented or deliberately deferred by the user.

These are requirements from the approved Phase 2, not authorization to start Phase 3. Before proposing Phase 2 as complete, reconcile every remaining row with the user; do not silently turn a narrower acceptance pass into completion of the full brief. Web/desktop playback, Android remote and TV clients remain later phases.
