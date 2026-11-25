# Provider feeds, watchlists and notifications

Milestone 1.6 adds the `manifest_v1` adapter, durable provider polling, profile watchlists, missing-episode status, optional automatic HTTP execution, and a durable in-app notification inbox. It works without a graphical client or Gemini. Telegram and other external notification delivery belong to later phases.

## What can be connected

The `manifest_v1` adapter reads a documented JSON manifest from an explicitly configured source that you own or have permission to use. It is not a named anime website. Milestone 1.8 separately added the reviewed [AniLiberty adapter](aniliberty.md), which is enabled for the household test; AniDUB, SHIZA and AnimeVost remain unenabled while their [provider prerequisites](providers.md) are unresolved. A fresh installation enables no external provider. The cancelled Attack on Titan test remains cancelled.

Adapter capabilities are available from `GET /api/v1/tracking/capabilities`. Manifest details, episode observations, release candidates, direct HTTP resources, conditional polling and health are supported. Milestone 1.7 adds selected-file v1 torrent resource resolution and monitoring modes; see the [torrent and batch guide](torrents-and-batches.md). The manifest polling contract has no search, HLS resolution or air-date schedule support. Milestone 2.2 separately adds [AniLiberty title discovery](interactive-acquisition.md) through the acquisition API; the tracking capability flag still describes the manifest contract. The tracker returns unknown schedule fields as null rather than interpreting availability as an air date.

## Configuration and permissions

1. Enroll private storage using the [download guide](downloads.md). Import the source's initial catalogue observation, create canonical entries, and explicitly confirm its title and episode mappings using the [catalogue guide](catalogue.md).
2. Add the exact HTTPS feed origin to `provider_origins` in the native configuration. Media origins belong separately in `download_origins`. Restart both services after changing configuration. Plain HTTP is allowed only for explicit literal loopback development fixtures with the corresponding development flag.
3. Configure a feed using the administrative `PUT /api/v1/tracking/feeds` endpoint or the service-account CLI `media-platform tracking-feed PRIVATE_JSON_FILE`. The `FeedSet` contract requires the source record UUID, private endpoint, version (0 for creation), enabled state, poll interval (60–86400 seconds, default 900), permission basis (`owned`, `licensed`, or `provider_permission`), review reason, review date and permission expiry within one year. A public HTTPS permission-reference URL is optional and cannot contain credentials, a query or fragment. This records the operator's permission decision; the application cannot verify licensing claims.
4. `trust_release_metadata` defaults to false. Only explicitly trusted publishers can supply usable audio/DUB/quality evidence. Untrusted evidence is retained as unknown, never elevated by a filename, language tag, subtitle or manifest assertion. Acquisition still requires the separate default-deny source permission registry. Metadata permission does not grant acquisition permission.
5. As the profile owner, `PUT /api/v1/tracking/profiles/{profile_id}/watches` with `feed_id`, confirmed `title_id`, `version`, `enabled`, `automatic`, `notifications`, and optional `monitoring_mode` (default `existing_and_future`). Omitting the mode on an existing watch preserves it. Automatic defaults to false. Both this explicit monitoring grant and the saved policy's `automatic_enabled` must be true to queue downloads. Logging out does not revoke a saved monitoring grant; disabling the watch or account stops new automatic work. An already accepted transfer uses its normal download controls and runtime dependency checks.

The feed URL and private manifest cache are flushed private files inside enrolled staging. They never appear in jobs, catalogue observations, candidates, plans, notification payloads, API representations or logs. Response bodies are bounded, validated, and treated only as data. Configuration errors never echo submitted secrets. Protect private input files and remove your own temporary input copies when no longer needed.

## Manifest contract

The strict top-level JSON object has three fields:

```json
{
  "schema_version": 1,
  "observation": { "...": "ObservationInput fields from the catalogue contract" },
  "releases": []
}
```

This is a structural illustration, not a valid catalogue observation. Use the generated [manifest JSON Schema](contracts/manifest-v1.schema.json) and [feed configuration JSON Schema](contracts/feed-config.schema.json). The test fixtures in `tests/test_tracking.py` create a complete original-media example. Each manifest covers exactly the configured source record. Up to 200 source episodes and 200 release entries are accepted, within a default 1 MiB response limit. Observations must be at most 24 hours old. Releases use the existing release metadata fields (source episode and release IDs, timestamps, availability, protocol, checksum/container/size, quality and separate audio/subtitle evidence). Provider manifests do not supply application UUIDs or mapping versions; the adapter binds releases to the current explicit local decisions.

Available HTTP releases can additionally include a private `url` and `url_expires_at`. Both must be present together and the resource cannot outlive release validity. The downloader's exact-size, SHA-256, container, stream-index, origin and evidence requirements still apply. Unsupported/incomplete candidates remain inspectable without starting a transfer. A strict length-delimited `application/json` response is required; redirects, compressed/chunked bodies, credential headers and cookies are unsupported by this first adapter.

Keep timestamps stable when evidence is unchanged; publish newer timestamps when evidence changes. A source observation can add episodes without inventing canonical mappings. New episodes remain pending until explicitly mapped. A subsequent conditional response can replay the private cached manifest against newly confirmed mappings. A source identity or episode-numbering change requires review. Omission of a release does not prove withdrawal; publish `availability: "withdrawn"` explicitly. Omitted evidence expires at its declared validity deadline.

## Polling and recovery

The existing native worker schedules due feeds and watch reconciliation. It checks due work at startup and on its five-second heartbeat. `media-platform tracking-schedule` also enqueues due work; it cannot bypass configured intervals, outstanding jobs or provider backoff. Watch reconciliation is scheduled every 30 seconds. There is one pending/running poll per provider and an OS lock fences overlapping provider processes. Provider-wide pacing enforces at least 60 seconds between successful requests; this is a conservative application setting, not a claimed provider quota.

Feed requests use exact origin allowlists, pinned validated addresses, TLS verification, no proxy environment, bounded socket/whole-request timeouts and no redirects. ETag/Last-Modified validators are supported. Errors use bounded exponential backoff with jitter; valid `Retry-After` deadlines apply across all feeds sharing the provider. Expired permission prevents polling and automatic acquisition. A failed provider does not stop unrelated jobs. Polling happens in a dedicated child process that terminates with its parent worker.

Observation/candidate publication, feed health and the applied-job marker commit together under a current lease. Retries recognize already-applied polls. Automatic plan/transfer creation, per-episode state and notification insertion also commit together; profile locks serialize competing watches. Protocol-specific queue recovery handles transfer interruptions. No automatic retry creates a replacement for a paused, cancelled or failed transfer; use its existing resume/cancel/discard controls. Completed files are retained. [Milestone 1.8](dub-upgrades.md) adds explicitly opted-in DUB upgrades that preserve originals. [Milestone 1.7](torrents-and-batches.md) adds batch/season plans and existing-only/future-only monitoring.

Source and policy changes remain fail-closed: changes to the dependencies used by an accepted download can stop it. Updating a provider timestamp/version is not permission to change the bytes of an accepted candidate. Use normal review and resume/replanning when source evidence changes.

## Status and inbox API

All paths below start with `/api/v1/tracking` and require a bearer session.

| Route | Access and result |
|---|---|
| `GET /capabilities` | Authenticated adapter capability flags |
| `GET`, `PUT /feeds` | Admin: sanitized health/configuration listing or versioned configuration |
| `POST /feeds/{id}/state` | Admin: versioned enable/disable; does not reset backoff |
| `GET`, `PUT /profiles/{id}/watches` | Shared read; owner-only versioned changes |
| `GET /watches/{id}/status` | Shared read: observed episode states, missing IDs, eligibility/rejection reasons and timestamps |
| `GET /profiles/{id}/notifications` | Shared read: persistent inbox, optional `unread_only=true` |
| `POST /notifications/{id}/read` | Marks read only for the current user; idempotent |

Listings accept bounded `limit`/`offset`. Administrators do not automatically gain access to private watchlists or inboxes. Watch owners can mute notifications. Read markers are separate for each authorized user. Event keys prevent repeated polls from producing repeated availability/completion notifications. Announcements, available releases and releases matching the saved policy are separate events; an announcement never queues a download.

Status is a timestamped reconciliation snapshot, not continuous filesystem scanning. Missing normally means no completed import for that profile/episode; it does not assert that a release exists. Since Milestone 1.9, retained assets marked unhealthy by a [library scan](operations.md) produce `library_attention_required` and a missing indication without automatically downloading another copy. Unknown episodes and explicitly unavailable releases remain distinct from eligible candidates. A watch covers at most 200 known canonical episodes in its confirmed source part/title; larger series must be split into reviewed source parts; batch requests also have a 200-episode bound. Canonical creation and mapping review remain explicit operations. Publisher air-date schedules, detailed notification-channel preferences and broad orphan-cache retention remain outstanding.
