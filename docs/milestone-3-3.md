# Milestone 3.3 — Anime providers and grouped selection

Application **0.18.0**, schema **0020_search_grouping**, adds optional AniDUB, AniStar and Animevost adapters to the existing AniLiberty search. Matching results open a season menu, then an episode menu and provider choices. The selected release/file goes through explicit source review and the existing separate download confirmation. Search itself never queues media. The approved Default theme, Downloaded/Watched labels and library player remain available.

Gemini grouping is implemented behind explicit configuration, with durable budgets and strict response validation. The user has no credential, so the household uses conservative title matching. Missing configuration, quota limits, provider/model errors and restore quarantine retain that fallback. Movies, OVA/ONA, specials, remakes and unrelated titles are not merged into regular TV seasons. Ambiguous translations and titles without sufficient shared aliases can remain separate; bounded provider search cannot promise a complete franchise catalogue.

See [provider, matching and transport contracts](anime-providers.md) for configuration, limits and the explicit Animevost HTTPS piece-verification path. Signed URLs and raw provider metainfo remain private. New provider permission is established only through source review, and the saved DUB/quality policy still controls eligibility and verified import.

## Verification

The broad regression run exercised 496 cases: 488 passed and eight failed. It overlapped edits: six failures loaded mismatched old/new HTTPS-seed signatures, one retained an already-corrected test expectation (201 versus 200), and one native-worker completion assertion did not reproduce in subsequent focused runs. This is **not** reported as a clean final full-suite pass. The fresh focused run includes every affected case; final evidence is listed below.

| Check | Result | Evidence |
|---|---|---|
| Focused regression | 64 passed, including every initially failing case; migration preservation/round-trip/schema drift passed | [Focused tests](evidence/anime-providers-final-tests.json) |
| Final source-review regression | Four passed after recording the stable published episode index; includes accepting episode 1, reviewing episode 2 and revalidating episode 1's accepted plan | [Source review](evidence/grouped-search-tests.json) |
| Broad regression | 488/496 passed in the overlapping development run; the eight failures are accounted for above and rerun in the focused set | [Original run](evidence/anime-provider-regression.json) |
| Installed workflow | Two-worker ordering, pause/resume, crash recovery, profile controls and actual restore passed in 134.7 seconds | [Installed acceptance](evidence/anime-providers-installed-acceptance.json) |
| Build | TypeScript/Vite, Ruff and mypy (91 modules) passed; zero frontend lint errors and nine existing advisories; 117 source/static files match the final wheel and installation | [Build receipt](evidence/anime-providers-build.json) |
| Installation | Native API/worker active, 0.18.0/schema 0020, libtorrent 2.0.12.0 unchanged | [Install receipt](evidence/anime-providers-install.json) |
| Browser | Three seasons under one entry, episode-specific choices from all three requested providers, corrected release dropdown, separate movie/OVA cards, no console errors or horizontal overflow | [Browser receipt](evidence/anime-providers-browser.json) |
| Household preservation | Existing transfer/asset retained, no new household work, both optional integrations disabled | [Preservation](evidence/anime-providers-household-preserved.json) |

The installed-process acceptance uses generated media and simulated model/chat services in its own PostgreSQL cluster. Its run preceded the final parser/source-review refinements; the shared transport, schema and integration code were unchanged by those refinements. Focused tests cover the final refinements. The source-review fix records published episode observations together but approves/maps only the selected episode, preserving earlier accepted work when the next already-listed episode is reviewed.

Live checks read public search, release pages, episode maps and torrent metadata. Browser inspection reached Animevost's exact-file review without granting a new source permission or starting a transfer. AniDUB's older bracketed filenames and newer episode suffixes were checked against metadata. No publisher video was downloaded and no real Gemini/Telegram request was sent.

## Installation and retained state

The local app is served at `http://127.0.0.1:8765`, release `/opt/media-platform/releases/c6fa70ee7451d911`. The pre-update backup is `/var/backups/media-platform/backup-20261127T112127Z-be618079` (0.17.1/schema 0019; media excluded). Existing account/configuration data was preserved during installation. A separate, intentional configuration update enabled the three requested adapters and their reviewed metadata/transport origins. It did not grant source acquisition permission or change the user's DUB/quality policy.

The household retains one existing transfer/library asset and no watches, batches, assistant turns or bot bindings. Gemini/Telegram remain disabled and unconfigured. TMDB and movie/TV acquisition remain unconfigured. These checks were performed in **MediaPlatform-Dev on WSL**, not the unavailable physical ProLiant server.

Artwork, richer browse filters, library management and household HTTPS/LAN deployment remain subsequent work. Provider layout changes and access failures remain isolated partial-provider failures. Future live acquisition must use the app's reviewed selection/confirmation flow; metadata acceptance alone does not prove a real provider download completed.
