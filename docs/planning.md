# Policies and download plans — Milestone 1.4

Milestone 1.4 introduced policy evaluation and durable plans in application 0.3.0. Milestone 1.5 added [explicit HTTP execution](downloads.md). Application 0.5.0 adds [watchlist automation](tracking.md): an enabled automatic watch and saved automatic policy can authorize and enqueue a matching missing episode in one transaction. Creating or confirming a plan through the planning API still does not itself start a transfer; HTTP plan responses retain `execution_status: explicit_http_execution`; torrent selections use `explicit_torrent_execution`. Manual callers submit the authorized plan and matching private resource to the download execution endpoint. [Milestone 1.7](torrents-and-batches.md) implements selected-file torrent execution, the approved cleanup policy and batch authorization.

## Release evidence and identity

An administrator or a trusted local CLI operator can submit `ReleaseInput` metadata. A candidate refers to one existing source record, one source episode and an opaque release ID. It requires current, explicitly confirmed title and episode mappings and their `observation_revision`, `mapping_version` and `episode_mapping_version`. Similar names, suggested matches and a title confirmation without an episode confirmation cannot authorize a candidate.

The bounded contract includes observation/expiry times, `announced`/`available`/`withdrawn` availability, HTTP/torrent protocol, post-completion seeding requirements, size, resolution, video codec, SDR/HDR status and separate audio/subtitle tracks. It contains no transfer URL, filesystem path or credential field. Release IDs cannot be URLs. Tracks have unique opaque IDs; at most 32 audio and 64 subtitle tracks are accepted. Validity is capped at 24 hours from observation. Future observations beyond five minutes are rejected.

Identical observations are idempotent. A change requires the current candidate `version` and a strictly newer observation time. A candidate stores its current payload, mapping binding and fingerprint; each plan retains its own immutable evaluation snapshot. Refreshing source observations or changing mappings requires fresh candidate evidence before a new plan can act. Expired and withdrawn records remain explainable but ineligible.

Evidence labels distinguish unknown claims, release labels, stream tags, trusted provider metadata, human review and file probes. These labels are assertions made by the privileged importer, not automated speech recognition. An administrator must actually verify human-reviewed claims; future adapters must define which provider fields are trustworthy.

Only `trusted_metadata` and `human_verified` can establish audio language, voice type or DUB group. A file probe may establish codec/resolution/HDR properties; a tag or generated tone labelled Russian cannot prove Russian speech. Russian subtitles never substitute for Russian audio. One individual audio track must satisfy all audio conditions; the planner cannot combine the language of one track with the voice type or studio of another.

## DUB groups and source permissions

Canonical DUB groups have stable UUIDs, active status and versions. Provider-specific aliases require an explicit mapping to a canonical group and a review reason. Name similarity alone never establishes that two studios are identical. Aliases are normalized for case, Unicode width and punctuation; group or alias changes invalidate outstanding confirmation snapshots. A retired group cannot be selected for a new preferred-only policy.

The separate acquisition registry defaults to deny when a provider has no entry. Each entry records HTTP/torrent permission, whether the source requires seeding after completion, a version and an administrative reason. Metadata API access does not imply permission to acquire media. Enabling this setting records a prior permission decision; it does not establish rights by itself. No real provider is enabled by installation or tests.

Torrent candidates that require post-completion seeding, either directly or through their provider, are blocked in every selection mode. The [torrent runner](torrents-and-batches.md) implements pause, verified import and owned-data cleanup under the user's completion policy.

## Profile and title policies

Each profile has independent `anime`, `movie` and `tv` category policies. A `title:<canonical UUID>` policy is a complete replacement for that title, rather than a partial JSON merge. Unspecified fields take contract defaults; a null audio/subtitle language inherits the profile's corresponding language. Writes use optimistic versions: `0` creates an unset scope, then the last returned version updates it. A `409` requires a fresh read and review. Owners write; explicitly shared members read. Administrator status alone does not grant access to another profile.

Built-in anime policy requires voiced Russian audio using the profile's anime preference; movie/TV policy requires English original audio using its other-audio preference. Available audio modes are:

- `any_voice`: verified dub, professional dub, multiple/single voice or voice-over in the requested language.
- `preferred_only`: the same voice requirement plus the exact canonical DUB group; absence blocks the plan, with no fallback.
- `original_audio`: verified original audio in the requested language.
- `any_audio`: verified language and codec without requiring a particular voice type.

Milestone 1.8 adds `upgrade_later` and `custom_priority`, completing the four DUB strategies alongside `any_voice` and `preferred_only`. See [DUB priorities and retained upgrades](dub-upgrades.md) for canonical tiers, delayed fallbacks, separate automatic-upgrade authorization and retained originals. `any_audio` is an explicit policy choice, never an automatic escape from a stricter mode.

The default quality policy requires known size up to 10 GiB, 1080p, SDR, H.264/HEVC/AV1 video and AAC/AC3/EAC3/FLAC/Opus audio. All required media properties need appropriate evidence. Policies can select 720p/1080p/2160p, reorder permitted codecs/resolutions, allow/require HDR, change the size cap, require subtitles, constrain providers/protocols and rank preferred providers. HTTP is the default protocol. An empty provider allowlist applies no extra restriction but still requires the acquisition registry's permission. Automatic selection is disabled by default.

Eligible releases rank lexicographically by resolution preference, provider preference, video codec and selected audio codec. Observation time then candidate UUID break ties deterministically, with earlier observations first. The preferred provider list never waives an eligibility requirement. Preview reports reasons at candidate and individual-track level and shows the selected audio track. More than 200 candidates for one episode requires an exact manual/assisted selection instead of silently truncating the selection pool.

## Selection, review and confirmation

Manual mode requires an exact candidate. Assisted mode recommends the highest-ranked eligible candidate or accepts an exact eligible choice. Automatic mode selects by policy only and requires `automatic_enabled: true`. All modes use the same hard constraints, confirmed identity and source permissions. A manual selection can choose a lower-ranked eligible release; changing a hard constraint requires a separate explicit policy update.

Create a plan with a unique `Idempotency-Key` and `{profile_id, episode_id, mode, candidate_id?}`. Repeating the same key and request returns the original plan, including its old state; different arguments return `409`. Use a new key after making a fresh decision. An ineligible request produces a persisted `blocked` plan with reasons. Eligible manual/assisted plans start `proposed`; explicitly enabled automatic policy creates an `authorized` receipt without a human challenge.

For a proposed plan:

1. Read its candidate, selected audio, policy and rejection reasons.
2. Request a challenge using its latest `version`. The service rechecks dependencies, increments the version and returns a random confirmation token once.
3. Within two minutes, submit the returned version and token in the confirmation JSON body from the same login session. Never put either authentication or confirmation tokens in URLs.
4. Confirmation locks the owner/session, profile and plan, rechecks candidate/mapping/policy/source/DUB versions and eligibility, then consumes the token and authorizes the plan atomically. Concurrent/repeated confirmations cannot both succeed.

Only the token hash is stored. A new challenge rotates the token; logout/revocation, another session, another plan, an expired token, stale version or changed dependencies prevents confirmation. Dependency changes persist a `stale` state and discard the token. Plan expiry is 15 minutes from creation, capped by candidate validity. A challenge cannot revive an expired/stale/blocked/cancelled plan. Cancellation clears confirmation material and can also cancel an unused authorized receipt.

GET/list operations do not rewrite historical plan states. An old `authorized` state records a past decision, not an assurance of current eligibility. The download execution endpoint revalidates the receipt, expiry, owner, policy, candidate, mappings and source permissions transactionally before queueing a transfer. Accepted transfers continue checking dependencies and cancellation during execution; see the download guide for the authorization lifetime and resume contract.

## API and local CLI

Routes below start with `/api/v1/planning` and require the existing bearer authentication. Foundation body/rate limits, safe errors, no-store headers and audit events apply. List routes use `limit` 1–100 and `offset`.

| Routes | Access and purpose |
|---|---|
| `POST /dub-groups`, `PATCH /dub-groups/{id}` | Admin creates or changes active status, with version |
| `GET /dub-groups` | Members read canonical group choices |
| `PUT` / `GET /dub-aliases` | Admin maintains verified provider aliases |
| `PUT /sources/{provider}`, `GET /sources` | Admin records protocol permission and seeding requirement |
| `POST /candidates`, `GET /candidates/{id}` | Admin imports/reads bounded candidate evidence |
| `GET` / `PUT /profiles/{id}/policies/{scope}` | Shared-member read / owner versioned write |
| `GET /profiles/{id}/episodes/{episode_id}/preview` | Shared-member explained evaluation |
| `POST /plans` | Owner creates a plan; `Idempotency-Key` required |
| `GET /profiles/{id}/plans`, `GET /plans/{id}` | Shared-member read of safe snapshots |
| `POST /plans/{id}/challenge` | Owner requests a confirmation token using `{version}` |
| `POST /plans/{id}/confirm` | Owner confirms using `{version, token}` in the issuing session |
| `POST /plans/{id}/cancel` | Owner cancels using `{version}` |

For example, an owner can PUT this policy to the profile's `anime` scope after an administrator has created and verified the chosen group:

```json
{
  "version": 0,
  "rules": {
    "audio_mode": "preferred_only",
    "preferred_group_id": "<canonical-dub-group-uuid>",
    "audio_language": "ru",
    "resolutions": [1080],
    "automatic_enabled": false
  }
}
```

`planning-import-release FILE` validates one local JSON document and imports metadata only. `planning-inspect PLAN_UUID` returns a safe stored snapshot. Both trust the local service-account boundary like the existing catalogue CLI; neither fetches a URL nor confirms a plan. Complete input definitions are in `planning_schemas.py` and opt-in local OpenAPI. Original generated test inputs are in `tests/test_planning.py`, used only in a disposable database.

## Migration and testing

Schema `0003_planning` adds six tables without changing the earlier migration files. The common runner `tools/test_foundation.py` now checks foundation and catalogue data survival, final schema agreement, disposable upgrade/downgrade/re-upgrade, and all three implemented backend layers. Never run its pytest suite against the installed household database. Build and install a wheel using the foundation guide after taking a backup. Downgrading this migration deletes all planning data and is only tested on the disposable cluster.

HTTP/torrent execution additionally requires a checksum, container and real stream indices bound into the reviewed candidate; see the [download contract](downloads.md). Configured manifest polling is available in [Milestone 1.6](tracking.md); named-provider permissions/connections, physical Gen8 validation, advanced scheduling, upgrade policies and graphical review clients remain open/later work. Replaying unchanged provider evidence may update its local mapping/revision binding after an explicit review without inventing a new provider publication time; changed evidence still requires a newer observation.
