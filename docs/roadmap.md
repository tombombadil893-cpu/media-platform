# Phase 1 roadmap

Current user-reported issues and next actions are tracked in [the project to-do list](todo.md): broken downloads, English presentation and better providers.

Phase 1 was approved on 23 November 2026. Milestone completion requires evidence; a working intermediate MVP is not completion of the whole phase.

This page records the historical Phase 1 acceptance baseline. The current development release is **0.20.0**, adding [multilingual catalogue-first discovery](anime-discovery.md) alongside [anime download strategies](anime-library.md), the reorganized Settings overview and simplified [Gemini setup](gemini-settings.md). Optional connections remain administrator-controlled; implementation acceptance sends no live model requests. See the [coverage review](phase-2-coverage.md) for remaining original requirements and [the current milestone report](milestone-3-5.md) for validation/installation evidence. Earlier milestone paragraphs below describe their historical acceptance state.

Current status: **Milestone 1.10 passes development acceptance for the implemented backend**, using installed application **0.8.0**; see the [report](milestone-1-10.md). The installed-wheel demonstration passed crash recovery, profile isolation, a ten-minute unattended/provider-outage check, duplicate prevention, restart/scanning and fresh metadata restore. Eleven native recovery/backup tests were rerun successfully; the unchanged application's prior full regression baseline remains **269 passing tests**. Today's missed backup caught up after WSL startup, and that actual household bundle restored successfully into an isolated cluster. The real Russian-dubbed episode remains healthy, with zero household watches. Physical-server validation and the deferred scope below remain open; this is not completion of every original Phase 1 requirement.

| Milestone | Deliverables | Acceptance focus |
|---|---|---|
| 1.1 Environment and providers | WSL/Ubuntu validation, native dependencies, provider matrix, permitted fixtures, deferred server inventory | Reproducible checks and explicit unresolved prerequisites |
| 1.2 Foundation | Configuration, migrations, users/profiles, API/CLI, systemd, durable jobs, logs | Installation, authorization, session revocation, job recovery |
| 1.3 Catalogue and matching | Canonical identities, aliases, source observations, episode mappings, English synopsis selection | Multilingual matches, ambiguity, cours/specials, persistent corrections |
| 1.4 Policies and plans | Candidate contracts, selection modes, DUB and quality rules | No subtitle-to-voice confusion, strict preferred DUB, confirmation replay protection |
| 1.5 HTTP and import | Transfers, resume, verification, reservations, import journal | Changed objects, ignored ranges, disconnects, corruption, disk/mount failures, crashes |
| 1.6 Tracker and MVP | First permitted adapter, polling, missing detection, notifications | Idempotent tracking, availability versus announcement, isolated provider failures |
| 1.7 Torrents and batches | Torrent recovery, file selection, batch/season plans, monitoring modes | Piece integrity, overlapping requests, future cutoff, approved no-seeding cleanup policy |
| 1.8 Complete policies and metadata | Four DUB modes, retained upgrades, quality rules and priority; first named provider alongside the manifest contract; TMDB deferred by user, optional Gemini and further provider coverage unenabled | Explainable choices, delayed fallback, retained originals, profile isolation, real Russian-DUB import; AI-specific acceptance deferred with the integration |
| 1.9 Operations | Scheduling, bandwidth, rescanning, backup/restore, upgrades/rollback, viable additional providers | DST, reconciliation, fresh restore, migration compatibility, redaction |
| 1.10 Acceptance | End-to-end demonstration and operational documentation | Crash recovery, unattended run, profile isolation, duplicate prevention, restore |

Outstanding scope: production ProLiant/storage/reboot/performance validation, protected off-host and media backup policy, broader named-provider coverage, optional metadata/Gemini integrations, broad orphan/history/log retention and automatic adoption of manually copied files. TMDB remains disabled at the user's request. AniLiberty is the only named acquisition adapter; `manifest_v1` is a configurable source contract, not another named site. The ten-minute WSL observation does not establish overnight or long-term production reliability. Use the [acceptance guide](acceptance.md) to reproduce the demonstration and review production prerequisites.

Phase 2 was approved on 25 November 2026, with optional user-configured Telegram/Gemini connections. See [the Phase 2 roadmap](phase-2-roadmap.md). The user approved the reviewed website implementation on 26 November 2026. Version 0.16.0 implements the web client; see [its guide](web-client.md) and [release evidence](milestone-3-1.md). Desktop/native playback, Android remote and the TV application remain future scope.

Production host checks deferred because the server is unavailable remain open, even if the development environment passes. Unverified provider permissions remain open and do not become implied approval through a passing API request.
