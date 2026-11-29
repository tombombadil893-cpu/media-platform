# Anime details and download strategies

Application 0.19.0 / schema `0021_anime_strategies` implements the user's 30 November redesign. Grouped search opens an artwork-led details page. Saved strategies have a permanent `/anime/series/:id` route and appear in Watchlist. Existing local-library titles retain their player routes.

## User flow

Choose one provider, then **Download Full Series**, **Download From Episode**, or **Watch**. A compact review shows the scope before confirmation. Full Series includes the listed backlog and future releases. From Episode includes the chosen season/cour/episode and subsequent episodes. Watch captures the current per-season/cour high-water mark and excludes that backlog, including later-mapped older episodes. One-episode requests are also available.

The Acquisition Permission text field and per-file enrollment form are absent from this page. Confirming a strategy is the administrator's explicit provider/title-scoped instruction to inspect and acquire unambiguous episodes. The saved title policy enables automatic acquisition for full/from/watch; existing audio, DUB, quality and protocol requirements are preserved. A single-episode request does not enable automatic policy. Existing disabled provider permissions cannot be revived by a strategy.

Episode rows show available metadata, current transfer state and byte progress. Cancellation and skipping commit atomically against the current strategy and transfer versions. Stop monitoring preserves existing transfers and library media. Individual downloads remain possible while monitoring is stopped. Changing or restarting a strategy requires a fresh review. Cancelled, paused or failed predecessors hold later episodes unless explicitly skipped; they are never silently recreated.

## Persistence and execution

`AnimeStrategy` stores the owner/profile/title, selected sources, mode/cutoff, episode observations, explicit requests/skips and reconciliation state. The worker schedules durable `anime.reconcile` jobs. Network discovery runs outside database transactions through the existing isolated provider child. Listing refreshes are normally five minutes apart; transfer progress is reconciled more frequently. One unfinished included episode is admitted at a time, and its successor waits for verified import. Existing transfers for the same profile/episode are reused.

Review receipts are session/profile-bound, expiring and single-use. Confirmation checks source and mapping revisions and reuses a profile/title strategy. Worker effects recheck current owner/admin/profile authority, strategy version, source policy, current mappings and queue lease. Network results cannot authorize effects after stop/reassignment. Current source manual decisions remain authoritative. Exact file selection requires an unambiguous authoritative episode binding; inferred search grouping never confirms identity by itself.

Execution reuses Planning, Downloads, Torrents and the existing verification/import journal. Private torrent resources are allocated only after policy eligibility. Signed URLs and metainfo remain in private resource files. Native pieces, computed hashes, media decoding, audio selection and the no-seeding cleanup contract are unchanged. Download schedules, storage admission and global limits still apply.

AniLiberty direct inspections save an `AnimeReleaseReview` bound to the exact candidate fingerprint. This supplies publisher-inspection evidence where no per-title feed exists. An existing disabled, unhealthy or expired feed remains a hard block even when that receipt exists. The receipt does not replace ownership, acquisition permission, policy or identity checks.

## Metadata and bounds

Artwork uses the existing private proxy; a decorative blurred cover supplies the backdrop when no separate backdrop exists. Aliases/year and available public genres/rating/status/count are displayed. Current confirmed metadata supplies schedules and next release dates. Synopsis remains reviewed English, spoiler-hidden until explicitly revealed. Missing values remain unknown; the UI does not invent episode titles, ratings, dates, completion or translations. Provider completion is required to automatically finish a full-series strategy.

One strategy supports up to eight selected releases, 200 observed episode entries per release and 1,000 combined episode keys. Partial, overlapping or oversized listings stop with an explicit error before confirmation. Ambiguous files, incompatible saved policies, disabled sources and unavailable providers surface a waiting state. A release not represented by the saved provider sources requires a revised review; unrelated future seasons are not discovered or added by fuzzy matching. The implementation does not automatically substitute another torrent edition when the selected publication cannot resolve the episode.

## Restore and acceptance

Backup preserves strategy history. Restore disables strategies, clears pending individual requests and records `restore_review_required`; fresh review is required before new work. Existing media is never deleted. Populated schema downgrade is refused.

Acceptance uses generated media, a local fault server, simulated provider responses and a disposable PostgreSQL cluster on MediaPlatform-Dev. Tests cover sequential verified imports, a newly appearing episode, cutoff behavior, duplicate prevention, cancel/skip, concurrent stop, ownership, saved-policy restrictions, all four provider selection paths, restored quarantine and unchanged native AniLiberty checks. This is not live-provider acquisition or physical-server acceptance.
