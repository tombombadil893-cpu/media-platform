# Grouped anime search and optional publisher adapters

The user approved AniDUB, AniStar and Animevost acquisition adapters and a single search result per matching anime, with seasons, episodes and an explicit provider choice. Application 0.18.0/schema `0020_search_grouping` implements this extension. AniLiberty's reviewed feed adapter remains supported.

Search is read-only. It combines current library matches and bounded publisher metadata, groups before filtering/pagination, and preserves current profile Downloaded/Watched state. Group cards open season and episode menus, then show each provider's reported availability. Current library titles retain the existing player page. Anime movies, OVA, ONA and specials remain distinct from TV seasons. Ordinary global search also retains movie/TV catalogue matches.

## Matching and Gemini

The ordinary path normalizes complete title aliases and removes explicit season/cour markers only, including written English/Russian ordinal seasons. It preserves subtitles, meaningful brackets and ordinary title numbers, separates known remakes, rejects conflicting manual mappings and checks every member against every other member to avoid transitive alias chains. Unknown formats remain separate. An unnumbered main release is displayed as such; filename episode numbers are hints that require explicit file review. Numeric episode-count annotations such as `[10 из 10 + OVA]` do not change a TV release into a standalone OVA. A consensus main title avoids a single inconsistent publisher headline naming the whole group.

Gemini is optional, off by default, and currently unconfigured because the user has no API key. After configuration it receives only public title aliases, format/year and season/cour hints, with temporary opaque references. It receives no media URLs, query text, profile IDs, library/watch history or synopsis. Its strict response can only partition supplied references, and local compatibility checks still apply. It cannot change identities, source permissions, policies, plans or downloads. Ambiguous translations without a shared complete alias remain separate rather than being silently treated as the same work.

Configuration uses the existing private `[gemini]` connection, with no default endpoint, model or key:

```toml
[gemini]
enabled = false
search_grouping = false
free_project_confirmed = false
requests_per_hour = 20
requests_per_day = 50
min_interval_seconds = 10
# Configure base_url, model and a private credential_file explicitly later.
```

Enabling grouping requires `enabled`, `search_grouping`, `free_project_confirmed`, endpoint, model and credential file. `free_project_confirmed` records the operator's confirmation that the Google project has billing disabled and the chosen model has a free tier. Google does not expose a request-level “free only” switch; the application cannot independently verify project billing. There is no paid model/project fallback or automatic retry. Google limits are project/model dependent; use the limits shown in AI Studio, not a fixed quota copied into code. The application's additional global rolling 24-hour budget is deliberately conservative.

Grouping requests reserve a durable `AssistantTurn` with purpose `search_grouping` under the shared `AssistantControl` lock. These receipts are inaccessible through assistant navigation APIs. Cached successes, uncertain attempts and failures cannot silently produce repeated calls for the same metadata/session. Missing configuration, quota/cooldown, HTTP 429, network failure, invalid output or restore quarantine immediately preserve ordinary title matching. Restore invalidates model receipts and suspends the connection as before.

Primary references: [Google rate limits](https://ai.google.dev/gemini-api/docs/rate-limits), [pricing](https://ai.google.dev/gemini-api/docs/pricing), [structured output](https://ai.google.dev/gemini-api/docs/structured-output).

## Provider interfaces and bounds

| Adapter | Verified public interface | Acquisition path |
|---|---|---|
| AniDUB | Same-origin DLE search, release pages, explicit voice-performer fields and `/engine/download.php?id=…` | Reviewed v1 torrent file; only configured trackers. A pack's inspected filenames supply episode hints, never automatic catalogue mappings. |
| AniStar | Same-origin DLE search and `news_header` release cards; Windows-1251 HTML; explicit Russian-voice and per-episode torrent anchors | Reviewed v1 torrent file from `/engine/gettorrent.php?id=…`. Public HTTP tracker origins require the existing explicit HTTP-tracker opt-in. |
| Animevost | Same-origin search, publisher `GetInfo` JSON, bounded literal episode map, `frame5.php` and same-origin torrent metadata | Single-file HTTPS mirror explicitly published by the player; all v1 piece hashes checked before computed SHA-256 and media verification. WSS trackers are not used. |

Primary sites: [AniDUB](https://tr.anidub.com/), [AniStar](https://anistar.org/), [Animevost](https://animevost.org/). AniStar initially returned blocked responses in research; the implemented bounded transport subsequently verified its live search and torrent metadata. A future block remains a partial-provider failure, never an authorization to bypass access controls.

Adapters are isolated child processes with parent-death termination, bounded response bodies/output/deadlines, shared provider OS locks and database pacing/backoff. Multi-request previews pace their requests. JSON/HTML are data; scripts are never executed. Only declared UTF-8/Windows-1251 pages are decoded. Links must remain on the reviewed provider origin; mirrors are not followed implicitly. DNS pinning, explicit origins, TLS verification and redirect rejection remain in force.

Search caches at most 64 login/profile queries for 60 seconds. Group navigation retains at most 128 login/profile snapshots for 15 minutes. Provider previews retain at most 128 bounded metadata responses for 45 seconds. Search returns at most 20 matches per added provider (10 from the existing AniLiberty search) and signals truncation. AniDUB episode enumeration inspects at most eight packs/1,000 hints; AniStar retains at most 1,000 download anchors. Episode pages disclose truncated listings and offer an explicit availability refresh; provider pacing still applies. Provider availability is a timestamped snapshot, not proof of completed media or permission. Existing canonical observation limits remain 200 explicitly reviewed source episodes per record.

Enable only the reviewed names in the root configuration:

```toml
anime_sites = ["anidub", "anistar", "animevost"]
```

The metadata origins are `https://tr.anidub.com`, `https://anistar.org`, `https://animevost.org` and `https://api.animevost.org`; add them to `provider_origins`. Reviewed acquisition origins include AniDUB's `https://xbt.anidub.com:443` and AniStar's `http://t.anistar.org:2710` in `torrent_tracker_origins`. AniStar's HTTP tracker additionally needs `torrent_allow_http_trackers = true`. Animevost's selected mirror uses `https://res.trn.su` in `download_origins` and `torrent_https_seed_enabled = true`. These are capability settings, not source acquisition permission. No arbitrary/public tracker list, implicit native webseed, DHT/PEX/LSD or mirror discovery is enabled.

## Exact selection and download review

An administrator who owns the profile reviews the selected publisher's episode, exact torrent file, canonical title/season, permission basis and Russian-voice attestation. Existing confirmed/rejected/stale mappings are preserved; conflicts require the existing manual catalogue review. Provider attestations do not claim independent speech recognition. Preferred-only DUB policy still requires a reviewed canonical DUB group; it does not fall back to another provider.

The source review stores a ten-minute actor/login/profile-bound `MetadataSnapshot`. Private metainfo and signed mirror URLs remain in a bounded 64-entry in-memory review cache until confirmation; restart/eviction requires a fresh review. They never enter SQL, API responses, plans, logs or Git. Confirmation atomically records the reviewed mappings/permission/candidate and creates the private resource file. It does not enqueue a transfer. The existing separate plan review, session-bound challenge, confirmation and idempotent enqueue follow. A repeated source confirmation returns the original result.

Confirmation records a bounded published episode index as source observations, without mapping or approving its other episodes. Selecting the next already-listed episode therefore preserves earlier candidate dependencies. AniStar uses its published per-torrent episode anchor as the source episode identifier; the chosen file remains separately bound in the release. AniDUB indexes the inspected pack. Adding another pack or genuinely changed publisher evidence still follows the existing source-version checks; the 200-observation bound never evicts prior observations or rewrites accepted plan receipts.

Unknown resolution/video codec remain unknown in deferred torrent candidates. The existing explicit `allow_deferred_probe` opt-in is required; actual decoded video must satisfy the saved resolution/codec/HDR policy before import. Voice evidence, exact byte size and v1 metainfo are still mandatory. No pretrusted SHA-256 or stream index is invented.

## HTTPS piece transport

`torrent_seed.py` supports one selected file only, using an explicit private HTTPS seed rather than a native webseed. It retains the torrent protocol's policy/permission/admission checks. It makes no peer connections or uploads. The standard pinned HTTP transport rejects redirects, wrong lengths/encoding and changed resume validators. Every received piece is SHA-1 checked against the exact approved v1 metainfo before being retained. Recovery rechecks existing pieces, truncates incomplete/corrupt tails and resumes only with a strong validator; a full piece-verified file is hashed offline.

After all pieces, SHA-256, fsync and the existing durable `TorrentTask.network_complete` receipt precede media probing/decoding and non-overwriting publication. Completed recovery remains offline; verification failure retains owned recovery files. The existing import journal commits library state before owned torrent metadata/staging cleanup. The sequential episode queue, schedule/bandwidth controls, cancellation, capacity reservations and profile/session boundaries remain authoritative.

Verification uses generated media and local simulated HTTP/model services. Live publisher validation reads metadata/torrent metainfo only; no new household episode or Gemini request is authorized by the implementation acceptance. Physical-server acceptance remains deferred.

## Persistent strategy UI (0.19.0)

The [anime details flow](anime-library.md) replaces the manual per-file form for explicitly reviewed provider/title strategies. Full Series, From Episode and future-only Watch persist their scope and use isolated discovery to select only unambiguous episode files. The legacy review endpoints remain compatible. Existing disabled source permissions, manual identity decisions, policy restrictions, private transport resources and verification/import checks still apply. Read [Milestone 3.4](milestone-3-4.md) for current acceptance evidence.
