# Phase 2 coverage against the original brief

Reviewed on 26 November 2026 against sections 15 and 24 of the [original brief](project-brief.md). Application **0.15.0 / 0017_transfer_notices** completes the [pre-UI development checklist](pre-ui-completion.md) for the supported source contracts. See the [controls guide](pre-ui-controls.md) and [Milestone 2.8 evidence](milestone-2-8.md). This is development readiness for UI work, not completion of every original production/provider requirement.

| Requirement | Delivered behavior | Limits / remaining acceptance |
|---|---|---|
| Authorized Telegram users and profiles | Private pairing, revocable grants and current owner/session/profile checks; unlinked/group/forwarded actions rejected | Real connection deferred by user |
| Interactive search and ambiguity | Local title/season/episode menus; AniLiberty discovery; TVmaze previews; explicit identity and episode mapping | No fuzzy automatic confirmation; supported source contracts only |
| Anime, movies and TV | Generic catalogue/search/policy support; AniLiberty acquisition; TVmaze series/anime metadata | User left movie/TV acquisition unconfigured; TVmaze has no movie catalogue; additional named anime providers unavailable |
| English synopses | Attributed candidates, full guided English review, spoiler-hidden display and pagination | Review required; language labels are not approval |
| Episode and DUB selection | Exact parts/episodes, eligible DUB/quality releases, ordered batch review and explicit gaps | Up to 200 episodes per bounded batch; specials/cours preserve explicit identities |
| Saved preferences | Reviewed global/title DUB, quality, provider, subtitles and automation policies | Chat offers bounded presets; API retains the full policy contract |
| Confirmed downloads | Atomic enqueue, replay protection, shared transfers and completion-gated sequential order | Current permissions/resources required; no new household download in this milestone |
| Progress and controls | Bytes/rate/state/waits, paginated history/filters, reviewed stop/cancel/skip | Rich visual/live presentation belongs to UI |
| Watchlists and monitoring | Reviewed modes, enable/disable, notifications and explicit automatic grants, separate policy opt-in | Grants can authorize future matching downloads; reviews disclose this |
| Missing and upcoming episodes | Snapshot reconciliation plus mapped TVmaze air dates/staleness | Broadcast date is not DUB availability; metadata refresh is explicit |
| Storage and health | Profile-safe worker/provider diagnostics; administrator totals/largest titles from library records | Snapshot is not live disk measurement; ProLiant not tested |
| Notifications | Title/episode/DUB text; all/important/muted; manual/watch receipts and restart deduplication | Real delivery deferred; uncertain sends are not blindly repeated |
| History | Profile-paginated transfers, failure views and durable backend receipts | Broad orphan/log/history retention remains maintenance backlog |
| Natural-language assistance | Validated intents route to actual retrieval or guided batch/missing/DUB/watch/preferences; storage answers computed locally | Real model quality/contract/account limits await configuration; no background calls |
| Plot discovery and similar titles | Text retrieval from current reviewed English synopses with canonical links and attribution | Metadata overlap, not personalized/semantic recommendations; limited by reviewed catalogue coverage |
| AI confirmation boundary | Model proposes navigation; current authority, dependencies and separate review remain required | No model identity/permission/automation authority |
| Failure/injection boundaries | Strict shapes, minimal context, child deadlines, backoff and durable uncertainty; independent local controls | Live service changes require future contract checks |
| Backup and restore | Actual separate-DB restore preserves history/preferences; revokes sessions/bindings, clears menus/previews/proposals and quarantines automatic work | Metadata bundles exclude media; off-host destination and physical hardware checks remain open |

## UI readiness and deployment boundaries

The planned backend/chat development gate is complete. UI design and client implementation over these contracts is the next product step. Streaming/playback sessions, viewing progress and native player integration belong to that client phase and are not implemented by this milestone.

The user will connect Telegram/Gemini later and explicitly chose no movie/TV acquisition source. TMDB stays disabled. TVmaze is implemented and its public contract passed an isolated live smoke; household metadata remains disabled until setup. No extra named acquisition provider is claimed.

The unavailable ProLiant, storage/mount/reboot/performance checks, off-host/media backup destination and long unattended observation remain deployment work. Broad orphan/history/log pruning and automatic adoption of manually copied media remain the previously documented maintenance backlog; rescans report unknown files without silently importing or deleting them. These remain visible original requirements, not capabilities inferred from a passing pre-UI test. All work remains local and uncommitted.
