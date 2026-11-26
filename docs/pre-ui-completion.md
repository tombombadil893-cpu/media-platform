# Pre-UI completion checklist

Authorized 26 November 2026: finish the remaining backend and Phase 2 work before graphical clients. Completed as 0.15.0 / `0017_transfer_notices`; the starting baseline was 0.14.0. Work remains local and uncommitted.

## Development work

- [x] Reviewed saved DUB/quality/provider policy editing, including title overrides and automation opt-ins, through chat.
- [x] Guided monitoring creation/editing, explicit automatic grants, cancellation buttons and paginated progress/history.
- [x] Useful title/part/episode/DUB notification text and per-connection delivery preferences.
- [x] Profile-safe diagnostics and administrator storage breakdown backed by actual library records.
- [x] Guided source onboarding and explicit episode/file mapping review; retain independent source permission and acquisition confirmation.
- [x] Credential-free metadata integration with reviewed English synopsis/provenance workflow and supported release-schedule evidence.
- [x] Validated plot discovery and similar-title retrieval with evidence and explicit missing-data outcomes.
- [x] Broader assistant intents routed through real retrieval and guided selection/review: title/episode/batches, missing episodes, DUB availability, storage, watch and policy changes.
- [x] Focused regression, full isolated suite, installed simulated end-to-end acceptance, upgrade and actual separate-database restore; household configuration/media preserved.
- [x] Reconcile the original requirements, update operating documentation and report what is ready for UI.

## Explicitly deferred or unconfigured

The user will connect Telegram and Gemini later; no real messages, model calls, personal endpoints or credentials are configured during development. TMDB stays disabled. On 26 November the user confirmed there is no movie/TV acquisition source and requested leaving it unconfigured. Generic catalogue/search/policy capabilities still support those media kinds. Additional release providers without a supported contract remain unavailable, not fictional adapters.

The physical ProLiant, storage/reboot/performance acceptance, off-host/media backup destination and long unattended production observation require the unavailable server or operator choices. WSL and metadata-backup acceptance must remain labelled accordingly. Graphical presentation, streaming/player sessions, desktop clients, Android and TV clients belong to subsequent UI/client work.

## Progress

Completed: 441 regression tests, both installed generated-media acceptance workflows, live isolated TVmaze check, native upgrade, household preservation and actual separate-database restore. See [Milestone 2.8](milestone-2-8.md). The checklist closes the planned pre-UI development gate within supported source contracts; the [coverage review](phase-2-coverage.md) preserves outstanding deployment/provider and previously documented maintenance requirements. No UI implementation has started.
