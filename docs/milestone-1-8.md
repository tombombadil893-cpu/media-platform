# Milestone 1.8 — DUB policies and a real anime download

Application **0.7.2**, schema **0008_dub_upgrades**, is installed on Ubuntu 26.04.1 LTS in `MediaPlatform-Dev` WSL 2. The policy and AniLiberty implementation passes development acceptance on **24 November 2026**, including **247 passing tests** and a real app-managed download. TMDB is disabled at the user's request. Optional Gemini matching, another named provider and broad catalogue coverage remain deferred, so this report does not claim every original metadata/provider ambition is complete. The physical HP ProLiant remains unavailable.

## Real download result

The user delegated selection of an available first episode. The operator helper submitted a normal authenticated plan, confirmation and execution request to the app. **The app's worker downloaded the media**; the helper did not fetch episode bytes.

| Item | Verified result |
|---|---|
| Title | **How to Keep a Mummy / Miira no Kaikata / Как вырастить мумию**, season 1 episode 1 |
| Source | AniLiberty release 7264, torrent 5404, selected file index 6; other season files were not imported |
| Publisher voice credits | HectoR, Arato, VieliS; canonical group/alias recorded as AniLiberty |
| File | MKV, **295,290,777 bytes**, duration **1470.08 seconds** |
| Video | **1280 × 720**, H.264, SDR |
| Audio | Selected **Russian AAC, index 1**; Japanese original AAC at index 2 also retained |
| Integrity | Native v1 piece checks, computed SHA-256, FFprobe inspection and full FFmpeg decode before import |
| Completion | Torrent paused before import; owned torrent/resume/staging data removed afterward; library file preserved |

The Russian audio selection combines the publisher's voice attestation with the actual container's unique matching language stream. It is **not independent speech recognition**. Ambiguous Russian streams or conflicting tags fail verification.

The library SHA-256 is `f83de7e0edf567fa10c39857e2845bfc144632bd0fa1d3ca1d93918dd57b189a`. The file is stored at `/var/lib/media-platform/library/f83de7e0edf567fa10c39857e2845bfc144632bd0fa1d3ca1d93918dd57b189a.mkv` inside the named WSL distribution. Import completed at **11:33:48 UTC on 24 November 2026**. The final installation rehashed that file successfully. See [original live acceptance](evidence/aniliberty-live-download.json) and [preservation after the 0.7.2 upgrade](evidence/milestone-1-8-live-preserved.json).

The earlier Attack on Titan request remains cancelled. No watch or automatic download was enabled for the household. The feed polls hourly; the 720p and deferred-verification allowances apply only to this title. General anime defaults remain 1080p.

## Delivered behavior

- `aniliberty_v1` is the first named release adapter. It validates current public API evidence, block flags, episode identity, voice credits and exact reviewed torrent selection. The existing `manifest_v1` adapter remains available. Origins, source permissions, trust and canonical mappings are explicit.
- Opt-in `torrent_probe` handles sources without a published file SHA-256 or exact stream indices. The worker verifies native pieces, pauses/flushes, computes and durably records SHA-256, then checks actual streams and full decoding before import. Completed recovery hashes offline. HTTP retains its trusted expected-checksum requirement.
- Four DUB strategies: any voice, preferred-only, download now and upgrade later, and custom group priority with delayed fallback. Waits use local first-observed availability; provider timestamps cannot skip a wait. Existing quality, codec, HDR, subtitle and provider constraints still apply, with per-title overrides and queue priorities.
- Upgrade notifications are profile-local. Automatic upgrades require a separate opt-in plus the existing automatic watch/policy grants. They retain originals, expose replacement failures, avoid unchanged-release loops and recognize a better release version under a reused provider ID.
- Identical completed torrent bytes can satisfy another authorized profile after fresh hashing and policy verification. Verification/audio reports remain per transfer so shared storage does not merge profile preferences.
- The native worker allows `AF_NETLINK` for libtorrent's local interface/route discovery. A missing capability now produces an explicit initialization failure. This was reproduced in isolated systemd units and fixed without granting network administration privileges.

Operating references: [AniLiberty](aniliberty.md), [DUB strategies](dub-upgrades.md), [policy schema](contracts/policy-config.schema.json), [feed schema](contracts/feed-config.schema.json).

## Acceptance evidence

| Check | Result | Evidence |
|---|---|---|
| Final full regression and migration round trip | **247 passed in 531.97 seconds**; no schema drift; prior foundation/catalogue/planning/storage data preserved | [Full suite](evidence/milestone-1-8-tests.json) |
| DUB regression checks | **16 passed**, including manual/automatic upgrades, disabled watch grant, corrupt replacement, same-ID replacement, local wait clock and lossy-downgrade refusal | [Focused suite](evidence/dub-upgrades-version-tests.json) |
| Provider/transport and dual-audio checks | Earlier full provider run: **229 passed**; subsequent targeted audio/recovery run: **49 passed** | [Provider suite](evidence/aniliberty-tests.json), [audio/recovery](evidence/aniliberty-audio-recovery-tests.json) |
| Real native sandbox reproduction | Missing netlink reports initialization failure; adding it initializes successfully; original generated fixture and no media/network activation | [Sandbox](evidence/aniliberty-native-sandbox.json) |
| Static/build validation | Ruff passes; **74 application/test files** formatted; mypy passes **45 modules**; all **57 package files** match the wheel | [Build/static](evidence/milestone-1-8-build-static.json) |
| Installed services | API/worker active and enabled as unprivileged `media-platform`; ready at version 0.7.2, schema 0008; API listener remains localhost:8765 | [Install](evidence/milestone-1-8-install.json), [services](evidence/milestone-1-8-services.json) |
| Existing state | Exact configuration preserved; one account/profile/title/asset/completed transfer/feed/group; zero watches/automatic policies; 77 offline OpenAPI paths and all four DUB modes | [State](evidence/milestone-1-8-state.json) |
| Library and cleanup | Real file rehashed; owned torrent data still absent; all 57 installed package files match source; private credentials mode 0600 | [Preservation](evidence/milestone-1-8-live-preserved.json) |
| Backup | PostgreSQL custom archive and configuration copied privately; archive listing checked, **not restore-tested** | [Backup](evidence/milestone-1-8-backup.json) |

The installed release is `/opt/media-platform/releases/0a8763e1bc4f3fab`; its full wheel SHA-256 is in the build/install evidence. The final pre-upgrade database backup is `/var/backups/media-platform/before-aniliberty-20261124T120231Z.dump`. It does not include a separate media-filesystem backup. Regression suites use disposable PostgreSQL clusters and original generated media on Linux storage, not the household database. The full suite reports 11 deprecation warnings from the pinned native binding's `set_peer_id()` method. Formatting checks intentionally cover application/tests; four older preflight/test-runner files retain their pre-existing formatting.

## Explicit limits and next work

TMDB supplies metadata, not media downloads. It remains disabled, with no credential requested or replacement metadata service silently enabled. English synopsis display retains the existing reviewed-English-only policy; no unreviewed Russian synopsis is published. Kitsu usage terms and optional Gemini integration still need separate implementation/validation.

AniLiberty accepts a reviewed episode/file selection; broad automated catalogue search, arbitrary filename matching, HLS acquisition and a second named provider are not delivered. API access does not independently establish third-party rights. Provider evidence and boundaries are documented in [the provider assessment](providers.md).

Torrents remain v1 with explicit approved TCP peer/tracker routes. DHT/PEX/LSD, web seeds, public incoming listeners and UDP trackers are disabled. No post-completion seeding is scheduled; active downloading can upload, and event latency is not a zero-byte guarantee. The native binding remains the validated libtorrent 2.0.12.0 on Python 3.14.

**Milestone 1.9** is operations: scheduling/bandwidth controls, reconciliation, full backup/restore, upgrades/rollback and further permitted provider coverage. WSL needs an active host session/process for sustained development runs; it does not establish physical server reboot or storage behavior. UI/playback clients and Telegram remain later, unapproved phases.
