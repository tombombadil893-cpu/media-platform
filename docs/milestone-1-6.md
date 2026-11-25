# Milestone 1.6 — Provider feeds and release tracking

Implemented and validated on 23 November 2026 in Ubuntu 26.04.1 under `MediaPlatform-Dev` WSL 2. Application **0.5.0**, schema **0005_tracking**, is installed in the native API and worker services. The first adapter is the documented **`manifest_v1`** contract for an explicitly configured owned/licensed/permission-reviewed source. It was tested with original generated media. **No named anime provider is connected, and no commercial episode was downloaded.** The user-cancelled Attack on Titan test remains skipped.

## Delivered behavior

- Strict bounded manifests containing catalogue observations, separate announcement/availability states, release evidence and private direct HTTP resource resolution.
- Explicit metadata-permission review/expiry and a separate publisher-evidence trust setting; existing acquisition permission and media-origin checks remain mandatory.
- Durable polling with configurable intervals, conditional ETag/Last-Modified requests, provider-wide pacing, Retry-After/backoff, OS exclusion and parent-death termination.
- Atomic observation/candidate publication, current lease checks and an applied-job receipt for interrupted-poll replay. Unchanged source evidence can be rebound to reviewed local mappings without falsifying its publication timestamp.
- Profile-owned watchlists with explicit automatic-download and notification settings. Shared members can read; administrators do not automatically see private profiles.
- Timestamped known/missing episode status, availability versus policy eligibility, explicit unknown schedule fields and review notices for unmapped or changed identities.
- Automatic authorized plan/transfer creation when both watch and policy permit it, with current identity/DUB/quality/permission/resource/storage checks. Duplicate polls or interrupted reconciliation do not create duplicate transfers. Paused/cancelled/failed transfers are not silently recreated.
- Persistent in-app notifications for announcements, availability, matching releases, download start/completion/failure/blocking, provider outages and required mapping review. Stable event keys prevent duplicates; read markers are per user.
- Administrative feed API/CLI, owner watch controls, status/inbox endpoints, setup documentation and generated JSON Schemas. Existing planning and download API behavior remains available.

See the [tracking guide](tracking.md), [manifest schema](contracts/manifest-v1.schema.json) and [feed configuration schema](contracts/feed-config.schema.json).

## Validation evidence

| Check | Result | Evidence |
|---|---|---|
| Full regression suite | **152 passed in 261.60 seconds**: previous 122 plus 30 tracker checks | [Tests](evidence/tracking-tests.json) |
| Real automatic workflow | App worker polls a local feed, resolves a private resource, queues the policy-approved generated video, verifies/full-decodes/imports identical bytes and records completion | [Tests](evidence/tracking-tests.json), `tests/test_tracking.py` |
| No false availability | Announcement-only fixture queues nothing; published availability can queue; unknown evidence, disabled watch/policy, revoked acquisition permission and missing resources block execution | [Tests](evidence/tracking-tests.json) |
| Provider isolation and limits | 429/503 Retry-After, redirects, oversized bodies, trickling headers and invalid manifests fail safely; unrelated diagnostic work continues | [Tests](evidence/tracking-tests.json) |
| Shared-provider backoff | Another feed and configuration changes cannot bypass an existing provider cooldown | [Tests](evidence/tracking-tests.json) |
| Identity/evidence integrity | Changed identities require review; new episodes await manual mapping; cached manifests replay after review; new source episodes preserve unchanged release evidence | [Tests](evidence/tracking-tests.json) |
| Atomicity/recovery | Partial publication rolls back; committed polls and reconciliation replay without duplicate resources/transfers; stale leases and disable-during-request cannot publish | [Tests](evidence/tracking-tests.json) |
| Ownership and notification privacy | Private-profile isolation, shared reads, owner-only mutations, per-user read state, muted notifications and no private URLs in SQL metadata | [Tests](evidence/tracking-tests.json) |
| Automatic execution controls | Permission expiry/account deactivation block new work; cancelled downloads are retained; insufficient storage leaves no partial plan/transfer and can recover | [Tests](evidence/tracking-tests.json) |
| Schema compatibility | Foundation/catalogue/planning/storage records preserved; schema comparison and disposable downgrade/re-upgrade pass | [Tests](evidence/tracking-tests.json) |
| Static checks | Ruff passes; mypy passes for **34 modules** | [Static checks](evidence/tracking-static.json) |
| Built/native package | All **43 package files** match source; earlier four migrations unchanged; dependency lock/pip check, **67 OpenAPI paths**, CLI status/help and unauthenticated-route checks pass | [Installation checks](evidence/tracking-checks.json) |
| Native services | Version 0.5.0 ready; both services active/enabled as unprivileged `media-platform`; API remains loopback-only | [Install](evidence/tracking-install.json), [services](evidence/tracking-services.json) |
| Existing installation preserved | Configuration, prior data counts and enrolled storage identities unchanged; roots still marker-only; new feed/watch/inbox tables empty | [Installation checks](evidence/tracking-checks.json) |
| Backup | Private pre-upgrade PostgreSQL archive created; archive listing readable | [Backup](evidence/tracking-backup.json) |

The installed wheel is under `/opt/media-platform/releases/1eb3c372cb268109`. Tests use disposable PostgreSQL and generated media on Linux storage, not the household database. Generated tones and language labels do not establish actual Russian speech. The backup archive was listed, not fully restored; full restore acceptance remains Milestone 1.9. This milestone's native-service restart/health checks are not physical-server validation.

## Remaining boundaries

The configured manifest source is a working first adapter, not a live AniLiberty/AniDUB/SHIZA/AnimeVost integration. Public-source permission, supported endpoint/resource contracts and representative catalogue coverage remain open. The installed application enables no feed/provider/media origin and contains no user catalogue or media. The unavailable HP ProLiant server remains unvalidated.

This first adapter has no search, HLS/torrent resolution or air-date schedule capability. It requires a fresh bounded snapshot and strict direct-HTTP integrity evidence. New canonical entries and mappings require explicit review. Watches are bounded to 200 known episodes; status does not perform filesystem rescans. Comprehensive user/channel notification preferences, private-cache/orphan retention, DUB upgrades, broader monitoring modes, backups/restores and graphical clients remain later work. Provider/policy dependency changes can stop an accepted transfer; the tracker does not silently relax download validation.

The next implementation milestone is **1.7: torrents, batches and monitoring modes**, including the approved stop-uploading, verify/import, then remove-task-and-owned-metadata policy. Phases 2 and later remain unapproved.
