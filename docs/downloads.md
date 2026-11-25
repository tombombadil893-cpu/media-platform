# HTTP downloads and safe import — Milestone 1.5

Milestone 1.5 introduced execution of approved HTTP plans through the durable worker. It transfers bytes, checkpoints progress, resumes where safe, verifies the complete file and publishes a shared library object. Native Ubuntu/WSL is required. Application 0.5.0 adds [configured manifest polling and watchlist automation](tracking.md); named anime-provider connections remain open. [Milestone 1.7](torrents-and-batches.md) adds selected-file torrents, completion cleanup, batches and monitoring modes.

## From a plan to a download

The [planning rules](planning.md) still govern identity, source permission, voice evidence, DUB, quality and profile ownership. Creating or confirming a plan does not itself start a transfer. HTTP plans report `execution_status: explicit_http_execution`; selected torrent plans report `explicit_torrent_execution`.

For execution, the release candidate must additionally contain:

- `protocol: http`, a known exact `size_bytes`, and `content_sha256` containing the expected lowercase SHA-256 digest supplied by a trusted source/reviewer.
- `container: mkv`, `mp4` or `webm` and the existing verified video/audio properties.
- A real, zero-based `stream_index` for each declared audio track. Required subtitle candidates need stream indices too. A stream index identifies the container stream, not its position within the audio-only list.

The checksum and stream metadata are part of the candidate fingerprint reviewed by the plan. This milestone requires an expected checksum before downloading; sources that cannot supply one are not yet supported by this execution contract. A checksum binds bytes to the reviewed candidate but does not independently prove its spoken language or DUB identity.

An administrator supplies a separate private HTTP resource using `{candidate_id, candidate_version, url, expires_at}`. The URL is a secret field, is never returned, and is stored in a mode-0600 file in private staging. Database rows, plan snapshots, jobs, errors and audit events contain only identifiers/fingerprints. Resource expiry is at most 24 hours away. URLs cannot contain embedded usernames/passwords, fragments, whitespace or control characters. Authorization headers/cookies and provider URL resolution are not implemented yet.

The profile owner calls `POST /api/v1/downloads/execute` with `{plan_id, version, resource_id}`. The service requires an authorized, unexpired plan, rechecks all policy/identity/permission dependencies, checks storage, reserves capacity and queues a transfer atomically. Repeating the request returns its existing transfer. A resource bound to a different candidate/version cannot be substituted. Sources must separately be permitted in the acquisition registry; an allowed network origin alone grants no acquisition permission.

Authorization is consumed when the transfer is accepted into the queue. The 15-minute plan lifetime and candidate observation lifetime do not subsequently terminate a long accepted transfer. The worker continues to check the active owner, plan cancellation and current policy/candidate/mapping/source/DUB versions at checkpoints and before publication. Changed or withdrawn evidence blocks progress. Login session expiry does not cancel an already accepted household download. A paused transfer can resume under unchanged authorization, with a fresh resource URL for the same exact candidate bytes if the old URL expired. Changed policy/evidence requires a new plan.

## Storage enrollment

Defaults are private application directories:

```toml
download_staging_dir = "/var/lib/media-platform/staging"
download_library_dir = "/var/lib/media-platform/library"
download_origins = []
download_allow_loopback_http = false
download_free_margin_bytes = 1073741824
download_socket_timeout = 10
download_attempt_timeout = 21600
download_verify_timeout = 21600
```

Enroll the intended storage explicitly, inside Ubuntu as root, after any intended mounts are present:

```bash
runuser -u media-platform -- env MEDIA_CONFIG=/etc/media-platform/config.toml /opt/media-platform/current/venv/bin/media-platform storage-init
```

The CLI creates only each final directory; its parent must already exist. New roots must be empty, owned by `media-platform` and mode 0700. Existing enrolled roots are checked rather than replaced. An interrupted enrollment can reuse an otherwise empty directory containing only its valid marker. Runtime workers never create or silently re-enroll roots.

Each root is bound to its path, filesystem ID, directory inode and private UUID marker. Filesystem ID is used instead of a boot-dependent Linux device number. Roots are opened component by component without following symlinks; files use dirfd-relative operations and generated names. Missing mounts, replaced directories, changed markers, unsafe permissions and symlinks stop work. Restore the correct mount/configuration before retrying; do not point a live enrollment at a replacement directory or edit its identity records to suppress an error. Physical Gen8 mount/reboot behavior still needs production validation.

For custom mounted storage, create private empty directories owned by the service account, update TOML, and add the exact paths to `ReadWritePaths=` in systemd drop-ins for **both** API and worker. Include appropriate mount dependencies such as `RequiresMountsFor=`. The shipped units otherwise allow writes only under the application state directory. Reload systemd and restart both services after reviewing the configuration. Do this before enrollment; moving an existing library is a separate, as-yet-unimplemented operation.

Reservations account for one full staging copy and one full library copy, plus the configured free-space margin. When both roots share a filesystem, both copies count against that filesystem. Existing partial allocation can make reservations conservative. This application cannot reserve capacity against unrelated programs; disk-full and read-only failures still stop safely. Paused/failed transfers retain reservations for recovery; cancellation or partial discard releases them.

Library files use content-addressed names such as `<sha256>.mkv`. Database links retain the canonical title/episode, profile and plan through each transfer. Identical verified bytes can be shared without duplicate transfers or library copies. Human-friendly browse layouts and playback clients remain later work; filenames are never constructed from untrusted media titles or remote filenames.

## Network and resume behavior

`download_origins` contains exact permitted origins, for example `https://permitted.example`. It defaults to empty. Normal remote transfers require HTTPS with certificate and hostname verification. The development-only loopback option permits explicitly allowed loopback origins and HTTP; it does not allow private LAN or metadata-service addresses. Installation does not enable it.

The HTTP transport uses a small Python standard-library client to connect to an already validated IP address while preserving the original TLS hostname. All resolved addresses must pass the address policy; the connection does not resolve the name a second time. Environment proxies, redirects, automatic cookies and decompression are disabled. Providers requiring redirects must later resolve an approved final origin through their adapter rather than relying on automatic redirect following.

Only bounded, identity-encoded responses with a single exact Content-Length are accepted. Chunked responses are deliberately unsupported in this milestone. DNS, TLS, headers and each read have a wall-clock deadline, including peers that trickle incomplete headers. Each attempt also has a total time bound. Transient connection/disconnect/server errors retry with the existing bounded queue backoff, up to five attempts; permanent integrity or policy errors fail for review.

Checkpoints flush the partial file before recording its byte count. After a crash, uncommitted trailing bytes are truncated back to the saved checkpoint. Resumption uses Range and If-Range with a strong ETag. A 206 response must give the exact requested range, total size, remaining length and unchanged validator. A server that ignores Range may restart from byte zero when the validator is unchanged; it is never appended to the partial file. A changed validator or false range is rejected. Without a strong validator, retry starts from zero. These rules follow [HTTP range semantics](https://www.rfc-editor.org/rfc/rfc9110.html#name-range-requests).

The transfer runs in a separate process with an OS file lock in addition to its database lease. Worker death kills its child, and media-tool subprocesses also terminate on parent death. An old or overlapping worker cannot publish after losing its lease. A per-content lock serializes simultaneous requests for identical bytes; later requests verify and reuse the completed library object.

## Verification and import journal

Verification checks exact byte length and SHA-256, then probes the container and compares its video codec, resolution, SDR/HDR signal and selected audio stream/codec with the approved candidate. Conflicting language tags reject a file, but matching tags do not prove spoken language. Required subtitle streams must exist. Unknown color-transfer metadata is not treated as proof of SDR. The current contract requires one video stream; ambiguous multiple-video files are rejected. WebM is limited to the currently supported AV1 video and compatible audio codecs.

FFmpeg then fully decodes audio/video into a null sink with errors treated as failures; the original file is preserved without transcoding. The tools receive a local file descriptor, bounded output/time/allocation settings and a restricted protocol/demuxer list. This validates decodability and declared properties, not story accuracy or actual speech identity. See [FFmpeg stream selection](https://ffmpeg.org/ffmpeg.html#Stream-selection) and [the Python HTTP client](https://docs.python.org/3.14/library/http.client.html) for the underlying primitives.

Import proceeds through durable boundaries:

1. Persist a prepared import journal after verification.
2. Copy to a private temporary file inside the library filesystem, verify the copy's checksum, flush the file and directory. This also supports different staging/library filesystems.
3. Recheck authorization, storage identities and the current lease under database locks, then publish with a non-overwriting hard link inside the library filesystem.
4. Flush the directory, record the asset and completed transfer, and commit the journal. Only then remove owned staging/temporary names.

Recovery can repeat any boundary, including a crash after publication but before the database commit. A pre-existing destination must have the exact expected bytes; unrelated content is never overwritten. Partial files and import temporaries are protected against unsafe hard links. Failed imports retain recoverable staging. A failed cleanup leaves owned files for later reconciliation instead of deleting library media. Library-object deletion and broad orphan/secret-file retention cleanup are deferred to operations work.

## Controls and API

All routes below begin `/api/v1/downloads` and use the existing bearer authentication. Owners control transfers; explicit profile members may read them. Administrator status alone does not grant private-profile access. Transfer action versions change on controls/completion, not each progress update.

| Route | Behavior |
|---|---|
| `GET /storage` | Admin inspects enrolled root identities and paths |
| `POST /resources` | Admin supplies a private URL bound to a candidate; safe resource ID returned |
| `POST /execute` | Owner queues an authorized plan using `{plan_id, version, resource_id}` |
| `GET /profiles/{profile_id}` | Shared-member paginated download list (`limit`, `offset`) |
| `GET /{transfer_id}` | State, bytes, speed, attempts, safe error code, reservation and asset ID |
| `POST /{transfer_id}/actions` | Owner sends `{version, action, resource_id?}` |
| `GET /{transfer_id}/asset` | Shared-member verified asset metadata; no playback endpoint yet |

Actions are `pause`, `resume`, `cancel` and `discard_partial`. Pause/cancel fence the job; the worker stops at its next heartbeat. Pause retains progress and can resume. Cancel is final for that transfer and preserves its partial file until explicitly discarded. Discard requires a stopped transfer and an available exclusive file lock; it removes only that transfer's staging part and never library media. Resume can supply a new private resource for the unchanged candidate. A corrupt retained partial should be explicitly discarded before retrying. Generic `/jobs/{id}/cancel` directs HTTP/torrent jobs to these profile-aware controls.

Local `download-resource FILE` imports a private JSON resource document without echoing the URL. Keep that input file private and remove it when no longer needed. `storage-init` enrolls storage; execution and profile controls use the authenticated API. The [foundation guide](foundation.md) explains account bootstrap and service operation.

## Validation and limits

`tools/test_foundation.py` uses a disposable PostgreSQL cluster and retained Linux-filesystem temporary directories. The download suite generates its own test pattern/tone media, serves it locally and tests HTTP faults, TLS validation, process death, publication-boundary crashes, mount/space failures, sharing, authorization and secret redaction. The tone's `rus` tag exercises metadata handling and is not evidence of Russian speech. No live provider catalogue or household media is used.

A fresh native install starts with no permitted download origins, providers or supplied URLs. Tests do not seed the household database or library. A trusted checksum and permitted direct URL can exercise HTTP downloads manually. The [tracker](tracking.md) can obtain such resources from an explicitly configured manifest source and automatically queue missing episodes under an enabled watch and policy. Later increments added [torrent downloads](torrents-and-batches.md), the [AniLiberty adapter](aniliberty.md), and [schedules/scans/backup](operations.md). Broader media-format support, automatic retention and graphical clients remain outstanding. The [acceptance guide](acceptance.md) demonstrates the integrated workflow against the installed wheel.
