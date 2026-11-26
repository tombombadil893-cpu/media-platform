# Custom Media Platform

A private household media platform for anime, movies, and TV, targeting native Ubuntu Server 26.04 LTS services. Phase 1 builds the downloader and release tracker before graphical clients.

The architecture and Phase 1 roadmap were approved on 23 November 2026. The backend supports HTTP/torrent downloads, AniLiberty, four DUB strategies, retained upgrades, schedules, bandwidth budgets, library scans and metadata backup/restore. It has downloaded and verified one real Russian-dubbed episode through its API and worker. [Milestone 1.10](docs/milestone-1-10.md) recorded backend acceptance against version 0.8.0, including crash recovery, profile isolation and unattended/restore checks. Development uses `MediaPlatform-Dev` Ubuntu WSL; the production HP ProLiant Gen8 remains unavailable.

**Current release: 0.16.0 — Mediahouse web client.** The approved Default-theme website is now served by the native application: unified catalogue, player-led title pages, Downloaded/Watched labels, saved viewing progress, watchlists, reviewed single/sequential downloads, preferences and administration. Browser playback supports compatible original MP4/WebM; MKV conversion and native clients remain future work. The full backend run passed **448 tests**, followed by **8 focused web tests** including the additional sharing test; installed acceptance and separate backup restoration passed. Household configuration/media are preserved and optional connections remain disabled. See the [website guide](docs/web-client.md), [release report](docs/milestone-3-1.md), [backend controls](docs/pre-ui-controls.md) and [remaining deployment work](docs/phase-2-coverage.md).

Open [the local application](http://127.0.0.1:8765) and sign in with the existing household account. Build the frontend with `npm ci --prefix frontend` and `npm run build --prefix frontend`, then package it in Linux with `python tools/build_web_release.py --outdir dist`. The native service requires no Node process.

- [Approved decisions](docs/decisions.md)
- [Foundation operating guide](docs/foundation.md)
- [Catalogue and matching guide](docs/catalogue.md)
- [Policies and planning guide](docs/planning.md)
- [HTTP downloads and import guide](docs/downloads.md)
- [Provider feeds, tracking and notifications](docs/tracking.md)
- [Torrents, batches and monitoring modes](docs/torrents-and-batches.md)
- [AniLiberty connection and verification](docs/aniliberty.md)
- [DUB priorities and retained upgrades](docs/dub-upgrades.md)
- [Operations and restore guide](docs/operations.md)
- [Optional Telegram/Gemini connections](docs/integrations.md)
- [Phase 2 roadmap](docs/phase-2-roadmap.md)
- [Optional Gemini assistant](docs/assistant.md)
- [Milestone 2.3 report](docs/milestone-2-3.md)
- [Milestone 2.2 report](docs/milestone-2-2.md)
- [Milestone 2.1 report](docs/milestone-2-1.md)
- [Repeatable backend acceptance and operator checks](docs/acceptance.md)
- [Milestone 1.10 report](docs/milestone-1-10.md)
- [Milestone 1.9 report](docs/milestone-1-9.md)
- [Milestone 1.8 report](docs/milestone-1-8.md)
- [Milestone 1.7 report](docs/milestone-1-7.md)
- [Milestone 1.6 report](docs/milestone-1-6.md)
- [Milestone 1.5 report](docs/milestone-1-5.md)
- [Milestone 1.4 report](docs/milestone-1-4.md)
- [Milestone 1.3 report](docs/milestone-1-3.md)
- [Milestone 1.2 report](docs/milestone-1-2.md)
- [Milestone 1.1 report](docs/milestone-1-1.md)
- [Provider assessment](docs/providers.md)
- [Development environment](docs/development.md)
- [Phase 1 roadmap](docs/roadmap.md)
- [Original project brief](docs/project-brief.md)

The API and durable worker run as native systemd services with PostgreSQL, an isolated Python environment, revocable login sessions, explicit profile permissions, audit events and crash recovery. The API listens on localhost port 8765. No default administrator/password is installed; the operating guide explains local account setup.

The backend downloads explicitly permitted HTTP/HTTPS or selected v1 torrent files bound to authorized plans. HTTP requires a trusted expected checksum; explicitly opted-in torrent probing verifies pieces before computing SHA-256 and checking actual streams. Torrent completion pauses the engine before verification/import, then removes owned torrent/resume/staging data while preserving the library file. `manifest_v1` remains the configurable source contract; `aniliberty_v1` is the first named acquisition adapter and accepts an explicitly reviewed episode/file selection.

The household library contains **How to Keep a Mummy, season 1 episode 1**, 720p with a selected Russian AAC track. AniLiberty is enabled only through reviewed origins, permissions and identity mappings. No household watches or automatic upgrades are enabled. Daily private metadata backups are enabled; the operations guide explains their contents and restore procedure. Deterministic tests use original generated media and disposable databases. TMDB is disabled at the user's request; the optional Gemini assistant is also disabled. Current-backend development acceptance is complete; physical-server validation, off-host/media backup policy, broader provider coverage and the other report-listed scope remain open. The website is implemented; desktop/native playback, Android and TV clients remain later work. Files under `tools/preflight/` remain dependency checks.
