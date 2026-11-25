# AniLiberty adapter and live test

The optional `aniliberty_v1` adapter uses the [official v1 API](https://api.anilibria.app/api/docs/v1/) at `https://api.anilibria.app/api/v1`. It polls a specifically reviewed release/episode/torrent file through the existing isolated provider worker. It does not scrape pages, infer identity from filenames, follow mirrors, or start acquisition while configuring a feed.

Milestone 2.2 adds separate read-only [title discovery](interactive-acquisition.md), using the official quick-search API and the same origin/permission, provider lock and pacing boundaries. New matches still require explicit operator title/episode/torrent-file review before they can become acquisition candidates.

## Source review

On 24 November 2026, the user authorized connecting a real anime provider for private household use and delegated the choice of an available first episode. The [publisher website](https://aniliberty.top/) describes Russian voicing and household introductory viewing; its [rules](https://aniliberty.top/rules) and documented torrent download API were reviewed. No mandatory post-completion seeding requirement was found. This records the publisher's stated use and the user's instruction; it is not a claim that an API response independently establishes third-party rights.

The adapter requires both geographic and copyright block flags to be explicitly false, voice credits, a matching release and episode identity, and exact reviewed metainfo info hash, file index, filename and byte size. Missing/changed evidence fails closed. Provider failures are surfaced in feed health; an unhealthy/disabled/expired AniLiberty feed blocks execution. Only the official API origin is supported. Acquisition permission, publisher voice trust, profile policy, identity mappings and explicit plan execution remain separate.

## Verification contract

AniLiberty does not publish the selected file's SHA-256 or exact stream layout. `verification_mode: torrent_probe` therefore uses BitTorrent v1 metainfo integrity, with an explicit `allow_deferred_probe: true` profile rule. Plans display pending integrity, audio binding, codec and decode checks. No SHA-256, HDR value or stream index is invented.

The native engine verifies pieces, pauses and flushes at selected-file completion. The worker then computes SHA-256, stores it atomically with the stopped state, probes the file and fully decodes it before import. Subsequent completed-file recovery hashes offline and cannot restart the swarm. A crash before the durable hash receipt requires an offline native piece check before networking can activate. The report identifies SHA-256 as computed after torrent verification, rather than a publisher-supplied checksum.

An unspecified stream index is resolved when the downloaded file contains exactly one audio stream, or exactly one language-tagged stream matching the trusted publisher voice attestation. Its codec must satisfy the saved policy; a conflicting language tag is rejected. Publisher Russian-voice attestation establishes the source claim; tags and generated tones do not independently establish Russian speech. Multiple matching Russian streams remain ambiguous and are rejected. Unknown HDR is allowed only when the profile explicitly permits either SDR or HDR. Strict SDR/HDR policies remain strict.

Successful import removes the native torrent handle without deleting media and cleans owned torrent/resume/staging data. Failed verification retains paused recovery data. Public TCP peers are opt-in. DHT, PEX, LSD, web seeds, UDP trackers and public incoming listeners remain disabled.

The native worker's systemd address-family list includes `AF_NETLINK` for local interface/route discovery. Without it, libtorrent emits a fatal session error and does not initialize networking. This grants no network administration capability. The app reports `torrent_network_initialization_failed` instead of silently waiting, and the API service retains its narrower address-family list.

## Configuration

Default settings enable no provider or swarm. The reviewed live test requires:

```toml
provider_origins = ["https://api.anilibria.app"]
torrent_enabled = true
torrent_allow_public_peers = true
torrent_tracker_origins = ["http://tr.libria.fun:2710"]
torrent_allow_http_trackers = true
```

The plaintext exception applies only to explicitly allowlisted tracker origins. Ordinary HTTP downloads and provider metadata retain their existing HTTPS requirement. The metainfo's `.local` retracker is not enabled. Tracker responses cannot introduce private/LAN peers. The adapter supports bounded chunked JSON/torrent responses, paced requests and existing provider cooldown/backoff. It does not claim a published provider quota.

Configure an authenticated `PUT /api/v1/tracking/feeds` with `adapter: aniliberty_v1`, an official release endpoint, current permission/trust records and `anime_selection` containing `release_id`, `torrent_id`, `episode_id`, `ordinal`, `info_hash`, `file_index`, `file_name`, `size_bytes`. The normal catalogue mapping, plan challenge/confirmation and execution APIs then apply. `manifest_v1` remains supported.

The operator helper `tools/aniliberty_live_test.py` records the chosen real title, obtains live observations, applies the reviewed mappings and asks the API to queue a download. It never fetches episode bytes itself. Credentials and detailed receipts are mode 0600 beneath `/var/lib/media-platform/live-test`, outside the Windows repository. The app downloads into enrolled Linux storage, not the source tree.

## Scope

This is the first named acquisition adapter. It supports a reviewed MKV torrent selection, not unrestricted catalogue crawling or automatic filename matching. The user chose to leave TMDB disabled on 24 November 2026; no credential is required for this test. English synopsis publication still requires the existing review flow. The [DUB guide](dub-upgrades.md) covers completed priority/upgrade rules; the [milestone report](milestone-1-8.md) records acceptance and metadata deferrals.

The live app-managed test imported **How to Keep a Mummy, season 1 episode 1**: 295,290,777 bytes, 720p H.264 SDR, 24m30s. The actual container has Russian AAC at index 1 and Japanese AAC at index 2. The app selected index 1 using the publisher's Russian voice attestation and the unique matching language stream, fully decoded the file, and removed owned torrent/resume/staging data after import. This is not speech recognition. Evidence is in [the live receipt](evidence/aniliberty-live-download.json).

Already-completed torrent bytes may serve a later authorized profile request without rejoining the swarm, provided the metainfo identity, file index and size match and hashing/media verification satisfy that profile's plan. Failed or incomplete receipts cannot establish reusable bytes.
