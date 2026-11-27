# Approved project decisions

The user approved the architecture and Phase 1 roadmap on 23 November 2026 and instructed work to start with Milestone 1.1. This authorizes work within Phase 1. Each later phase and any major change in scope requires separate approval.

## Deployment and development

- Production: Ubuntu Server 26.04 LTS on an HP ProLiant Gen8 with two CPUs and 128 GB RAM. Exact model, CPUs, storage controller, disks, filesystem, network, and GPU await server access.
- Use is private and limited to the household.
- Development: Windows PC and a dedicated Ubuntu 26.04 WSL 2 distribution. Do not use Docker Desktop's internal distribution for project work.
- Native services managed by systemd; no Docker or Docker Compose.
- LAN-only clients and administration. Telegram later uses outbound polling; no public application listener or port forwarding.
- WSL validates Linux user-space dependencies and development behaviour. It cannot establish production disk/controller compatibility, physical reboot recovery, firmware support, LAN topology, or performance on the Gen8.

## Core architecture

Use Python, FastAPI, Pydantic, PostgreSQL, SQLAlchemy, Alembic, HTTPX, libtorrent, FFprobe, and FFmpeg. Validate versions on the chosen Ubuntu release before pinning application dependencies. Use durable PostgreSQL jobs initially, with separate API, general worker, and torrent worker processes sharing one modular codebase.

Core matching, DUB rules, download orchestration, tracking, storage, and recovery belong to this application. External libraries supply protocol and media primitives. Gemini remains optional and cannot establish media identity or authorize changes by itself.

Media files are shared where they satisfy the relevant preferences. Accounts, profile authorization, watchlists, preferences, and viewing progress remain separate. Russian subtitle tracks never satisfy a Russian voice requirement. Displayed anime synopses must be English and retain source provenance.

## Torrent completion policy

The user instructed: "delete torrents once downloaded". Apply the following policy to application-managed transfers:

1. When all requested files finish downloading, pause the torrent immediately and exclude it from automatic restart or seeding. Do not schedule post-completion seeding. Engine event latency is not a guarantee of zero additional bytes.
2. Verify the requested files and import them safely. Record the no-seeding completion state durably so a restart cannot resume uploading while verification or import is pending.
3. After successful import, remove the torrent task from libtorrent **without its delete-files flag**. Remove only application-owned `.torrent` and resume-state files after checking their paths and ownership.
4. Preserve the imported media, subtitles, file hashes, non-secret source identity, and audit history. Do not expose tracker passkeys or signed URLs in history.
5. If verification or import fails, keep the transfer paused and retain recovery information. Report the failure rather than deleting the only recoverable copy.
6. Uploading may occur during an active BitTorrent download. Sources requiring post-download seeding are incompatible with this policy and must not be selected automatically.
7. For a partial season torrent, completion means the approved selected files are complete. Never delete unselected or unrelated files owned by the user.

This policy supersedes the earlier proposal to decide a post-completion seeding ratio. It does not authorize deletion of library media.

## Provider boundaries

Published API access is distinct from permission to reuse metadata or acquire content. Live acquisition remains disabled until the intended use and source are permitted. No bypass of authentication, DRM, or access controls is allowed.

On 24 November 2026 the user authorized Milestone 1.8, connection of a real anime source and an app-managed Russian-DUB download test, delegating the choice of an available first episode. The reviewed AniLiberty integration and its integrity contract are documented in [aniliberty.md](aniliberty.md). For explicitly opted-in torrent probing, verified v1 pieces may establish transport integrity before the worker derives the library SHA-256. This scoped extension replaces the pre-known-file-SHA requirement for that mode only; HTTP execution retains it. Unknown stream properties must be checked before import and never fabricated.

The user subsequently chose to leave TMDB disabled rather than require a credential for this test. TMDB access is not a prerequisite for the approved anime download.

Use generated test media for deterministic transport and storage checks. Generated tone tracks labelled with language tags test metadata handling only; they are not evidence of actual Russian or English speech.

Jikan's discontinued public API is excluded. AniList remains conditional because its terms restrict competing list/tracker services. Kitsu remains an unenabled anime metadata candidate; TMDB is disabled by the user's subsequent instruction. AniLiberty is the first implemented named release adapter, with the bounded live acceptance and remaining coverage limits recorded in [the Milestone 1.8 report](milestone-1-8.md).

Milestone 1.8 DUB upgrades preserve every completed library version. Upgrade suggestions are profile-local; automatic replacement acquisition requires a separate policy opt-in and the existing automatic watch grant. Delayed fallbacks use the app's first observed availability, not an untrusted publisher timestamp. No household automatic upgrade was enabled by the live test.

Milestone 1.9 operations retain immediate/unlimited household downloads unless the operator configures windows or caps. Metadata backups are scheduled locally for 03:15 Europe/London with up to five minutes of jitter, exclude media, and do not automatically prune prior bundles. Restores target a separate empty database and disable automatic work pending review. Library scans do not delete or silently adopt files. Compatible code rollback requires an exact schema match; physical-server and off-host/media-backup acceptance remain open.

On 25 November 2026 the user approved Phase 2, beginning with the Telegram foundation, with the instruction that Telegram and Gemini connections must not be hard-coded and will be configured by the user once the app is ready. Both integrations remain optional and disabled by default. Connection URLs, personal credentials, account links and Gemini model selection come from operator configuration, never source constants. Development uses local simulated services; no real bot, external message or Gemini request is authorized for this milestone. Phase 3 and later remain unapproved.

The user's subsequent go-ahead authorized Milestone 2.2 interactive acquisition. Search results do not authorize identity or acquisition: unknown provider records still require explicit operator mappings. New chat watches notify only, and changing a monitoring mode preserves disabled state. Download confirmation/enqueue is atomic and repeated interactive requests preserve existing episode transfers. Acceptance uses generated local media and a simulated Bot API; live AniLiberty metadata search does not queue a new household download. The optional connection settings remain untouched.

The user's continuation authorizes Milestone 2.3 within Phase 2. Gemini may propose bounded searches, navigation and a currently eligible release for an explicitly supplied episode. It cannot create identities, permissions, plans or transfers. The application validates a strict structured response, constructs the next command, and preserves separate user selection/review/confirmation. Only explicit assistant requests send bounded text and minimal context; durable receipts, request limits, deadlines and restore quarantine prevent silent replay. No raw model bodies or completed chat prompts are retained in assistant receipts. The user will choose the endpoint, model and credentials later; both household integrations remain disabled and unconfigured. See the [assistant guide](assistant.md).

On 26 November 2026 the user authorized the next step: Milestone 2.4 consolidated acceptance, operational instructions and a review of remaining Phase 2 scope. The [coverage review](phase-2-coverage.md) keeps missing chat functions, broader assistant intents and provider/metadata work explicit. The [combined acceptance](phase-2-acceptance.md) uses isolated local services and generated media; it does not authorize a real external connection. Phase 2 completion and Phase 3 approval remain separate from acceptance of the currently implemented subset.

The user's subsequent continuation authorizes Milestone 2.5 everyday chat tools, with an explicit instruction to keep work local until they authorize Git updates. No commits, pushes, merges or GitHub/PR updates are made. Cancellation and watch changes now require a separate durable two-minute approval; new watches remain notify-only and existing grants are preserved and displayed. Health/storage and timestamped episode snapshots reveal only authorized information; synopsis text remains reviewed English with explicit spoiler reveal. Restore invalidates every chat approval. Summary navigation extends Gemini's strict proposal contract without adding private context or execution authority. See [chat tools](chat-tools.md) and the [milestone report](milestone-2-5.md).

On 26 November the user requested first-episode-onward multi-episode downloads and approved implementation after research and codebase review. Milestone 2.6 now delivers the backend prerequisite; guided chat selection moves to Milestone 2.7. Persist reviewed numeric order, keep database lock order separate, and admit one unfinished episode per profile/title, releasing the next only after verified import. Pause/failure/cancellation holds the sequence; gaps and skips require explicit user choices. Share overlapping transfers and reject conflicting order/running reorders atomically. Preserve legacy receipts and quarantine restored sequences. Existing global concurrency, bandwidth, DUB, source and torrent cleanup contracts remain in force. See the [sequence guide](sequential-downloads.md). No Git updates or live optional connections are authorized.

The user explicitly approved Milestone 2.7 guided selection and chat batch requests while again requiring local-only work without GitHub pushes. Application 0.14.0 uses private expiring inline menus, bounded saved episode selections, eligible release/DUB choices and paginated ordered review. Gaps require resolution or explicit skips; confirmation/enqueue and its consumed menu result commit atomically. Current ownership, policy, identity and source checks remain authoritative. Menus are invalidated on restore; uncertain outgoing sends are not replayed. The household integrations remain disabled/unconfigured and no new household media is queued. See the [guided chat guide](guided-chat.md).

## 26 November 2026 — Pre-UI completion scope

The user authorized all remaining pre-UI work, with UI following its completion, and explicitly chose to leave movie/TV acquisition unconfigured. Milestone 2.8 (0.15.0 / `0017_transfer_notices`) completes the planned development checklist: guided policies/watch grants, progress/history/notices, source/metadata review, evidence-based discovery/schedules and broader validated assistant navigation. TVmaze provides opt-in credential-free series/anime metadata; it does not supply downloads or movie coverage. Public contract smoke was isolated and read-only; household configuration remains unchanged. Telegram/Gemini and TMDB remain disabled, with no live model/messages or additional media authorized. See [evidence and bounds](milestone-2-8.md) and the [coverage review](phase-2-coverage.md). All changes remain local and uncommitted. Physical deployment/off-host backups, extra providers and previously documented maintenance backlog are not represented as completed by this development pass.


## 26 November 2026 — Website implementation and Git publication

The user approved implementing the reviewed website and pushing all project work. This supersedes earlier local-only/design-only restrictions. Application 0.16.0/schema `0018_web_client` serves a React/shadcn website from the native Python package, with the approved Default palette only. Anime uses a unified catalogue and independent Downloaded/Watched state; title pages use a player with episode menus rather than episode cards. Cookie authentication, per-profile retained progress, same-origin writes and authenticated original-byte media streaming are added. MP4/WebM direct play is implemented; MKV/multiple-track conversion and native clients remain explicit later work. Private operator settings/backup operations remain native configuration/CLI. Optional connections and movie/TV acquisition stay unconfigured. See [the website guide](web-client.md) for implemented pages, security contracts and coverage limits.

## 27 November 2026 — Browser playback continuation

The user authorized continuing the project plan after the proposed playback milestone. Application 0.17.0/schema `0019_playback_preparation` adds a private, bounded worker cache for MKV playback copies, exact verified audio selection, optional AAC audio conversion, WebVTT text subtitles and browser preparation/retry states. Video remains stream-copied; originals, DUB evidence and existing progress/security boundaries remain authoritative. No new household acquisition is authorized. The existing episode may be used for playback acceptance. Catalogue polish, library management, household HTTPS/LAN setup and unavailable physical-server acceptance remain subsequent work. See [playback contracts](playback.md) and [evidence](milestone-3-2.md).

## 27 November 2026 — Unified search correction

The user reiterated that finding anime must use one search, with Downloaded labels for titles already in the library. Application 0.17.1 removes the separate provider-search step and combines current canonical matches and transient AniLiberty results before sorting and paging. Current confirmed source-ID mappings establish deduplication; text similarity does not establish ownership or identity. Watched history remains independent of downloaded files. Search preserves source permission/pacing and acquisition review, and does not download anything. See [the web guide](web-client.md#unified-search) and [verification](unified-search.md).

## 27 November 2026 — Additional anime providers and grouped search

The user explicitly authorized AniDUB, AniStar and Animevost adapters, one anime entry with seasons, an episode picker and a provider choice before download. Optional Gemini free-tier grouping must fall back to title matching; unrelated titles, movies and specials stay separate. The user has no Gemini key yet, so household Gemini remains disabled/unconfigured. This supersedes the earlier deferral of these named providers and authorizes the scoped public-metadata grouping integration once the user configures it.

Application 0.18.0/schema `0020_search_grouping` records read-only grouping receipts separately from assistant navigation. Local identities and current profile status remain authoritative; model/fuzzy grouping never creates mappings or acquisition permission. First-use publisher/episode/file review is explicit and the existing download confirmation remains separate. Animevost adds an opt-in, single-file HTTPS transport verified against every approved v1 torrent piece before computed SHA-256, media checks and the existing import journal. Unknown video properties may be deferred under the existing explicit probe policy, but actual video must satisfy the saved policy before import. Live implementation acceptance reads publisher metadata only; generated fixtures cover transfers. See `docs/anime-providers.md` and `docs/milestone-3-3.md`.


## 27 November 2026 - Editable private Gemini connection

The user supplied a Gemini credential and requested billing stay disabled and API settings remain editable in Settings. This supersedes the credential-unconfigured deferral for private setup only. Application 0.18.1 adds an admin-only key/endpoint/model and budget editor, with private atomic runtime storage and no network request on save. The API cannot administer or verify Google billing. Household generation remains disabled until the administrator confirms the Google project's billing is disabled and its selected model has a free tier. Title matching remains active. No live model request, Telegram connection or new media acquisition was performed. See [the runtime configuration contract](gemini-settings.md).
