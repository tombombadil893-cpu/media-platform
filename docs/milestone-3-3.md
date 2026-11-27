# Milestone 3.3 — Anime providers and grouped selection

## Follow-up: editable Gemini settings (0.18.1)

The user subsequently provided a key and requested billing remain disabled, with API configuration editable from Settings. [The new editor](gemini-settings.md) is installed in the household WSL app. The key is saved privately; live generation remains disabled until the administrator confirms the Google project's billing-disabled/free-tier status. Saving does not send a request. Google billing itself was neither changed nor verified. The original provider implementation evidence below remains historical 0.18.0 evidence.

Validation for this increment:

- 116 focused configuration, assistant, provider/grouping, Telegram and search tests passed on an isolated PostgreSQL cluster; another 22 API, browser-security and backup tests passed. Older tests initially tried the native state-directory default; the shared fixture now always uses disposable Linux state. The successful reruns are [recorded](evidence/gemini-settings-tests.json) [separately](evidence/gemini-settings-web-backup-tests.json); the ten configuration tests also pass after the final directory-durability adjustment ([receipt](evidence/gemini-settings-final-tests.json)).
- TypeScript/production build, Ruff and mypy (92 modules) pass. Frontend lint has zero errors and nine existing advisories; the bundle-size advisory is nonblocking. [118 source/static files match the wheel and installed release](evidence/gemini-settings-build.json).
- [Native installation](evidence/gemini-settings-install.json) is ready on release `03c3a5d9353d7698`, application 0.18.1/schema `0020_search_grouping`. A private metadata backup was made before upgrade. Native configuration and accounts were preserved.
- Browser QA verified visible endpoint/model fields, a blank saved-key replacement field, request limits, save feedback and persistence after reload, with no console errors. Enablement/free-project confirmation remain unchecked.
- [Installed household checks](evidence/gemini-settings-household.json) confirm one existing completed transfer/asset, no new media, no model request receipts, inactive Telegram and disabled Gemini. Saving creates the shared control row without clearing restore quarantine or resetting request usage. No paid or free live Google generation was attempted; WSL evidence is not physical-server acceptance.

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
