# Milestone 2.6 — Sequential multi-episode downloads

Application **0.13.0**, schema **0013_sequences**, is installed in `MediaPlatform-Dev` WSL on 26 November 2026. This implements the approved queue/order prerequisite before guided chat batch selection. Telegram and Gemini remain disabled and unconfigured. All work remains local, without commits, pushes, merges or GitHub/PR updates.

## Delivered behavior

- New batch reviews save numeric season/part/episode order and visible skips. Missing/blocked selected episodes require a resolved or explicitly skipped review.
- Accepted items queue atomically. One episode per profile/title runs at a time, and its successor waits for committed verified library import. Pause, cancellation, failure, retry backoff and schedule deferral hold later episodes without consuming their attempts.
- Overlapping batches share transfers and ordering. Conflicting saved order or attempts to insert an earlier episode ahead of already running work are refused atomically. Other profiles/titles can use remaining global capacity.
- Explicit versioned skipping changes only that batch receipt and never cancels shared transfers or deletes media. A physical process lock complements queue admission during cancellation/lease recovery.
- API and existing optional chat status expose predecessor waits. Existing batch acceptance, DUB/source checks, idempotency, bandwidth limits and torrent completion cleanup remain in use.
- Old receipts migrate as legacy history. Restores retain saved order/references but suspend sequential receipts; populated sequence history refuses a lossy downgrade.

See the [sequence contract and API behavior](sequential-downloads.md).

## Verification

| Check | Result | Evidence |
|---|---|---|
| Full regression and migrations | **404 passed**, three isolated partitions in **385.42 seconds elapsed**; prior data preserved, migration round trip and no schema drift | [Regression receipt](evidence/milestone-2-6-tests.json) |
| Final sequence/chat regression | **78 passed in 165.30 seconds**, including the additional Unicode waiting-label case | [Focused receipt](evidence/milestone-2-6-focused.json) |
| Installed multi-worker sequence workflow | Passed in **77.91 seconds**; two workers with two slots each, distinct generated assets, first import before second network request, pause/range resume, parent crash and actual restore | [Sequence acceptance](evidence/milestone-2-6-sequences.json) |
| Existing combined Phase 2 workflow | Passed in **155.07 seconds**; chat summaries, reviewed controls, profile/DUB isolation, crash recovery, failure/redaction and restore/reactivation | [Combined acceptance](evidence/milestone-2-6-end-to-end.json) |
| Build/static checks | **82 package files** match the wheel; Ruff/format pass; mypy passes for **65 source files** | [Build receipt](evidence/milestone-2-6-build.json) |
| Native upgrade | 0.13.0 ready, API/worker active, libtorrent remains 2.0.12.0 | [Install](evidence/milestone-2-6-install.json), [services](evidence/milestone-2-6-services.json) |
| Household preservation | Configuration byte-for-byte unchanged; one transfer/asset and zero watches/batches/chat/assistant/Telegram state; real episode hash and torrent cleanup verified | [Configuration](evidence/milestone-2-6-household-config.json), [media](evidence/milestone-2-6-household-preserved.json) |
| Upgrade/restore recovery | Prior 0.12.0 bundle retained; matching 0.13.0 ten-file metadata bundle restored separately with accounts/profiles/policies/asset intact and automatic work quarantined | [Before upgrade](evidence/milestone-2-6-before-upgrade.json), [backup](evidence/milestone-2-6-backup.json), [restore](evidence/milestone-2-6-household-restore.json) |
| Final evidence/documentation checks | Passed; release ready, receipts consistent and local links valid | [Final receipt](evidence/milestone-2-6-final.json) |

The sequence regression cases cover competing claimers and priorities, waiting without attempts, maintenance job admission, pause/cancel/failure/backoff/schedule holds, explicit skip confirmation/version checks, shared skip boundaries, a physical lock during cancellation, overlap/disjoint requests, running-order conflict rollback, numeric cour/episode order, gaps, immutable accepted order, changed review metadata, job-success versus completed-import distinction, native torrent import, independent profile/title capacity, accepted authorization beyond review TTL, prior-schema receipt/idempotency preservation, restore quarantine and downgrade refusal. The final chat case covers long Unicode part names in waiting replies.

The final full suite runs in three independent PostgreSQL clusters, partitioned by test file with every case executed once. Its aggregate receipt retains each partition's result hash and the unchanged source/test hashes. The focused sequence/chat run also verifies compact waiting labels with long Unicode part names. The shared-media regression now checks sequential reuse within a profile and concurrent reuse across independent profiles, matching the revised admission rule. Installed acceptance uses the final wheel.

The suite emits 13 existing native libtorrent `set_peer_id()` deprecation warnings, with no failures. The validated native binding remains 2.0.12.0.

Installed release: `/opt/media-platform/releases/9213451e9041fd11`. Wheel SHA-256: `9213451e9041fd11d47449904f67f5644a9d3fd2dcc149c9ca7d7e7b1539ffae`. Pre-upgrade bundle: `/var/backups/media-platform/backup-20261126T104741Z-0ec52123`; matching bundle: `/var/backups/media-platform/backup-20261126T105732Z-554f1ed1`. Metadata bundles exclude media. Configuration SHA-256 remains `f557f5e826075939a8422797d653a1ad326d4bbd37f3644dbc306bf9fa075c51`.

## Limits and next step

This is WSL acceptance with generated media and simulated optional integrations, not physical ProLiant or live Telegram/Gemini acceptance. No new household download/watch/batch was created. TMDB remains disabled. The approved sequence behavior is available through the existing batch API; guided chat creation/confirmation/skip controls are not yet delivered. Restore requires review and fresh requests rather than automatic sequence reactivation. Global bandwidth sharing remains fixed rather than dynamically redistributing an idle slot's share.

**Milestone 2.7 is next:** guided title/season/episode/DUB selection and reviewed chat batch requests, showing saved order, waits and gaps. The [coverage review](phase-2-coverage.md) retains other outstanding Phase 2 requirements. Phase 3 remains unapproved, and Git updates remain on hold until the user asks.
