# Torrents, batches and monitoring modes — Milestone 1.7

Milestone 1.7 introduced selected-file BitTorrent v1 transfers, batch plans and availability cutoffs in application 0.6.0. These are backend API/CLI features; graphical clients remain later phases. Subsequent releases added the separately reviewed [AniLiberty adapter and torrent-probe contract](aniliberty.md), [DUB upgrades](dub-upgrades.md), and [operations controls](operations.md). A fresh installation still enables no external source or torrent networking by default.

## Torrent setup and file selection

The verified native dependency is Ubuntu 26.04's `python3-libtorrent` package, binding version **2.0.12.0** (package **2.0.12-1**, Python 3.14 ABI). The installer checks it before changing accounts or services. The application loads only the matching native extension, not all system Python packages. A different binding version fails closed pending validation.

Defaults enable no torrent network access:

```toml
torrent_enabled = false
torrent_allow_public_peers = false
torrent_allow_loopback_peers = false
torrent_tracker_origins = []
torrent_attempt_timeout = 21600
torrent_stall_timeout = 300
torrent_download_limit = 0
```

Enabling execution also requires the source's separate acquisition permission, a profile policy containing `torrent` in `protocols`, current reviewed identity/DUB/quality evidence and enrolled private storage. A source or release requiring post-download seeding is rejected. Public peers require explicit configuration; the loopback option is for generated development fixtures. Private LAN, link-local and multicast peers remain blocked. The bandwidth limit is bytes per second **per active transfer**, with zero meaning unlimited; it is not a household-wide bandwidth scheduler.

Inspect an administrator-supplied `.torrent` without contacting any tracker or peer:

```bash
media-platform torrent-inspect /private/path/fixture.torrent
```

The result lists the info hash and zero-based file indices, display names and sizes. It omits announce URLs, passkeys and web seeds. The equivalent authenticated admin route is `POST /api/v1/downloads/torrent-inspect` with `{metainfo_base64}`. Original names are for review only: the engine writes generated flat filenames inside a private transfer directory. Unsafe paths, symlinks, padding/special file attributes and duplicate paths are rejected.

Each reviewed release candidate selects **one file** using `torrent_info_hash` (40 lowercase hexadecimal characters) and `torrent_file_index`. It must additionally supply the expected file SHA-256, exact size, container and verified stream properties/indices required by [HTTP execution](downloads.md). Piece SHA-1 hashes alone do not satisfy this expected-file checksum requirement or establish a DUB identity. Select multiple episodes by binding their candidates to the respective indices and creating a batch.

An admin supplies a separate private resource:

```json
{
  "candidate_id": "REVIEWED-CANDIDATE-UUID",
  "candidate_version": 1,
  "metainfo_base64": "BASE64-OF-V1-TORRENT",
  "peers": [{"host": "PERMITTED-LITERAL-IP", "port": 6881}],
  "use_trackers": false,
  "expires_at": "FUTURE-TIMESTAMP-WITHIN-24-HOURS"
}
```

Use `POST /api/v1/downloads/torrent-resources` or the local `torrent-resource PRIVATE_JSON_FILE` command. The response contains identifiers, file index/count and expiry, never raw metainfo or peer/tracker credentials. Private inputs are stored as mode-0600 files; SQL stores fingerprints and non-secret identity only. The general API/JSON CLI request limit remains 64 KiB by default. For larger metainfo, an administrator can raise `max_body_bytes` to 524288 (maximum 1048576). Decoded metainfo is independently capped at 256 KiB and 1,024 files.

Set `use_trackers: true` only with explicitly allowed HTTP(S) origins in `torrent_tracker_origins`. Announce requests use the application's bounded, DNS-pinned, certificate-verified transport. Redirects, implicit cookies/proxies, chunked responses and unapproved origins are unsupported. Retry-After and announce intervals are honored. Returned peers must pass the same address rules as explicit peers. Tracker URLs and passkeys stay in private files and memory.

The native engine has no DHT, PEX, local discovery, web seeds, UPnP/NAT-PMP, public incoming listener or uTP. It opens outbound TCP connections to approved peers. This deliberately limits swarm reachability. The first implementation supports v1 `.torrent` metainfo only, not magnets, v2/hybrid torrents, UDP trackers, arbitrary private-tracker authentication or providers lacking trusted expected file checksums.

The owner executes the authorized plan through the existing `/api/v1/downloads/execute` route. Its `resource_id` input accepts the newly returned torrent resource UUID. Transfer responses identify `protocol: torrent`, `torrent_resource_id` and a null HTTP `resource_id`. Existing pause/resume/cancel/discard controls and profile privacy rules apply. `GET /api/v1/downloads/{id}/torrent` adds selected-file identity, durable stop/cleanup times, resumed bytes, hash failures and cleanup errors.

## Completion, recovery and deletion

Each selected file runs in a separate child process with a native completion-guard thread. Worker death kills its child; leases and OS locks fence stale or overlapping attempts. The guard pauses the torrent and session as soon as selected-file completion is observed, independently of a blocked database or tracker request. Native automatic management/seeding is disabled. Uploading can occur during active downloading; event latency is not a guarantee of zero bytes after the completion instant.

On restart, a complete expected file is hashed before any engine is constructed. Otherwise the engine rechecks local pieces with networking disabled before enabling outbound downloads. Saved resume files are recovery receipts, never authority to skip integrity checks or restore arbitrary paths/peers. A durable completed-file marker prevents automatic networking restart if a retained file later changes: that transfer fails for review and explicit discard.

The paused/flushed receipt precedes a durable `network_complete` state and media verification. The existing SHA-256, FFprobe/full FFmpeg decode and non-overwriting import journal then run. A verification/import failure retains paused files and metadata for recovery. After the library commit, the engine handle is removed **without a delete-files flag**, the session shuts down, and only the owned transfer workspace is removed. A private resource is retired/deleted once no unfinished transfer references it. Imported media and non-secret audit history remain.

Unselected files are not intentionally downloaded, although boundary piece bytes may be needed. Capacity includes two boundary pieces; all such data stays inside the app-owned workspace. There is no deletion of source/seed files or unrelated user media. Different file indices use separate transfers, so boundary pieces may be fetched twice. Identical selected file bytes across requests share the verified library object through the existing content lock.

Interrupted post-commit cleanup is scheduled as internal `torrent.cleanup` work, including a crash on the final download attempt. Unsafe/unexpected entries stop cleanup and leave a visible error. Jobs have bounded retry attempts; terminal cleanup failures are reconsidered after an hour so corrected storage can recover without a tight retry loop. Empty-directory interruptions are recoverable. Broad orphan-resource retention remains outstanding: cleanup removes the resource used by a completed transfer, not every older replaced or failed-ingestion resource.

The protocol behavior is based on [BitTorrent v1 / BEP 3](https://www.bittorrent.org/beps/bep_0003.html) and the validated native [libtorrent 2.0.12 flags](https://raw.githubusercontent.com/arvidn/libtorrent/v2.0.12/include/libtorrent/torrent_flags.hpp). The application keeps its own authorization, recovery and publication rules around these protocol primitives.

## Batch and season requests

All batch routes use `/api/v1/batches` and existing bearer authentication. Owners mutate; explicit profile members can read. Administrator status grants no automatic access to a private profile.

1. `POST /api/v1/batches`, with `Idempotency-Key`, accepts `{profile_id, title_id, scope, mode, season?, episode_ids?, candidates?}`. Scope is `episodes`, `season` or `title`. A batch snapshots 1–200 known canonical episodes. Season scope includes its season/cour parts and excludes separate specials. Later catalogue additions never silently enlarge a reviewed batch.
2. Inspect `GET /{batch_id}` or the paginated `GET /profiles/{profile_id}` list. Each item records a plan, a blocked reason, or an already requested/downloaded transfer. Existing paused, failed and cancelled transfers count as already requested; they require their own controls or a later explicit upgrade workflow.
3. Assisted/manual batches use `POST /{id}/challenge` with `{version}`, then `/confirm` with `{version, token}`. One short-lived, single-use, session-bound token confirms all eligible item plans. Manual mode requires an exact candidate UUID per non-skipped selected episode in `candidates`. Automatic mode requires profile automatic-policy permission and cannot force candidates.
4. `POST /{id}/execute` with `{version, resources?: {EPISODE_UUID: RESOURCE_UUID}}` separately enqueues the authorized items. Omitted resources select the latest valid resource for that exact approved candidate. Any missing resource, changed dependency or storage failure prevents partial queue creation. New sequential batches require explicit review of blocked gaps: resolve them or create a fresh request with `skip_episode_ids` before confirmation. They never silently choose a different release. Legacy receipts retain their original exclusions.
5. `/cancel` with `{version}` cancels an unexecuted batch and its planned items. An executed batch is a receipt; control its individual downloads. If an item was already started through the single-plan API, batch cancellation also directs you to download controls. This avoids cancelling work shared with an overlapping request.

Overlapping batches and tracker reconciliation serialize on the profile. They adopt existing transfers instead of creating another transfer for the same profile/episode. A new sequential review may coordinate already-requested unfinished transfers even when no new transfer is needed. A batch with neither eligible plans nor unfinished reusable work is `blocked`, with dispositions explaining the result. Policy changes, candidate/mapping changes, independent changes to an item plan or the review deadline stale the batch. Execution retries return the same receipt; changing a retry's resource map is rejected.

## Monitoring modes and cutoff

Watch configuration adds `monitoring_mode`:

| Mode | Automatic acquisition scope |
|---|---|
| `existing_and_future` | All eligible known episodes, including later releases; existing behavior/default |
| `existing_only` | Releases already available at the saved baseline, including gaps up to its highest available episode number in each reviewed part |
| `future_only` | Episodes beyond that existing baseline, including previously announced episodes that become available later |

“Future” is based on **availability**, not the date a canonical episode was added. At watch creation/mode change, the service captures a fresh successful permitted manifest's available source episode IDs, confirmed canonical IDs and per-part highest available number. If no healthy snapshot is available, the cutoff remains pending; existing-only/future-only downloads wait for the first successful snapshot. The first future-only poll therefore cannot download an existing backlog.

Available source IDs are remembered even before a manual mapping exists, preventing a late mapping from disguising backlog as a future release. Lower-number backfill within an established part remains existing. A newly introduced part is conservatively outside these two cutoff scopes until a reviewed mode change captures it. Changing notification/automatic/enabled settings while preserving the mode preserves its baseline; changing mode captures a new one. `cutoff_at` is exposed in the watch response; null means no availability baseline yet.

Status records include `monitored`; missing-episode lists and automatic/availability notifications respect the scope. Existing transfers remain visible and keep their usual controls. This is not an air-date scheduler or a rescan of arbitrary library files.

## Manifest source extension

The private `manifest_v1` release contract can carry `torrent_metainfo_base64`, `torrent_peers`, `torrent_use_trackers` and `torrent_expires_at` alongside the public reviewed torrent hash/index. The provider runner resolves these into private resources only when torrent execution is configured. It removes private fields before candidate ingestion. The same permission, trust, identity, policy and monitoring gates apply to automatic torrent downloads. See the regenerated [manifest schema](contracts/manifest-v1.schema.json).

Acceptance uses original generated videos, local HTTP fault servers and a local libtorrent seed on disposable Linux storage. Generated tones with language tags do not establish Russian speech or a real DUB group. Public provider permissions, realistic swarm coverage and physical Gen8 deployment remain unverified.

Application 0.13.0 makes new batches sequential by default. Saved canonical numeric order gates queue admission until verified import; pause/failure/cancellation holds later items. Overlapping receipts share profile/title ordering and transfers. Explicit skips never cancel shared work. Existing migrated receipts remain legacy. See the [sequence contract](sequential-downloads.md) for API fields, gaps, skips, migration and restore behavior.
