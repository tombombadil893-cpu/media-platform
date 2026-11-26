# Website release — 0.16.0

The approved website is implemented as application **0.16.0**, schema **0018_web_client**, with the Default theme, unified Anime catalogue and player-led title pages. This is the first web-client increment, not completion of the desktop/Android/TV phases. The user explicitly authorized committing and pushing the accumulated project work. See [the complete page and behavior guide](web-client.md).

## Verification

| Check | Result | Evidence |
|---|---|---|
| Full backend regression | 448 passed; migrations preserve data, round-trip and have no model drift; 13 existing native libtorrent deprecation warnings | [Full suite](evidence/web-full-tests.json) |
| Final web-focused regression | 8 passed, including the newly added owner-only sharing case; cookie/CSRF/revocation, byte ranges, profile isolation, progress/takeover, media-loss history and provider review replay/staleness | [Focused suite](evidence/web-focused.json) |
| Frontend | TypeScript and production build pass; npm audit reports zero vulnerabilities; lint has no errors and nine advisories about form effects/shadcn development refresh exports | [Build receipt](evidence/web-build.json) |
| Native source checks | Ruff and mypy pass across 82 source modules | [Build receipt](evidence/web-build.json) |
| Browser acceptance | Login; unified catalogue and filters; watched/history persistence; preference save; exact title override; profile access; batch review/confirm; worker download and actual 4.0315-second generated video playback; administration; mobile navigation/layout | [Browser receipt](evidence/web-browser.json), [desktop title](evidence/web/title-desktop.jpg), [mobile catalogue](evidence/web/anime-mobile.jpg) |
| Installed workflow | Installed wheel passed the prior pre-UI end-to-end harness in 136 seconds, including two-worker sequential downloads, child crash/recovery and actual restore | [Installed acceptance](evidence/web-installed-acceptance.json) |
| Household upgrade | Native API and worker ready; configuration byte-for-byte preserved; one prior asset/transfer, no added watches/batches or optional integration state | [Install](evidence/web-install.json), [preservation](evidence/web-household-preserved.json) |
| Separate database restore | Actual matching-version household backup restored to an isolated cluster; constraints valid, sessions/capabilities quarantined, history retained and players closed | [Restore](evidence/web-household-restore.json) |
| Populated viewing-state restore | Final installed code preserved non-empty progress/completion/watchlist rows exactly and closed an active player during a real isolated restore | [Populated restore](evidence/web-populated-restore.json) |

The full run predates the additional sharing test; the eight focused cases reran after that addition. The existing installed acceptance used the same backend code, before a final presentation-only home-card refinement. Browser acceptance uses fictional titles and generated test frames/tone in a separate PostgreSQL cluster, never household records. It verifies media transport/decoding, not Russian speech. Screenshots are clearly fixture evidence.

Pre-upgrade metadata backup: `/var/backups/media-platform/backup-20261126T155834Z-d2465b35` (0.15.0). Matching 0.16.0 backup: `/var/backups/media-platform/backup-20261126T160611Z-c2fc9487`. Both exclude media. The final installed release and source/static-byte packaging checks are recorded in the build/install receipts.

## Remaining work

Browser direct play is deliberately limited to compatible MP4/WebM with an unambiguous verified audio track. The existing household MKV is preserved but cannot yet play in this browser client. Bounded conversion/remux, embedded subtitle extraction and native playback remain open. Missing cover artwork has a typographic fallback. Some administrative deployment operations remain CLI/private configuration; richer catalogue filters and larger source-review chooser pagination remain improvements listed in [coverage limits](web-client.md).

Telegram, Gemini, TVmaze and TMDB are not activated by this release; movie/TV acquisition remains unconfigured. No additional household media was downloaded. WSL acceptance does not establish physical ProLiant storage, reboot, LAN, performance or off-host/media-backup readiness.
