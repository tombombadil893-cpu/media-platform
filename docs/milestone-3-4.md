# Milestone 3.4 — Anime details and persistent strategies

Date: 30 November 2026. Application **0.19.0**, schema **0021_anime_strategies**.

The user requested a complete Seasons & Episodes redesign, removal of the Acquisition Permission form, persistent full/from/future-only downloads and an updated Settings overview. The implementation replaces the nested enrollment forms with artwork, metadata, three visible actions and episode management. Saved detail routes and Watchlist entries persist across search sessions. Settings uses six personal preference rows, three administration groups, actual server readiness, account information and existing theme/sidebar/routes.

The backend adds reviewed durable strategies and background reconciliation while reusing current planning, download, verification and import services. The [strategy contract](anime-library.md) describes authority, limits, cutoffs, cancel/skip, provider inspection and restore behavior. Existing Gemini setup and hierarchical navigation improvements remain included.

## Validation

- Isolated WSL PostgreSQL upgrade/downgrade, metadata drift and populated foundation/catalogue/planning/download preservation passed.
- A 78-test regression run passed across strategies, grouped search, planning, backups and AniLiberty. It includes generated-media sequential imports and future-episode admission. One existing libtorrent deprecation warning remains.
- All 19 final strategy tests passed, including additional guards for oversized episode listings and ensuring a direct AniLiberty receipt cannot bypass an existing disabled feed. This suite overlaps the 78-test run; the counts are not additive.
- DOM interaction checks cover all three strategy flows, explicit review/confirmation, no acquisition on page load, progress, atomic cancel, synopsis reveal and administrator/member Settings links. No graphical browser screenshot acceptance is claimed.
- TypeScript production build, Python lint/type checks and source diff checks are run before release packaging. The existing frontend lint warnings and large-bundle warning are not new runtime failures.

No household strategy or download is created during acceptance, and no live Gemini request is made. Missing provider metadata stays unknown. WSL checks and native installation on the Ubuntu KVM server do not constitute physical ProLiant acceptance.

The [sanitized development receipt](evidence/anime-strategies.json) records the checks. Work remains local and uncommitted.

## Native server installation

Installed on 30 November on the existing Ubuntu 26.04 KVM server using the native installer and packaged website. Final wheel SHA-256: `2e6b4ccd5fdbf4f1819be1cd8a7f9abe582c03b6d76743e9e68a7505fdc41d90`; release directory `/opt/media-platform/releases/2e6b4ccd5fdbf4f1`. The API and worker are active; HTTPS readiness reports 0.19.0 and the database reports `0021_anime_strategies`.

The pre-migration 0.18.5 backup `backup-20261129T215148Z-389f146e` was verified. A second verified 0.19.0 backup, `backup-20261129T215411Z-1da5eb89`, precedes the final frontend refresh adjustment. Current account/profile/asset/transfer counts match the pre-upgrade counts. No household strategies or transfers were created.

Authenticated HTTPS checks verified Settings, Watchlist and saved-detail SPA routing, the final JavaScript bundle (`index-Dwd4xXvh.js`), strategy listing and unchanged public Gemini configuration/key-presence state. These checks made no live provider/model request and do not claim a live episode download or graphical browser acceptance.
