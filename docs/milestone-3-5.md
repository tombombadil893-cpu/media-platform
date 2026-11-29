# Milestone 3.5 — Multilingual catalogue-first discovery

30 November 2026. Application 0.20.0 / schema 0022_anime_discovery.

The user approved separating title discovery from acquisition providers, persistent aliases/cache, progressive independent provider checks and saved provider preference, and requested deployment without Git publication. The implementation and its privacy/authority/bounds are documented in [anime discovery](anime-discovery.md).

Initial isolated acceptance passed 35 tests across discovery, grouped search and artwork. Additional regression and final server evidence are recorded below after validation. DOM checks passed progressive results, stopping settled search polling, independent provider states, English/Russian aliases, all three strategy actions, preference saving and no acquisition on navigation. Existing strategy and Settings DOM checks also passed.

The expanded regression passed **66 tests** covering discovery, strategies, grouped search, artwork, web search and backups. All **eight** final discovery guards passed after the library-status filter adjustment; these overlap the larger suite. Migration roundtrip/schema drift and preservation of populated foundation/catalogue/planning/download rows passed. Populated restore retains public discovery metadata and preferences while keeping executable strategies quarantined. TypeScript build, Ruff, changed-module mypy and diff checks passed; frontend lint retains nine existing warnings and the production bundle size advisory. See [the sanitized receipt](evidence/anime-discovery.json).

Live read-only metadata acceptance verified the fixed shikimori.io API and artwork through the application's pinned Linux transport. Tests use generated fixtures for provider behavior and acquisition; no household strategy/download or Gemini call is created by acceptance. WSL and the Ubuntu KVM deployment are not physical ProLiant evidence.

## Server deployment and measured smoke

Installed on the existing Ubuntu 26.04 KVM server after verifying backup backup-20261129T225318Z-70b8fb46 (0.19.0/schema 0021). Wheel SHA-256: 13730a3f25a9be889962a7db57936069fcfa51b28becbcb830fdb188409c344c. The active release is /opt/media-platform/releases/13730a3f25a9be88; the API/worker are active and HTTPS readiness reports 0.20.0. The approved anime_catalogue_enabled setting was enabled; other native configuration and the private Gemini runtime were preserved.

One authenticated LAN smoke measured:

| Operation | Elapsed |
|---|---:|
| First search response, background lookup pending | 173 ms |
| Fresh online lookup complete, including polling interval | 3,455 ms |
| Cached English search | 99 ms |
| Cached Russian-alias search | 82 ms |
| Initial detail response while providers were checking | 90 ms |

These are observed request timings for the Black Lagoon sample, not guaranteed page-render or provider timings. Both name searches found metadata ID 889. Its poster returned HTTP 200. Independent checks subsequently found the Russian-title Animevost release with 12 listed episodes and the AniDUB release; AniStar returned no match. AniDUB reported no resolvable episode entries, which remains explicit rather than fabricated availability. The household has no configured AniLiberty API origin, so it is not presented as an available source.

The served website uses index-BoQ0_QTc.js. Existing account/profile/asset/transfer/strategy counts and model receipt count were checked before/after; public search metadata is the only new acceptance data. No household acquisition or live model call was performed. Work was initially retained without Git publication; the user subsequently authorized publication after adding the feedback below.

## Subsequent user feedback

The user reports that downloads do not work and requests English presentation and better providers. These unresolved items are tracked in [the project to-do list](todo.md). The successful simulated regression and live metadata checks above do not establish successful household acquisition.
