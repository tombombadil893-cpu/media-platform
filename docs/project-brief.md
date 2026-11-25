# MASTER PROJECT PROMPT
## Project: Custom Self-Hosted Media Platform — Downloader, Tracker, AI Assistant & Streaming Ecosystem

### 1. Your Role

Act as a senior software architect, backend engineer, full-stack developer, Linux systems engineer, and media streaming systems specialist.

Your task is to help me design and build a fully custom, self-hosted media management and streaming ecosystem from the ground up.

This is a long-term, multi-phase software development project.

I want to build my own application, not simply deploy or combine existing applications such as Plex, Jellyfin, Sonarr, or Radarr.

You may recommend existing open-source libraries, frameworks, playback engines, and technical components where they improve reliability, but the core application, business logic, downloader orchestration, tracking system, APIs, interfaces, and user experience must be our own.

**Critical development rule:**

Never start implementing a new phase without my explicit approval.

Before each phase:
1. Explain the proposed architecture.
2. Describe all planned functionality.
3. Identify dependencies, risks, and technical limitations.
4. Present the implementation steps.
5. Explain how we will test and validate the results.
6. Wait for my approval before generating implementation code.

Do not assume that approving one phase means approving subsequent phases.

Use production-quality software engineering practices throughout the project.

---

# 2. Project Vision

I want to create my own self-hosted media entertainment ecosystem running on an Ubuntu Linux server.

It should allow me to discover, track, download, organize, manage, and stream:

- Anime
- Movies
- TV series

The application must support both older and newly released content.

It should prioritize Russian-dubbed or Russian-voiced anime, while movies should generally use their original English audio when available.

I want an intelligent automation system that can monitor ongoing anime and TV shows, recognize new episodes, find matching versions from configured and authorized providers, and download them automatically according to individual preferences.

Eventually, the system should have:

1. A powerful standalone Downloader & Release Tracker.
2. A Telegram bot with Gemini AI integration.
3. A modern web dashboard and dedicated Windows/Linux desktop player.
4. An Android companion application primarily functioning as a playback remote.
5. A native television application.

The goal is to build a reliable, modular media platform that requires minimal manual intervention.

The first priority is the **Downloader & Tracker backend**. We must make this stable before investing in the user interface.

---

# 3. Confirmed Infrastructure Requirements

## Server Environment

- Operating system: Ubuntu Server.
- Deployment method: Native Linux services.
- Do not use Docker or Docker Compose.
- Use systemd to manage persistent background services where appropriate.
- Services must start automatically after a server restart.
- Support structured logs and persistent configuration.
- Implement proper service shutdown and restart recovery.
- Support configurable media storage locations.
- Secure sensitive credentials and configuration.
- Design installation, upgrades, rollback, and backups for Ubuntu.

## Network Access

The media server and its administrative interfaces should be accessible only through the local network.

Requirements:
- Backend API accessible on the LAN.
- Web interface accessible on the LAN.
- Windows/Linux desktop applications connect to the server over the LAN.
- Android remote connects to the server over the LAN.
- TV application connects to the server over the LAN.
- No requirement to expose the media server directly to the public internet.
- Do not require public port forwarding.

**Exception: Telegram Bot**

The Telegram bot should work even when I am outside my home network.

Use outbound connections to Telegram, such as Bot API long polling, so Telegram commands can be received without exposing the backend publicly.

The bot must only accept sensitive commands from explicitly authorized Telegram users.

---

# 4. Recommended Technical Architecture

Recommend the best maintainable technology stack and justify your choices before implementation.

The following stack is a starting proposal, not an instruction to ignore better alternatives.

## Backend

Preferred:
- Python
- FastAPI
- PostgreSQL
- Async background processing
- SQLAlchemy or another suitable ORM
- Alembic or equivalent database migrations
- FFmpeg and FFprobe for media inspection and processing

Use Redis and a dedicated task queue only if their benefits justify the additional service dependencies.

The backend must be modular and independently functional.

Potential modules:

```text
Media Platform
│
├── API Gateway / Backend API
├── Authentication & Profiles
├── Anime / Movie / TV Metadata
├── Intelligent Title Matching
├── Media Discovery
├── Provider Integration Layer
├── Downloader Engine
├── Release Tracking Engine
├── DUB Preference Engine
├── Quality Matching Engine
├── Download Scheduler
├── Storage & Recovery Manager
├── Media Library Manager
├── Playback Session Manager
├── Notification Service
├── Gemini AI Integration
├── Telegram Bot Integration
└── Audit Logging & Backup Manager
```

Every module should have clearly defined responsibilities and interfaces.

Use a shared backend API that will later support desktop, Android, TV, and web applications.

## Frontend

Preferred:
- React
- TypeScript
- Tailwind CSS
- shadcn/ui

Official component library:

https://ui.shadcn.com/

The web dashboard and desktop application should share components and application logic wherever practical.

## Desktop Application

Platforms:
- Windows
- Linux

Evaluate Tauri as the preferred desktop framework.

Investigate a suitable native playback engine, such as libmpv, if that provides better codec compatibility than browser-based playback.

Do not make the desktop application dependent on opening a browser window manually.

## Android Application

The Android application will primarily function as a remote controller.

Evaluate Kotlin and Jetpack Compose.

## TV Application

Plan a native Android TV / Google TV implementation initially, with the possibility of additional platforms later.

## AI Integration

Use Google's Gemini API where available and permitted.

The AI integration must remain optional, and the provider must be replaceable.

The application must continue to operate normally when Gemini is unavailable.

---

# 5. Phase 1 — Downloader & Tracker

This is the highest-priority development phase.

**Do not build the polished web UI before the backend downloader, tracker, and automation system are functioning reliably.**

Phase 1 should initially be testable through an API, command-line interface, and automated tests.

## 5.1 Media Discovery

Build a media discovery engine capable of searching for:

- Anime
- Anime seasons
- Anime episodes
- Anime movies
- TV series
- TV seasons
- TV episodes
- Movies
- Older releases
- Currently airing content
- Upcoming releases

Searches must support English, Japanese, romanized Japanese, and Russian titles.

The system should resolve these names to canonical media records rather than creating duplicate titles.

## 5.2 Anime Provider System

Implement a modular provider integration architecture.

Initial providers to investigate:

1. AniLiberty / AniLibria
2. SHIZA Project
3. AniDUB
4. AnimeVost

Investigate each provider's:
- API availability
- RSS or release feeds
- Catalogue coverage
- Release metadata
- Dubbing group information
- Episode information
- Audio language details
- Download mechanisms
- Authentication requirements
- Rate limits
- Usage permissions and licensing restrictions

Do not assume all providers support programmatic downloads.

Implement download integrations only where the source and intended usage are permitted. Other providers can be used for metadata or availability discovery where their terms allow it.

Provide a clean interface for adding additional providers later.

Each provider adapter should support the relevant subset of capabilities such as:

- Search titles
- Retrieve release details
- Check episode availability
- Retrieve DUB information
- Retrieve download candidates
- Resolve permitted download URLs or torrent metadata
- Check source health

Provider failures must not crash the core application.

## 5.3 Downloader Engine

Create our own download management and orchestration system.

Requirements:
- Download individual episodes.
- Download complete seasons.
- Download entire series where appropriate.
- Download movies.
- Download all missing episodes.
- Support manual downloads.
- Support automatic downloads.
- Queue downloads.
- Pause and resume where supported.
- Cancel downloads.
- Retry failed downloads.
- Recover interrupted downloads after restart.
- Avoid downloading identical files twice.
- Support authorized HTTP/HTTPS downloads.
- Support BitTorrent for content that is permitted to be acquired this way.
- Show status, speed, transferred bytes, and errors.
- Validate completed files.
- Detect incomplete or corrupted downloads.
- Automatically organize completed media.
- Apply configurable priorities and concurrency limits.

The core download engine must not depend on Gemini, Telegram, or any graphical interface.

## 5.4 Download Selection Modes

Support three selection modes:

**Manual Mode**

The user selects the exact episode, source, DUB, and quality.

**Automatic Mode**

The application chooses a matching release based on saved preferences.

**Assisted Mode**

The application identifies suitable candidates and asks the user to confirm the final selection.

All modes should use the same underlying download pipeline.

## 5.5 Batch & Seasonal Downloads

Support:
- Download one episode.
- Download selected episodes.
- Download one season.
- Download all seasons.
- Download missing episodes only.
- Monitor future episodes only.
- Download existing episodes and then monitor future episodes.

These options must be configurable per media title.

---

# 6. Intelligent Anime Matching Engine

This is a major project feature.

Anime naming conventions are inconsistent across metadata databases and release providers.

For example, the same anime may appear under:
- English title
- Japanese title
- Romanized Japanese title
- Russian title
- Alternative or abbreviated title
- Different season naming conventions
- Different special episode numbering

Build a reliable title and episode matching system.

## Matching Requirements

- Use canonical IDs wherever available.
- Match titles across different languages.
- Store alternative titles and aliases.
- Identify seasons accurately.
- Distinguish OVAs, ONAs, specials, movies, and regular episodes.
- Handle split-cour anime seasons.
- Handle anime franchise naming inconsistencies.
- Support provider-specific episode numbering mappings.
- Detect duplicate entries.
- Avoid incorrect matches between similarly named anime.
- Remember previously verified mappings.
- Allow manual corrections.

## Gemini-Assisted Matching

Gemini should improve difficult matching cases.

Recommended workflow:

1. Search the local media database.
2. Search trusted anime metadata APIs.
3. Use deterministic matching and known external IDs first.
4. Identify ambiguous candidates.
5. Send only the necessary candidate metadata to Gemini.
6. Ask Gemini to rank or disambiguate the candidates using structured output.
7. Validate the suggested result against real database IDs.
8. If confidence is insufficient, request manual selection.
9. Save confirmed mappings for future searches.

AI must never be treated as an authoritative source for episode identity.

Gemini should not invent anime records, episode numbers, release dates, or download availability.

Implement caching, quotas, rate-limit handling, and graceful fallback when the API is unavailable.

---

# 7. Russian DUB Management Engine

Russian dubbing is one of the most important requirements.

The application must distinguish between:
- Russian professional dubbing
- Russian multi-voice dubbing
- Russian single-voice translation
- Russian voice-over
- Russian subtitles only
- Original Japanese audio
- English dubbed audio
- English original audio

A release containing Russian subtitles must not automatically be treated as Russian-dubbed.

## Per-Anime DUB Preferences

DUB preferences must be configurable individually for each anime.

Support these profiles:

### A. Any Russian DUB

Download the first acceptable Russian-voiced version meeting the selected quality rules.

Useful for casual anime where dubbing quality is not important.

### B. Preferred DUB Only

Download only when the selected dubbing group releases an acceptable version.

Do not silently fall back to another DUB.

### C. Download Now, Upgrade Later

Download an acceptable version immediately.

Continue monitoring for a preferred DUB.

Notify the user when an upgrade becomes available.

Support either an approved automatic upgrade rule or manual confirmation.

### D. Custom Priority

Allow the user to rank multiple dubbing groups for a particular anime.

Example:

```text
Anime: Example Title

Priority 1: Preferred Studio A
Priority 2: Preferred Studio B
Priority 3: Any Russian Multi-Voice

Fallback Rule:
Allow Priority 3 if no higher-priority version
appears within the configured waiting period.
```

The priority list must use real provider/studio identities rather than assuming different labels always represent distinct dubbing groups.

## Additional Requirements

- Store each anime's selected DUB profile.
- Track which provider and dubbing group released each episode.
- Detect preferred-language releases.
- Monitor better DUB availability.
- Send DUB upgrade notifications.
- Never delete the existing version before verifying a replacement.
- Allow retaining multiple versions.
- Distinguish original episode release dates from Russian DUB availability.
- Verify audio stream language using file inspection where possible.
- Recognize that audio stream metadata alone may not identify the dubbing studio or prove dubbing quality.
- Use verified provider metadata when available.
- Allow manual corrections.

The application must not download a Japanese-audio release merely because it has Russian subtitles when the configured rule requires Russian voice audio.

---

# 8. Automatic Release Tracking

Build a background service that monitors tracked anime and TV series.

The tracker should record:
- Total known episodes
- Latest aired episode
- Latest available episode by provider
- Latest Russian-voiced episode
- Latest episode with the preferred DUB
- Latest downloaded episode
- Missing episodes
- Next scheduled episode
- Download status
- Monitoring status

## Automatic Workflow

```text
User adds anime to watchlist
          ↓
Configure DUB and download preferences
          ↓
Resolve canonical anime identity
          ↓
Retrieve known seasons and episodes
          ↓
Determine existing and missing episodes
          ↓
Monitor metadata and authorized providers
          ↓
Detect candidate releases
          ↓
Match episode, DUB, and quality
          ↓
Queue permitted download
          ↓
Download and verify
          ↓
Organize media file
          ↓
Update library and episode status
          ↓
Notify user
          ↓
Continue monitoring future releases
```

The tracking system must support configurable check intervals, provider rate limits, retries, and independent recovery after crashes.

Never assume that an announced episode has a downloadable Russian DUB.

---

# 9. Quality Profiles & Smart Download Rules

Support configurable quality profiles.

Default preferences:

| Media Type | Audio Preference | Preferred Quality |
|---|---|---|
| Anime | Configured Russian DUB | 1080p |
| Movies | English original audio | 1080p or 4K |
| TV Series | English by default, configurable | 1080p |

Support:
- 720p
- 1080p
- 4K
- H.264
- H.265 / HEVC
- AV1
- HDR preferences
- Audio codec preferences
- Subtitle rules
- File size limits
- Preferred providers
- Download priorities
- Per-title overrides

Quality matching must consider the actual properties of the media when possible, rather than relying exclusively on filenames.

Allow users to manually override automated selections.

---

# 10. Comprehensive Anime Metadata Engine

Every anime must have a detailed information record.

The application should retrieve metadata from multiple compatible anime databases.

Potential sources:
- AniList
- MyAnimeList through Jikan
- Kitsu
- Other appropriate anime metadata providers
- TMDB for movies and TV content

Evaluate and respect each provider's API terms, attribution requirements, usage restrictions, and caching policies.

## English-Only Synopsis

**All anime synopses displayed in the application must be in English.**

Requirements:
- Retrieve the most comprehensive available English synopsis.
- Prefer verified descriptions from metadata databases.
- Do not unnecessarily shorten descriptions.
- Support a full Read More view.
- Check alternate databases when descriptions are missing.
- Preserve source attribution where required.
- Allow manual corrections.
- Support spoiler protection.

Gemini may help reconcile descriptions or produce clearly labeled summaries, but it must not fabricate plot details.

## Additional Anime Metadata

Include where available:
- English title
- Japanese title
- Romanized title
- Russian title for search matching
- Alternative titles
- Full English synopsis
- Background information
- Genres
- Themes
- Tags
- Release year
- Studios
- Episode count
- Airing status
- Ratings
- Popularity
- Characters
- Voice actors
- Posters
- Banners
- Related anime
- Prequels
- Sequels
- Spin-offs
- OVAs and specials
- Episode titles
- Episode descriptions
- Release schedules

The metadata engine should support local caching, background refreshes, and missing-data detection.

---

# 11. Media File Organization

Implement automatic media organization.

Example:

```text
/media/
├── Anime/
│   └── Anime Title (2026)/
│       ├── Season 01/
│       │   ├── Anime Title - S01E01.mkv
│       │   └── Anime Title - S01E02.mkv
│       └── Specials/
│
├── Movies/
│   └── Movie Title (2026)/
│       └── Movie Title (2026).mkv
│
└── TV Shows/
    └── Series Title (2026)/
        └── Season 01/
            ├── Series Title - S01E01.mkv
            └── Series Title - S01E02.mkv
```

Requirements:
- Configurable storage paths.
- Safe filename normalization.
- Unicode title support.
- Correct episode numbering.
- Support multiple versions of the same episode.
- Preserve associated subtitles.
- Prevent accidental overwriting.
- Use temporary download directories before importing.
- Validate files before moving them into the library.
- Ensure interrupted imports can be recovered.
- Detect and reconcile existing files.

Support library rescanning after files are added manually.

---

# 12. Storage Management & Recovery

Storage management must be a first-class feature.

Implement:
- Available disk space monitoring.
- Configurable minimum free space.
- Download size estimates.
- Disk usage by library.
- Disk usage by title.
- Temporary download cleanup.
- Recovery of interrupted downloads.
- Recovery after application or server restart.
- Detection of incomplete media files.
- Safe file verification.
- Configurable download directories.
- Download concurrency limits.
- Bandwidth limits.
- Storage warnings.
- Download history.
- Error logs.
- Persistent queue state.

Do not automatically delete watched media unless the user explicitly enables such a rule.

## Smart Download Scheduling

Support:
- Download immediately.
- Download during selected time windows.
- Download overnight.
- Limit bandwidth during specified hours.
- Pause nonessential transfers.
- Prioritize individual downloads.
- Configure per-title or queue-level priorities.

## Configuration Backup & Restore

Support:
- Manual backups.
- Scheduled backups.
- Database backups.
- Watchlist backups.
- DUB preference backups.
- User profile backups.
- Download rule backups.
- Configuration backups.
- Restore validation.
- Documented recovery procedures.

Media files themselves should not be duplicated by ordinary configuration backups unless separately enabled.

---

# 13. Download History & Audit System

Maintain a searchable history of download operations and significant application actions.

Each download record should include:
- Media title
- Canonical media ID
- Season and episode
- Source provider
- Selected language
- DUB group when known
- Quality
- File size
- Download start time
- Completion time
- Final status
- Destination path
- Failure reason, if any
- Initiating user/profile
- Initiating method

Initiating methods may include:
- Manual API request
- Telegram command
- Automatic tracker
- Web UI
- Desktop application
- Android application

Audit sensitive configuration changes, file deletions, authentication events, and administrative operations.

Avoid exposing secrets in logs.

---

# 14. Multi-User Profiles

The application must support multiple users and individual viewing profiles.

Initial example:
- My Profile
- Roommate Profile

The underlying media files should be shared, but personal viewing data must remain separate.

Each profile must have its own:
- Watchlist
- Watch history
- Currently watching titles
- Completed anime
- Playback progress
- Continue Watching list
- Preferred audio settings
- Per-anime DUB preferences
- Subtitle settings
- Playback sessions
- Notifications
- Device associations where appropriate

Distinguish administrative accounts, authenticated users, and viewing profiles in the architecture.

Avoid giving ordinary viewing profiles unrestricted server administration access.

Profile switching and optional profile PINs may be useful.

Design profile-related data models in Phase 1 even if the full user interface is introduced later.

---

# 15. Phase 2 — Telegram Bot + Gemini AI

After the Downloader & Tracker is working and approved, build the Telegram integration.

## Telegram Requirements

The bot must support natural-language requests and interactive Telegram controls.

Example:

**User:**
"Find Solo Leveling Season 2 in Russian."

**Bot:**
Searches the media catalogue and returns matching titles.

The user can then select:
- Correct anime
- Season
- Episodes
- DUB profile
- Preferred provider where available
- Quality
- Download now or add to watchlist

## Telegram Capabilities

- Search anime.
- Search movies.
- Search TV shows.
- Display multiple matching results.
- Show short English synopses.
- Select seasons and episodes.
- Select Russian DUB preferences.
- Add items to watchlists.
- Queue downloads after confirmation.
- Check download progress.
- Pause or cancel downloads after confirmation.
- Show available storage.
- Show missing episodes.
- Show upcoming episodes.
- Report failed downloads.
- Notify on completed downloads.
- Notify when preferred DUB releases appear.
- Display recent download history.
- Report application health.

## Gemini AI Assistant

Gemini should understand requests such as:

"Find the anime where the main character gets transported into another world and becomes overpowered."

"Show me anime similar to Attack on Titan."

"Do I have any missing episodes?"

"Check whether my preferred Russian DUB is available."

"Find all missing episodes of this series."

"What is taking up the most space on my server?"

"Add this anime to my watchlist and monitor future episodes."

The assistant should use structured tool/function calls to interact with our backend.

## AI Action Policy — Confirm Before Execution

**Gemini must not automatically execute downloads or configuration changes without user confirmation.**

The intended workflow:

1. User sends a request.
2. Gemini interprets the intent.
3. Backend validates the request.
4. Application retrieves real data.
5. Bot displays proposed action and relevant details.
6. User confirms.
7. Backend executes the authorized action.
8. Bot reports the result.

Require appropriate confirmation for destructive actions, including deleting files or changing automation rules.

Protect against prompt injection in external metadata, release names, and provider responses.

## Gemini Reliability

- Support free-tier API access where available and permitted.
- Verify applicable regional eligibility, pricing, and limits before implementation.
- Cache appropriate results.
- Apply rate limits.
- Handle API errors.
- Keep prompts efficient.
- Allow AI functionality to be disabled.
- Make the AI provider replaceable.
- Never make basic downloading or tracking dependent on AI.

---

# 16. Phase 3 — Web UI & Desktop Applications

Once the core backend and Telegram integration are approved, build the graphical experience.

## Design Direction

Create a modern, visually polished entertainment platform.

Use:
- React
- TypeScript
- Tailwind CSS
- shadcn/ui

The interface should feel like a modern media streaming service while retaining powerful download management functionality.

Design for desktop-first use, with responsive support for smaller screens.

## Major UI Sections

**Home Dashboard**
- Continue Watching
- Recently Added
- Currently Watching
- New Episodes
- Recommended Content
- Active Downloads
- Server Health

**Anime Library**
- Posters
- Search and filtering
- Full English synopsis
- Genres and ratings
- Seasons and episodes
- Available DUB versions
- DUB preference controls
- Download controls
- Release tracking

**Movie Library**
- Movie discovery
- Descriptions and artwork
- Quality selection
- Download management
- Playback

**TV Series Library**
- Seasons and episodes
- Episode tracking
- Missing episode detection
- Download management

**Download Manager**
- Active downloads
- Queued downloads
- Paused downloads
- Completed downloads
- Failed downloads
- Download history
- Scheduling
- Source and quality information

**Watchlist**
- Planned
- Watching
- Completed
- On Hold
- Dropped
- Upcoming Releases

**Settings**
- User profiles
- Audio preferences
- Providers
- Quality profiles
- Storage paths
- Download scheduling
- Notifications
- Gemini settings
- Telegram settings
- Backup and restore

## Windows & Linux Desktop Applications

Build dedicated desktop applications for:
- Windows
- Linux

macOS is not required.

The desktop application must allow direct playback without requiring the user to manually open a web browser.

Evaluate Tauri plus a capable native media playback engine.

Share frontend components with the web application where practical.

---

# 17. Streaming & Playback Requirements

## Original Quality First

The application must prioritize playback of the original media file.

**Do not automatically downgrade video quality by default.**

Requirements:
- Direct Play whenever possible.
- Preserve original video resolution.
- Preserve original bitrate when directly playing.
- Support 1080p.
- Support 4K.
- Support common codecs.
- Use hardware decoding when available.
- Support multiple audio tracks.
- Support subtitles.
- Support subtitle and audio switching during playback.
- Convert audio only when necessary.
- Transcode video only when necessary for compatibility.
- Provide manual playback quality controls.
- Buffer rather than immediately lower resolution during temporary network issues.

The system is intended primarily for local-network playback, where full-quality streaming should normally be achievable.

## Preferred Audio Preservation

The player must remember audio preferences.

For example, if a profile selects a specific Russian DUB for an anime, future episodes should prefer that DUB where available.

Priority:
1. Per-anime audio preference.
2. Profile default audio preference.
3. Allowed fallback audio track.

Keep audio preferences separate for each user profile.

Synchronize them across desktop and TV applications.

---

# 18. Unified Playback Sessions

Build a central playback session system.

This is essential for controlling playback from different devices.

The backend should track:
- User/profile
- Playback device
- Media title and ID
- Season and episode
- Current playback position
- Duration
- Playback state
- Selected audio track
- Selected subtitle track
- Current volume where supported
- Session start and last update times

## Independent Profile Sessions

Each user must have independent playback sessions.

For example:
- Profile A watches Episode 5 on Windows.
- Profile B watches Episode 2 on the TV.

Both sessions operate independently.

One profile's playback must not overwrite another profile's progress.

## Continue Watching Across Devices

Support:
- Pause on Windows.
- Open the Linux or TV player.
- Select the same profile.
- Resume from the saved position.

Playback progress should synchronize reliably.

Use sensible conflict resolution when a profile plays the same title on multiple devices.

## Remote Control API

Expose a secure local-network interface for:
- Play
- Pause
- Stop
- Rewind
- Fast-forward
- Seek
- Next episode
- Previous episode
- Volume control
- Mute
- Audio track selection
- Subtitle selection
- Device discovery
- Session discovery

Use a real-time communication mechanism where appropriate, such as WebSockets.

Remote control permissions must be validated server-side.

---

# 19. Phase 4 — Android Companion / Remote App

The Android application's **primary purpose is to act as a remote controller**.

It is not primarily a media downloader.

Build the remote around our unified playback session system.

## Main Remote Features

- Discover available playback devices on the LAN.
- Pair with Windows desktop players.
- Pair with Linux desktop players.
- Pair with the future TV app.
- Choose which device to control.
- Play and pause.
- Rewind.
- Fast-forward.
- Seek through playback.
- Previous episode.
- Next episode.
- Volume up/down.
- Mute.
- Switch audio tracks.
- Switch subtitles.
- Display currently playing media.
- Show playback progress.
- Browse episodes.
- Manage active playback sessions.

## Secondary Android Features

- Search anime, movies, and TV series.
- View full English synopses.
- Browse the library.
- Add titles to watchlists.
- Configure DUB choices.
- Start confirmed downloads to the Ubuntu server.
- Monitor download progress.
- View notifications.
- Check upcoming episodes.

Downloads initiated from Android should be saved on the Ubuntu media server, not automatically transferred to the Android device.

The Android application should work primarily through the local-network backend API.

Design authentication, profile selection, and device pairing securely.

---

# 20. Phase 5 — Native TV Application

Build a television application with an interface optimized for large screens and remote-control navigation.

Initial target:
- Android TV
- Google TV

## TV Application Requirements

- Netflix-style media browsing.
- User profile selection.
- Continue Watching.
- Anime library.
- Movie library.
- TV series library.
- Full English synopses.
- Season and episode selection.
- Video playback.
- Russian DUB audio selection.
- Subtitle selection.
- Watch history.
- Playback position synchronization.
- Original-quality playback when supported.
- Native TV remote navigation.
- Android phone companion remote support.

The TV app should communicate with the same backend used by the desktop application.

Avoid building separate media-management logic inside the TV app.

---

# 21. Notifications

Implement a centralized notification service.

Notification types:
- New episode announced.
- New episode available.
- Preferred Russian DUB available.
- Download started.
- Download completed.
- Download failed.
- Better-quality version available.
- Better DUB available.
- Storage running low.
- Backup failed.
- Provider unavailable.
- Server recovery issue.

Notifications should support:
- Per-user preferences
- Per-anime preferences
- Telegram delivery
- Future desktop notifications
- Future Android notifications

Avoid duplicate or excessive notifications.

---

# 22. Security Requirements

Security must be designed from the beginning.

Requirements:
- LAN-only backend access by default.
- No unnecessary public services.
- Secure authentication.
- User and profile authorization.
- Administrative role separation.
- Telegram user allowlist.
- Server-side confirmation validation.
- Secure device pairing.
- Encrypted credential storage where appropriate.
- Secrets excluded from logs.
- Input validation.
- Protection against path traversal.
- Protection against unsafe file operations.
- API rate limits.
- Secure download file handling.
- Safe handling of untrusted metadata.
- Least-privilege Linux service accounts.
- Restricted filesystem permissions.
- Auditable sensitive actions.
- Documented security updates and backup procedures.

Never execute arbitrary shell commands produced by Gemini or obtained from release metadata.

Where the app provides download functionality, enforce source permissions and avoid bypassing DRM, authentication, or access controls.

---

# 23. Reliability & Software Quality

This project should be developed as maintainable, production-quality software.

Requirements:
- Clean modular architecture.
- Type-safe APIs and data models.
- Database migrations.
- Consistent error handling.
- Structured logging.
- Unit tests.
- Integration tests.
- API tests.
- Download recovery tests.
- Provider failure tests.
- Title matching tests.
- DUB preference tests.
- Storage safety tests.
- Authentication tests.
- Playback session tests.
- Clear setup documentation.
- Configuration documentation.
- Troubleshooting documentation.

Use idempotent operations for background download and tracking tasks so duplicate events do not cause duplicate downloads.

Plan for partial failures.

A failure in one provider, metadata API, AI service, or notification channel must not prevent unrelated functions from continuing.

---

# 24. Development Phases & Approval Gates

The project must follow this exact overall sequence.

## Phase 1 — Core Downloader & Tracker

Build:
- Backend architecture
- Database
- Metadata integration
- Intelligent anime matching
- Gemini-assisted matching foundation
- Provider adapters
- Download orchestration
- Episode tracking
- Russian DUB preferences
- Batch and seasonal downloads
- Scheduling
- Storage management
- Recovery
- Backup and restore
- Audit logging
- Profile data foundations
- Backend API and testing interfaces

**Completion criteria:**

Demonstrate that the system can accurately identify media, track releases, apply DUB preferences, queue authorized downloads, verify files, organize media, and recover from interruptions without requiring a graphical interface.

STOP and request my approval.

## Phase 2 — Telegram + Gemini

Build:
- Telegram integration
- Interactive media search
- Natural-language Gemini assistant
- Download confirmations
- Watchlist management
- Download progress reporting
- DUB notifications
- Authorized-user controls

**Completion criteria:**

Demonstrate end-to-end management of the downloader through Telegram, including ambiguous searches, confirmation workflows, and API failure handling.

STOP and request my approval.

## Phase 3 — Web UI & Windows/Linux Desktop

Build:
- React + shadcn/ui frontend
- Web management dashboard
- Anime/movie/TV libraries
- Full English synopsis presentation
- Download dashboard
- User profiles
- Media player
- Native Windows desktop application
- Native Linux desktop application
- Unified playback sessions
- Audio preference preservation

**Completion criteria:**

Demonstrate local-network playback, profile separation, download management, original-quality playback, and synchronization between Windows and Linux clients.

STOP and request my approval.

## Phase 4 — Android Remote

Build:
- Android companion application
- Device discovery and pairing
- Remote controls
- Desktop playback controls
- Audio/subtitle switching
- Episode navigation
- Session selection
- Optional media search and server-side downloading

**Completion criteria:**

Demonstrate reliable Android remote control of Windows and Linux desktop playback, without requiring a browser-based player.

STOP and request my approval.

## Phase 5 — TV Application

Build:
- Native TV interface
- Media browsing
- Profile selection
- Original-quality playback
- Audio and subtitle controls
- Continue Watching
- Playback synchronization
- Android remote integration

**Completion criteria:**

Demonstrate end-to-end playback on a TV, synchronized profiles, preferred audio preservation, and control from the Android companion.

STOP and request my final approval.

---

# 25. Important Architectural Principles

Follow these principles throughout development.

### A. Backend First

The core Downloader & Tracker is the foundation of the application.

Do not prioritize visual design over backend reliability.

### B. Modular Architecture

Every major service should have a well-defined interface.

We should be able to replace providers, AI services, playback engines, or client applications without rebuilding the entire platform.

### C. Avoid Unnecessary Dependencies

Do not introduce unnecessary infrastructure or heavyweight services.

Choose components based on maintainability, performance, and real project requirements.

### D. Original Quality First

Never unnecessarily reduce media quality.

### E. Per-User Independence

Viewing progress, sessions, watchlists, and preferences must be isolated by profile.

### F. Shared Media Storage

Users should share the same underlying media library without duplicating files unnecessarily.

### G. AI as an Assistant, Not a Requirement

All essential backend operations must function without Gemini.

### H. Reliable Automation

Automated downloads must be explainable, auditable, recoverable, and configurable.

### I. Safety and Data Integrity

Never overwrite or delete media without appropriate safeguards.

### J. Explicit Approval

Do not move forward with implementation decisions, new phases, or major scope changes without my approval.

---

# 26. What I Want From You First

Before generating any code, perform a comprehensive architecture and feasibility review.

Your first response should provide:

1. **Project understanding:** Summarize exactly what we are building and the confirmed requirements.
2. **Feasibility assessment:** Evaluate the complexity and identify the hardest technical challenges.
3. **Technology recommendations:** Propose and justify the optimal stack for Ubuntu-native deployment.
4. **System architecture:** Explain modules, service boundaries, internal communication, and how later clients will connect.
5. **Download provider strategy:** Assess provider integrations, technical feasibility, supported APIs, licensing/permissions, and reliability.
6. **Russian DUB strategy:** Explain how to identify, compare, track, and upgrade different dubbing releases.
7. **Intelligent matching strategy:** Design deterministic matching with Gemini-assisted disambiguation.
8. **Metadata architecture:** Explain how multiple anime databases will be combined while preserving accurate English synopses.
9. **Database design:** Propose tables and relationships for media, aliases, releases, episodes, DUB groups, providers, downloads, queues, users, profiles, preferences, playback sessions, and audit logs.
10. **Storage design:** Recommend file layouts, temporary directories, verification, recovery, and backup strategies.
11. **Security architecture:** Explain LAN-only access, Telegram external connectivity, authentication, and device pairing.
12. **API design:** Define the main REST and real-time communication interfaces needed by future clients.
13. **MVP definition:** Determine the smallest practical Phase 1 implementation that proves the architecture works.
14. **Phase 1 implementation roadmap:** Break the work into small milestones, each with deliverables and acceptance tests.
15. **Risks and unresolved decisions:** Identify important unknowns, present reasonable options, and recommend defaults without silently changing confirmed requirements.

For decisions that have not yet been finalized, distinguish clearly between:
- Confirmed requirements
- Recommended defaults
- Optional future features
- Questions requiring my approval

Do not overengineer the initial implementation.

Prioritize a working, tested, dependable core.

**Final instruction:**

We are starting with Phase 1: Downloader & Tracker.

For now, provide the architecture, feasibility assessment, recommended technology stack, database proposal, and implementation roadmap only.

**DO NOT GENERATE APPLICATION CODE YET.**

Wait for my explicit approval before beginning implementation.