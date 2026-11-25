# Milestone 1.7 — Torrents, batches and monitoring modes

Implemented and validated on **24 November 2026** in Ubuntu 26.04.1 LTS under `MediaPlatform-Dev` WSL 2. Application **0.6.0**, schema **0006_torrents_batches**, is installed in the native API and worker services. This completes the development acceptance for Milestone 1.7. Physical Gen8 and live-provider prerequisites remain open.

## Delivered behavior

- Selected-file BitTorrent v1 execution through the existing reviewed candidate, plan, source permission, profile policy, storage reservation and verified import pipeline. Offline file-index inspection and private resource API/CLI are available.
- Isolated libtorrent 2.0.12.0 processes with explicit peer/HTTP(S) tracker routes, bounded tracker responses/backoff, piece rechecking and no implicit discovery or public incoming listener.
- Independent completion guard: pause/flush, persist completion, verify/import, remove the native handle without deleting media, then clean owned metadata and staging. Failed verification retains paused recovery data. Interrupted cleanup has durable recovery jobs.
- Snapshot-based episode/title/season batches, including both cours of a season, with manual/assisted/automatic modes, one confirmation token, atomic enqueue and explicit per-item exclusions. Overlapping batches, individually executed items and tracker requests reuse accepted transfers. Batch cancellation cannot silently cancel an item already started individually.
- Existing-only, future-only and existing-and-future monitoring. Availability snapshots distinguish announcements from released backlog, wait for a healthy first feed, preserve late-mapped source IDs and retain a saved scope when older clients omit the mode on update.
- Private torrent resources in the existing configured `manifest_v1` adapter; updated JSON Schemas, setup/configuration examples and an [operating guide](torrents-and-batches.md).

The installed household database still has no accounts, catalogue titles, media, feeds or watches. No real anime source was connected and no commercial episode was downloaded. The user-cancelled Attack on Titan test remains skipped.

## Validation evidence

| Check | Result | Evidence |
|---|---|---|
| Full regression suite | **211 passed in 656.03 seconds**, covering the previous 152 tests plus 59 milestone checks | [Full suite](evidence/torrents-tests.json) |
| Final batch interoperability fix | **18 passed in 60.50 seconds**, including two additional regressions, the complete batch suite and tracker overlap; run after the focused final change | [Batch regressions](evidence/batch-interop-tests.json) |
| Native torrent pipeline | Worker downloads the selected original generated video from a local seed, verifies/full-decodes/imports identical bytes, removes owned task/resource metadata and preserves the source files | [Full suite](evidence/torrents-tests.json), `tests/test_torrents.py` |
| Completion and recovery | Native paused receipt precedes verification; completion/import interruptions recover without constructing another torrent engine; final-attempt commit still recovers cleanup | [Fault checks](evidence/torrent-fault-tests.json), [full suite](evidence/torrents-tests.json) |
| Real process death and integrity | Killing the worker terminates its torrent child; a new worker rechecks/reuses pieces and finishes. A corrupted retained piece is repaired before successful import | [Fault checks](evidence/torrent-fault-tests.json), [full suite](evidence/torrents-tests.json) |
| Tracker and filesystem boundaries | Local HTTP tracker discovers a seed, receives started/stopped events without a completed/seeding event; backoff, redirects, private peer filtering, invalid paths and unexpected staging entries are checked | [Full suite](evidence/torrents-tests.json) |
| Batch behavior | Single confirmation, replay/stale-policy rejection, missing-resource rollback, shared-byte reuse, cross-cour selection, fixed snapshots, private access and no recreation of cancelled work | [Batch regressions](evidence/batch-interop-tests.json) |
| Monitoring and source integration | First-poll backlog exclusion, announcement-to-availability transition, late mappings, pending/retained cutoffs, tracker/batch overlap and manifest-to-torrent import | [Full suite](evidence/torrents-tests.json), `tests/test_monitoring_modes.py` |
| Schema compatibility | Previous foundation/catalogue/policy/storage checks plus populated HTTP transfer/watch migration; schema comparison passes and lossy 1.7 downgrade is refused | [Full suite](evidence/torrents-tests.json), `tests/test_milestone_17_migration.py` |
| Static/package checks | Ruff passes, 69 Python files formatted, mypy passes for 44 modules; all **54 package files** match source | [Static](evidence/torrents-static.json), [build](evidence/torrents-build.json) |
| Native installation | Version 0.6.0 ready, **77 OpenAPI paths**, native binding and dependency lock verified, CLI checks and unauthenticated route checks pass; previous five migrations unchanged | [Install](evidence/torrents-install.json), [acceptance](evidence/torrents-checks.json) |
| Services and preserved state | API/worker active and enabled as unprivileged `media-platform`; API remains `127.0.0.1:8765`; configuration, existing data counts and enrolled root identities preserved, roots marker-only | [Services](evidence/torrents-services.json), [acceptance](evidence/torrents-checks.json) |
| Backup | Private pre-upgrade PostgreSQL archive created and its archive listing checked | [Backup](evidence/torrents-backup.json) |

There are **213 distinct passing tests** across the full suite and final targeted regression run. The full run includes ten deprecation warnings from the validated native binding's `set_peer_id()` API. The final change was confined to preserving individually accepted batch-item plans and directing their cancellation to download controls; its two reproductions failed before the fix and passed afterward.

The installed wheel is `/opt/media-platform/releases/1200ddae3bac727a`. Its SHA-256 is recorded in the build/install evidence. The backup is `/var/backups/media-platform/before-torrents-20261124T095357Z.dump`. The archive was listed, **not fully restored**; restore acceptance remains Milestone 1.9. Tests use disposable PostgreSQL and generated media on Linux storage, not the installed household database.

## Limits and next milestone

Torrent support is v1 metainfo with a trusted expected SHA-256 per selected file. Magnets, v2/hybrid torrents, UDP trackers, DHT/PEX, web seeds and arbitrary provider authentication are not supported. Public swarms and provider-specific coverage remain unvalidated. Each selected file has a separate transfer, so adjacent boundary pieces may be fetched more than once. Uploading can occur during active downloading; the completion policy is not a zero-byte timing guarantee. Broad orphan-resource retention remains operations work.

No provider, torrent network access or media origin was enabled in the installed configuration. The manifest adapter is a configurable source contract, not a named anime-site integration. Generated tones and language tags validate transport/container behavior, not real Russian speech or DUB identity. The physical HP ProLiant remains unavailable and unvalidated. Graphical/playback clients are later phases.

Next is **Milestone 1.8: complete policies and metadata**, including DUB upgrades, broader quality rules, metadata adapters and optional matching assistance. Phases 2 and later remain unapproved.
