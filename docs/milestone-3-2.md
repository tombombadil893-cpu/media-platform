# Milestone 3.2 — Browser playback

Application **0.17.0**, schema **0019_playback_preparation**, adds MKV playback preparation, verified audio preservation, optional AAC conversion and text-subtitle controls to the approved player-led title page. See [the playback guide](playback.md) for supported formats, cache limits, authority and recovery contracts.

The generated browser fixture passed playback, seeking, resume and subtitles at desktop/mobile sizes. A missing private state directory in the standalone preview launcher was corrected; native systemd already creates that directory. Real browser decoding was observed at 4.0315 seconds, with seeking to 1.877 seconds and resumption past 2.05 seconds. Fixture audio is generated tone, not a Russian speech test. [Desktop capture](evidence/playback/player-desktop.jpg), [mobile capture](evidence/playback/player-mobile.jpg).

| Check | Result | Evidence |
|---|---|---|
| Full backend regression | 454 passed; migration round-trip and schema drift clean; 13 existing native libtorrent deprecation warnings | [Full run](evidence/playback-full-tests.json) |
| Final focused regression | 65 passed across playback, browser authority, downloads, queue and operations; includes final storage reservations and active-cache eviction protection | [Final run](evidence/playback-release-focused.json) |
| Source/package/build | TypeScript build, Ruff and mypy pass; 108 source/static files match the wheel and installed release byte-for-byte; frontend lint has zero errors and nine existing advisories | [Build receipt](evidence/playback-build.json) |
| Browser | Preparation/retry, actual generated MKV-to-MP4 playback, seeking, resume, subtitles off/on and desktop/mobile controls | [Browser receipt](evidence/playback-browser.json) |
| Installed workflow | Final wheel passed isolated two-worker sequential downloads, crash/recovery, chat/metadata controls and actual restore in 179.9 seconds | [Installed acceptance](evidence/playback-installed-acceptance.json) |
| Household playback | Existing episode prepared through the installed API/worker; authenticated MP4 range succeeded, three seconds of video/audio decoded, selected audio packet hashes identical, original file unchanged; zero new downloads | [Household playback](evidence/playback-household.json) |
| Household preservation | Configuration byte-for-byte unchanged; one prior transfer/asset, no watches/batches or optional integration activation | [Preservation](evidence/playback-household-preserved.json), [installation](evidence/playback-install.json) |
| Restore | Populated fixture history/preferences retained and players closed; real 0.17 household backup restored separately with all constraints valid and source database untouched | [Populated fixture](evidence/playback-populated-restore.json), [Household restore](evidence/playback-household-restore.json) |

The full run started before the final capacity-reservation refinements and additional cache eviction test; the 65-case final run and installed acceptance cover that final code. The existing household episode has no supported embedded subtitle tracks. Household playback acceptance took 37.12 seconds including preparation, media checks and full audio-packet comparison; this is WSL functional evidence, not a physical-server performance benchmark or independent speech recognition.

Installed release: `/opt/media-platform/releases/6a6153cf4152c5b3`, available at `http://127.0.0.1:8765`. Pre-upgrade 0.16 backup: `/var/backups/media-platform/backup-20261127T093124Z-76a12d2b`. Matching 0.17 backup: `/var/backups/media-platform/backup-20261127T093708Z-2cd355ae`. These backups exclude original and derived media. The disposable browser fixture and its PostgreSQL processes were stopped after acceptance.

The original files and sequential download behavior are preserved. Video transcoding, image subtitles/ASS styling, hardware acceleration, native clients and quality switching remain open. Telegram/Gemini/TMDB and movie/TV acquisition remain unconfigured. No additional household media is downloaded. WSL checks do not establish physical-server performance, LAN access, reboot/storage or off-host backup readiness.

Next planned work is catalogue polish: artwork/metadata presentation and richer browsing filters. Library management with retained watched history and household HTTPS/LAN setup follow, then physical deployment when the server is available.
