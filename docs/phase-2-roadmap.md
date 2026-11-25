# Phase 2 — Optional Telegram and Gemini controls

Approved on 25 November 2026. The user will configure their own connections when the app is ready. No personal tokens, chat IDs, endpoint URLs or model selections are built into the application. Integrations are independently optional; ordinary API, worker and download operations remain usable without them. Real external connections remain disabled during this development increment.

Current status: **Milestone 2.3 passes optional-assistant acceptance**, with application **0.11.0** installed. The full suite passes **353 tests**; installed API/bot/download-process acceptance proves proposals require separate selection/review/confirmation and ordinary controls survive model outages. Both household integrations remain disabled/unconfigured, with no new household media or watches. See the [milestone report](milestone-2-3.md), [assistant guide](assistant.md), [workflow guide](interactive-acquisition.md) and [setup guide](integrations.md). Next is **Milestone 2.4**, consolidated Phase 2 acceptance and operations; live connections stay deferred until the user elects to configure them. New provider title/episode/torrent-file mappings remain explicit operator decisions.

| Milestone | Deliverables | Acceptance |
|---|---|---|
| 2.1 Optional connection and Telegram foundation | External configuration/private credential files; connection status; profile pairing/revocation; separate polling worker; download/library status and versioned pause/resume/cancel; notification delivery receipts | Local simulated Bot API, no unconfigured network activity, authorization/revocation/isolation, duplicate-update handling, safe delivery failures, restore quarantine |
| 2.2 Interactive acquisition | Provider discovery, episode/DUB selection, reviewed plan confirmations, watchlist management, ambiguity handling | Existing plan/permission controls preserved; repeated commands cannot queue duplicates |
| 2.3 Optional Gemini assistant | Configurable API/model, bounded structured proposals, deterministic validation and explicit acquisition confirmation | No AI authority over identity, permissions or execution; provider/model failures preserve ordinary controls |
| 2.4 Phase 2 acceptance | End-to-end chat workflow, operational documentation and connection setup instructions | Simulated service coverage plus an explicitly configured live test when the user elects to connect services |

The Phase 1 report's deferred production/provider/backup work remains open. Phase 3 and later require separate approval. The user is not being asked for credentials during foundation development.
