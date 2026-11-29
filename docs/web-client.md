# Mediahouse web client — 0.17.1

The approved website is implemented in `frontend/` and served by the native FastAPI application at `/`. The user approved implementation and pushing all accumulated project changes on 26 November 2026. The earlier static prototype remains in `docs/design/website-prototype/` as a design reference, not the live application.

## Pages and behavior

| Area | Implemented behavior |
|---|---|
| Sign-in, setup, profiles | Existing household credentials; CLI bootstrap instructions; profile creation and selection; owner-reviewed sharing with existing usernames; access removal |
| Home | Actual catalogue highlights, continue watching, latest additions and current downloads; useful empty states |
| Anime, movies, TV and search | One search automatically combines locally known titles and AniLiberty matches in one sorted, paginated grid; availability filters and independent Downloaded/Watched badges; movie/TV acquisition remains unconfigured |
| Title | Large embedded player, part and episode menus, Next, verified media/DUB version selection, download review, title/season batch review, watchlist, explicit watched reset, spoiler-hidden reviewed English synopsis and attribution |
| Downloads | Named progress and transfer details, pause/resume/cancel/discard-partial review, single-release confirmation, ordered batch review/confirmation and explicit skips |
| Watchlist and monitoring | Separate saved titles and source monitoring; future/backlog scope, notice choices and reviewed automatic grants |
| Calendar, history and notifications | Mapped source air dates, retained viewing progress, completion history and durable notification read markers |
| Preferences | Profile languages; per-kind and per-title DUB/quality/provider/automation rules; Default appearance only |
| Account and devices | Password change, login-session revocation and current browser playback sessions with stop controls |
| Assistant | Explicit proposals through the existing optional integration, leading into ordinary review; disabled state remains visible |
| Administration | Accounts; provider polling and acquisition permissions; exact AniLiberty episode/file enrollment; TVmaze search/preview/import when configured; canonical and episode identity review; full English synopsis review; storage scans; system/job status and audit history |
| Operator pages | Effective schedule, integration status, bootstrap and backup/recovery instructions. Private credentials, storage enrollment, native configuration, backups and restores remain operator/CLI actions |

The shared layout uses React, TypeScript, actual shadcn/ui components and Radix primitives. Theme colors are semantic CSS variables in `frontend/src/index.css`; there is only the approved Default theme. Narrow layouts use a navigation sheet and stacked controls. Missing artwork uses title typography and a neutral graphic; fictional prototype artwork and records are not inserted into the household catalogue.

### Hierarchical navigation (0.18.4)

The shared desktop/mobile navigation has collapsible Watch (Anime, Movies, TV Shows),
Library (Watchlist, Downloads, Calendar, Listory), and Settings groups. Listory keeps
the existing `/history` route and viewing data. Settings links to its existing overview,
all six personal sections, and the nine administration sections for administrators.
The Settings overview and navigation share section definitions in
`frontend/src/lib/navigation.ts`; adding a section there keeps their labels, icons
and destinations aligned. Existing routes and backend authorization are unchanged.

Radix Collapsible and the existing Button/Sheet components provide keyboard-operable
group buttons, expanded/control attributes, chevrons and mobile focus handling.
The current link uses `aria-current="page"` and the Default theme's selected colors.
Direct links, nested pages and history navigation expand their parent; users can
still collapse the active group until navigating again. A child link closes the
mobile sheet, while expanding a group leaves it open. Both sidebars scroll when
expanded settings exceed the viewport; the mobile width remains bounded by the
screen and reduced-motion preferences disable chevron transitions.

Verification: TypeScript/Vite build and lint passed (nine existing lint advisories).
Isolated React rendering checked all 26 navigation destinations against the existing
route declarations, five nested routes, selected links, initial expansion, and member
versus administrator visibility. DOM interaction checks exercised the 22 grouped child
routes, manual collapse, reopening after navigation, browser-history transitions, and
the actual mobile Sheet's open/toggle/navigate/close/reopen behavior. Browser automation
was denied by this chat's app permissions, so rendered desktop/mobile screenshots
were not verified; DOM checks do not establish visual layout acceptance.
Native LAN installation on 30 November 2026 serves 0.18.4 with both core services
active. All 26 deep links returned the new website build, its two static assets
loaded, and existing administrator sign-in/profile access passed. A verified
pre-upgrade metadata backup was retained; no schema or account-data changes were made.

## Unified search

Anime and the global search use the same ordinary Search action. There is no separate provider button or result section. A blank query lists the known catalogue; an anime search of 2–160 characters also searches the configured AniLiberty source. Movie/TV-only searches retain their existing catalogue scope. This does not yet add seasonal/popular discovery browsing.

The browser requests `GET /api/v1/web/profiles/{id}/titles?include_sources=true&q=...`. The server combines matches before sorting, counting and paging. Only current confirmed source-ID mappings merge a provider result with a canonical title, including matches found under a different provider spelling. Multiple mapped releases become one card. Unreviewed names cannot inherit library flags through fuzzy matching. Unmapped cards open the existing source review page; search never enrolls a source, creates a canonical record or queues media.

Downloaded reflects healthy completed media owned by the selected profile. Watched is independent and remains after media loss/removal. Both are computed from current database state on every request, as are mapping status and profile authority. Source discovery keeps its existing owner-only boundary; shared members can still read the known catalogue.

A bounded process-memory cache retains sanitized provider metadata for at most 60 seconds, with at most 64 profile/session/query entries. Concurrent requests coalesce, and filters/pagination reuse the snapshot without bypassing provider pacing. Identity resolutions and library flags are never cached. Failure entries last five seconds; retries use the same Search action. Provider failure leaves available catalogue matches visible with a partial-results notice. No live catalogue dumps are persisted or committed. Provider limits, permission checks, isolated child execution and existing acquisition reviews remain in force.

## Browser security

### Search posters (0.18.3)

Grouped anime search cards display available AniDUB, AniStar and Animevost posters.
Images are associated with the publisher's exact article/card, never inferred from
a title match. Missing or failed images retain the Default theme's typographic
fallback. This does not persist artwork in the catalogue or add AniLiberty artwork.

The browser loads an authenticated same-origin image endpoint bound to its
profile, login session and expiring search snapshot. The server only fetches
validated publisher raster paths from configured metadata origins. AniDUB artwork
also needs `https://static2.statics.life` and `https://static3.statics.life` in
`provider_origins`; these origins grant no acquisition permission. No raw publisher
image URL, credential or redirect is sent to the browser, and the CSP stays unchanged.

Image requests use the pinned transport in bounded child processes, with parent-death
termination, eight-second network deadlines, a 1 MiB limit and JPEG/PNG/WebP
content-type/signature checks. SVG and HTML are rejected. Artwork loads concurrently
with at most six child requests overall and four per origin, without the old
one-second delay. Metadata API pacing is unchanged. Duplicate image fetches coalesce;
cached images bypass pending downloads. The memory cache holds at most 256 entries
and 32 MiB, retaining successes for six hours and failures for one minute. At most
64 distinct image fetches can be pending. Cancelling one viewer does not cancel a
shared fetch; application shutdown cancels and reaps all pending children.
Authorization is checked before cached access and after waiting. Browser responses
remain no-store and nosniff. No image cache is persisted or backed up.

Verification on 30 November 2026: 58 focused artwork/provider/grouped-search/web-search
tests passed on disposable WSL PostgreSQL, including migration preservation and
schema drift checks. TypeScript/Vite, Ruff and focused mypy passed; frontend lint
reported only its nine existing advisories. Native Ubuntu server release 0.18.2
returned 25/25 Naruto search posters successfully over authenticated LAN HTTPS.
Browser automation was unavailable, so this live check verified image responses,
not a rendered browser screenshot. No acquisition or database schema change was needed.

The 0.18.3 performance follow-up passed 72 focused tests, including API regression,
cache bypass/LRU/byte bounds, parallel origin/global limits, shared-request cancellation
and shutdown cleanup; Ruff and focused mypy passed. A matching authenticated LAN
check of 12 uncached posters improved from 13.030 seconds on 0.18.2 to 4.578 seconds
on 0.18.3, with identical returned byte totals and 12/12 successful responses.
The subsequent cached pass took 0.392 seconds. These timings measure concurrent
image HTTP requests after search returns, not search latency or browser rendering.
The installed API remained active without restarts and peaked at approximately
418 MiB against its 768 MiB systemd limit during this check.

Browser login sets an HttpOnly, SameSite=Strict cookie. HTTPS adds Secure; remote browser sign-in requires HTTPS, while localhost HTTP is allowed for development. No token is stored in JavaScript, local storage or media URLs. Existing bearer-token APIs remain available to other clients. Cookie-authenticated writes require exact same-origin Origin and `X-Media-Client: web`; cross-origin requests are not enabled. Role, profile ownership, versions and session revocation remain server-enforced. The SPA has a restrictive same-origin CSP; unknown API routes still return errors, never HTML success.

For another LAN device, provide a trusted HTTPS reverse proxy and explicitly configure trusted host/proxy behavior; do not expose the development listener publicly. The native installation still listens on localhost. Private settings remain in native configuration, not frontend build variables.

## Playback and history

Playback authorizes a completed transfer belonging to an accessible profile, not a global deduplicated asset ID. Media opens through the enrolled storage root with link and size checks, keeps the validated descriptor open, supports a single byte range and rechecks authorization during long streams. File paths and source URLs never leave the server.

Compatible MP4/WebM can play directly. Milestone 3.2 also prepares MKV with H.264/AV1 video, preserving the verified selected audio or converting that audio to AAC. The player waits for its durable preparation job, then supports seeking, resume and text-subtitle selection. Originals remain unchanged. The private bounded cache, stream selection, cancellation, storage reservations and codec limits are documented in [the playback guide](playback.md). Video transcoding, image subtitles, quality switching and native desktop/Android/TV players remain future work.

The profile owner’s progress is saved periodically, on pause/end and on navigation. Competing players require explicit takeover and use version checks. Completion is retained at 95% and survives rewind or media loss; explicitly marking unwatched clears completion. Watched and saved-title preferences are independent of file availability. Shared members may play without modifying the owner’s progress. A sudden browser/process/network failure may lose the last checkpoint interval (up to approximately 15 seconds); page-exit saving is best effort.

Schema `0018_web_client` adds title preferences, viewing progress and playback sessions; `0019_playback_preparation` links players to durable preparation jobs. Restores retain saved/history records but close playback sessions, cancel unfinished jobs and remove active progress ownership. Derived media is excluded from backups. Existing auth and provider/chat approval quarantine remains in force. A populated downgrade is refused.

## Acquisition boundaries

Browser actions reuse existing policy, permission, mapping and resource checks. Batch confirmation and enqueue commit in one transaction. Earliest unfinished episode runs first; later episodes wait for verified import. Failure, pause or cancellation holds the sequence until explicit recovery/skip. Torrent cleanup still occurs only after import and preserves media.

AniLiberty enrollment reviews exact source episode/file selections in a session-bound expiring snapshot, revalidates it, preserves other reviewed selections and saves the feed disabled. Polling activation, provider acquisition permission and profile automatic acquisition are separate reviews. Source metadata does not grant downloading. This implementation does not connect Telegram/Gemini, enable TVmaze in household configuration or choose a movie/TV source.

## Build and run

From the repository root, using the pinned Node/npm environment:

```text
npm ci --prefix frontend
npm run build --prefix frontend
npm run lint --prefix frontend
```

The build emits `src/media_platform/web_static/`. Then run `python tools/build_web_release.py --outdir dist` in the project Linux venv. This uses a temporary clean source tree, refuses missing assets and verifies the packaged website bytes. The wheel packages HTML/CSS/JS; Node is not needed by the installed service. Build the frontend before packaging Python. Generated assets and node_modules are ignored by Git; source, package lock and shadcn components are committed.

For interactive frontend development, `npm run dev --prefix frontend` proxies `/api` and `/health` to the local backend. Cookie security checks use the backend origin; use the built same-origin application for authenticated acceptance instead of weakening its checks for a separate Vite origin.

Back up before `tools/install_native.py --wheel ...`. Never point tests at the household database. `tools/test_foundation.py` creates its own PostgreSQL cluster; `tools/preview_web.py --port 8770 --receipt .local/web-preview.json` creates an isolated generated-media website fixture. Run that helper as `media-dev` inside explicitly selected `MediaPlatform-Dev`; keep its login receipt private. The fixture is not a provider or Russian speech test.

After browser checks, `tools/acceptance_web_restore.py --receipt .local/web-preview.json --output docs/evidence/web-populated-restore.json` stops that fixture's exact API/worker processes, verifies a populated viewing-state backup/restore, and leaves the launcher to be stopped normally so its private PostgreSQL closes. It refuses the household API and requires a fixture path/receipt.

## Coverage limits

The approved inventory also describes future enhancements: rich poster metadata, additional genre/year filters, native playback/video transcoding, library-file deletion, richer per-episode selection, and browser editing of privileged deployment settings. These are not represented as working controls. Current catalogue/admin lists have bounded pages; source/identity administration currently shows up to 100 records per chooser. The web release does not complete every original multi-platform requirement. Physical ProLiant, storage/reboot/performance, off-host/media backup and real optional integrations retain their earlier acceptance gates.

### Grouped anime search (0.18.0)

The unified search now includes optional AniDUB, AniStar and Animevost adapters alongside AniLiberty. Matching entries open season and episode selectors, followed by provider availability and an explicit provider choice. Downloaded/Watched state remains current and profile-scoped; existing library titles retain their player page. First-use source selection reviews publisher trust, exact episode/file and canonical mapping before the normal download review. Movies, OVA/ONA and specials remain separate. Gemini is optional and currently unconfigured; ordinary title matching is active. See [provider, matching, security and cache contracts](anime-providers.md).


## Gemini settings editor (0.18.5)

Settings > Integrations lets an administrator paste a Google AI Studio key and save with recommended API/model settings already filled in. Existing keys are retained when the password field is blank. Advanced settings retain custom URL/model editing, removal and bounded request limits; grouping remains an explicit optional checkbox. Values take effect without rebuilding the website; saved keys are never returned. Enabling requires an explicit billing-disabled/free-tier confirmation; opening or saving the form sends no model request. [Details and restore behavior](gemini-settings.md).

## Anime details and Settings overview (0.19.0)

Version 0.20.0 replaces provider-first title search with [multilingual catalogue-first discovery](anime-discovery.md). Public title cards remain available independently of download-source health; source checks run progressively on the detail page, and provider preferences are profile-scoped. The existing acquisition review and local-library player routes remain in use.

The [anime strategy page](anime-library.md) supersedes the grouped-search enrollment UI described above. It offers reviewed Full Series, From Episode and future-only Watch modes, individual episode requests, current progress, cancellation and stop/change controls. The permission input is removed. Saved strategies have permanent detail routes and Watchlist entries. Backend source controls and verified import remain in force.

Settings Overview follows the supplied calm row layout: six personal preferences, People & sources, Storage & downloads, and Maintenance groups. Its readiness badge comes from the server and administration links remain role-gated. Watch, Library and Settings navigation parents use consistent icons, chevrons and active-child expansion across desktop and mobile.
