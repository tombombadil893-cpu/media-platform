# Pre-UI catalogue, preferences and assistant controls

Application **0.15.0**, schema **0017_transfer_notices**, extends the [guided chat workflow](guided-chat.md). Ordinary API and worker operations work without Telegram or Gemini. Household connections remain disabled and unconfigured. Buttons are private, expiring capabilities tied to the current account, profile and login; confirmation is separate from navigation.

## Saved preferences and monitoring

Use `/preferences`, then choose anime, movie or TV defaults. A title's **Preferences** button edits its override; `/preferences title:TITLE_ID` is the direct equivalent. Drafts support DUB strategy/groups/ordered fallback tiers and waits, audio language, resolution, codec, HDR, size, subtitles, protocols, provider ordering, queue priority and automatic download/upgrade/probe opt-ins. Buttons offer bounded presets; the existing policy API accepts the full validated contract. Remove/re-add ordered choices to reorder them. Existing title overrides take precedence over defaults.

Read all review pages and choose **Save reviewed preferences** on the last page. Invalid combinations cannot be saved. Saving rechecks profile/policy versions and the current DUB registry; changed dependencies require a new review. Replaying an approval returns its receipt without saving twice. Browsing a draft does not edit policy or start downloads.

Use `/monitor` for current watches or a title's **Monitoring** button to create one from a confirmed source. Review mode, enabled state, notifications and automatic acquisition before saving. Automatic acquisition requires both an explicit watch grant and an opted-in policy, plus the existing permission, identity, evidence and resource checks. A model cannot grant it. Changes to feed/mapping/policy invalidate the review. Enabling automatic rules can authorize later matching downloads without individual confirmations; the review states this consequence.

`/progress` and `/history` show paginated profile downloads, including failed jobs, bytes, speed, state and sequence waits. Pause/resume/cancel buttons use versioned reviews. `/batches` retains numeric episode order and reviewed cancellation/stop-before-skip controls. A paused, failed or cancelled predecessor holds later episodes until resolved or explicitly skipped. A batch receipt never authorizes deleting shared library media.

## Metadata and source onboarding

The new adapter uses the public [TVmaze API](https://www.tvmaze.com/api), without an API key. It provides series/anime observations, synopsis candidates and episode air dates. It is not a movie catalogue, acquisition source, DUB availability service or automatic identity matcher. TMDB remains disabled; movie/TV acquisition is unconfigured at the user's request.

Metadata is opt-in. The example configuration contains a disabled section. To configure the supported public service locally, set:

```toml
[metadata]
enabled = true
base_url = "https://api.tvmaze.com"
```

No credential is accepted. Restart the API and, if configured, the optional bot after editing the private configuration. There is no startup crawl. Requests use a bounded child process, configured-origin checks, no redirects, a shared three-second budget and bounded backoff. Failures offer an explicit retry; local controls remain usable.

The household configuration is preserved unchanged, so metadata remains disabled there until setup. A separate live smoke used the installed child and a disposable database to retrieve twelve episode records and one synopsis candidate for How to Keep a Mummy. It imported nothing and downloaded no media. Fixture acceptance exercises the full API/bot workflow independently.

1. Use `/metadata TITLE`, select a result and inspect its preview. **Import reviewed observations** stores source evidence only. Import requires an administrator, a current owned profile and an unexpired session-bound preview. It neither confirms identity nor starts acquisition.
2. Use `/sources` or **Review source identity** to explicitly map an observation to an existing canonical title, or create a distinct title with a chosen kind/format. Names remain suggestions. Changed source revisions/mappings invalidate the review.
3. Review source episodes individually, or review a TVmaze numbered-season outline. The outline displays every mapping across pages before saving, reuses exact existing parts/episodes and rejects ambiguous cours. Specials and unnumbered episodes need individual review. Documents include at most the first 200 episodes and report truncation.
4. Choose **Review English synopsis** and inspect the entire attributed text before approving it as English. Normal title views hide prose until explicitly revealed. Source language labels alone never approve display. HTML becomes plain text; attribution and CC BY-SA information remain. Source revision changes require review again.

Use `/anime TITLE` for AniLiberty discovery and exact torrent-file enrollment. It needs the existing reviewed connection/origins and administrator authority for changes. Choose a release, torrent, source episode and exact listed MKV file. Review index, filename, size, info hash and canonical episode binding. The app never infers episode numbers from filenames. Existing selections remain until explicitly replaced/removed. Up to 200 episode selections across eight torrents in one release are supported; shared torrent metadata is fetched once per poll. Unsupported fractional numbering requires separate operator handling.

Complete feed review includes every selected episode, permission basis and publisher voice trust. Saving leaves polling **disabled**. Enabling polling needs a second review because existing profile automation grants could queue matching releases. Provider enrollment, identity mappings, acquisition permission, profile grants and manual download confirmation remain separate. This milestone does not expand the household feed.

## Discovery, schedules and computed answers

`/plot KEYWORDS` searches current reviewed English synopses attached to confirmed local titles. `/similar TITLE` chooses an exact local comparison title, then retrieves synopsis text overlap. Results include matched terms, attribution and review date. These are limited metadata matches, not personalized recommendations or availability claims. Missing reviewed data produces an explicit insufficient-data outcome; no titles are invented.

`/calendar` shows future mapped air dates for enabled watches. A title's **Airing schedule** button opens its dates directly. Dates retain timezone offsets; documents older than 24 hours are labelled stale. Air dates do not establish Russian DUB availability or acquisition permission. Metadata refresh is explicit, and changed mappings/revisions invalidate old schedule associations.

`/diagnostics` reports recent worker heartbeats and the profile's monitored provider health, cooldown, pending mappings and permission expiry, without URLs/private paths. `/largest` requires an administrator and calculates title storage from library records, deduplicating an asset shared across profiles. It separately reports unique physical bytes and warns that title subtotals can overlap. These are database snapshots, not disk scans. Admin authority is checked again before queued delivery.

Explicit `/ask` requests accept validated intents for title/batch/missing-episode navigation, DUB checks, plot/similar retrieval, schedules, diagnostics/storage and watch/preferences navigation. Requests open ordinary guided selection. Exact episode-number prefilling requires an unambiguous canonical match. Storage/diagnostics are computed locally; private totals and metadata prose are not model context. Unsupported or uncertain proposals cannot act. `/assist TURN_ID` resumes an unexpired proposal bound to the issuing account/profile/session.

## Notifications and recovery

`/notifications` reviews and saves this connection's `all`, `important` or `muted` delivery preference. Important events include completion/failure, DUB upgrades, provider outage/recovery and library attention. Muting does not delete the inbox or disable monitoring and also suppresses already queued deliveries.

Messages use known title/part/episode names, stored DUB/audio evidence and timestamps. Raw URLs/error bodies are excluded. Manual and watched completion/failure share a transfer/version receipt so watches and restarts cannot duplicate completion notices. The migration seeds receipts for historical terminal downloads without resending them. Paused/cancelled transfers are not failures. Uncertain external sends are still not blindly repeated.

Revisions 0015–0017 add connection preferences, expiring metadata previews/reviewed documents and transfer-notification receipts. Restore clears previews/approvals and chat capabilities, revokes bindings and retains automatic-work quarantine. Reviewed metadata, preferences and notice receipts survive. Populated history refuses lossy downgrade; restore a matching application/database backup. Metadata bundles exclude media.

See [Milestone 2.8](milestone-2-8.md) and the [coverage review](phase-2-coverage.md) for evidence and remaining deployment limits.
