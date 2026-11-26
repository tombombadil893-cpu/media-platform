"""Design-only page inventory; no application imports or network access."""

PAGES = []


def page(key, title, group, purpose, elements, states, access="Profile owner", readiness="Existing core; new web presentation", dialogs="Review changes; stale review; success/error feedback"):
    PAGES.append(dict(key=key, file="index.html" if key == "home" else key + ".html", title=title,
                      group=group, purpose=purpose, elements=elements.split(" | "), states=states.split(" | "),
                      access=access, readiness=readiness, dialogs=dialogs))


page("login", "Sign in", "Access", "Enter the private household application.",
     "App identity and local-server indicator | Username label/input | Password label/input with visibility affordance | Sign-in action | Generic authentication error | Session-expired explanation | Local administrator recovery guidance; no invented email reset | First-run setup link only while uninitialized | Privacy note and keyboard focus",
     "Empty | Submitting | Invalid credentials | Rate limited | Server unavailable | Session expired", "Unauthenticated", dialogs="No external social login or public registration")
page("setup", "First-run setup", "Access", "Initialize a new installation with the local administrator.",
     "Step indicator | Local setup authorization/code | Administrator name/password/confirmation | Server label and timezone | First profile | Storage roots with identity/access/capacity checks | Optional integrations skipped by default | Configuration review | Complete setup action | Retry/back navigation",
     "Uninitialized | Validation failures | Storage unavailable | Already initialized redirect | Complete", "Local setup authority", "Existing CLI foundations; web setup orchestration planned")
page("profiles", "Choose a profile", "Access", "Select an owned viewing profile without conflating it with an account.",
     "Account identity | Profile avatar/name cards | Last-used profile | Choose-profile action | Manage profiles link | Add/edit profile fields | Profile language and subtitle preferences | Sign out | Clear profile-isolation explanation",
     "One profile | Multiple profiles | No accessible profile | Revoked ownership", readiness="Profile foundations exist; viewing-state UX planned", dialogs="Create/edit profile review; account sign out")
page("home", "Home", "Watch & browse", "Resume viewing and see relevant library activity.",
     "Shared sidebar/header/profile switcher | Cinematic resume hero and title | Season/episode and selected audio/quality | Resume and view-title actions | Playback progress | Continue Watching rail | Recently Added posters | New-episode notices | Compact active-download card and queue link | Quiet server status | Empty-library call to browse",
     "Populated | Empty library | No watch progress | Provider offline with local playback available", readiness="Library/download core exists; playback progress and resume planned", dialogs="Title navigation; playback unavailable")
page("search", "Search", "Watch & browse", "Find exact local identities across media kinds.",
     "Search input/query | All/Anime/Movies/TV tabs | Result count | Title/year/type/poster results | Alias or matching-description context | Library availability | Filters and clear | Sort | Pagination | Optional explicit external-discovery action | Ambiguous identities stay separate",
     "Query empty | Results | No matches | Loading | Remote discovery unavailable", dialogs="Open exact title; no implicit mapping or acquisition")
page("anime", "Anime catalogue", "Watch & browse", "Browse downloaded and not-downloaded anime together in one place, retaining viewing history after files are removed.",
     "Page title and single combined catalogue; no Library/Discover split | One search across known catalogue titles and explicit configured-source results | Genre/audio filters | Independent availability and viewing-state filters | More-filters panel: year, season, format, DUB group, quality, catalogue source and source health | Active filter chips and clear | Sort | Grid/list view | Portrait poster grid | Downloaded badge over posters with at least one local episode | Partial-season count separate from the Downloaded badge | Watched badge when completed viewing history exists but no local media remains | Unwatched nonlocal titles have no availability badge and say Not downloaded | Title, year, format and voice evidence | Profile-scoped watchlist affordance | Pagination | Source preview for unresolved identity or mapping | Reviewed plot/similar search within the same catalogue",
     "Mixed catalogue | Downloaded | Partially downloaded | Not downloaded | Watched with no local files | Watched and still downloaded | Filtered-empty | Unknown identity | Source offline with local titles retained | Loading", readiness="Catalogue/acquisition core exists; unified browsing aggregation and persistent viewing history require later UI/backend work", dialogs="More filters; exact title page; unavailable player and download-again states. Viewing completion is profile-scoped and independent of local file existence; no automatic deletion is introduced.")
page("anime-detail", "Anime · title & player", "Watch & browse", "Watch and manage one canonical anime through the approved embedded-player layout.",
     "Breadcrumb and poster/banner | Title/year/format/genres | Downloaded count | Play, watchlist and overflow actions | English synopsis reveal/hide and source attribution | Season selector | Episode dropdown with per-episode availability | Next navigation | DUB/version selector | Large 16:9 local-media player | Play/pause, seek, time, volume, subtitles, original quality, settings, PiP, fullscreen | Unavailable-episode panel | Manage downloads action | Per-title audio/quality summary | Monitoring summary | Related metadata matches",
     "Local playable | Not downloaded | Watched with files removed | Unavailable episode | Downloading | Preferred DUB pending | Unreleased | Missing file | Unsupported codec | Resume conflict | Synopsis hidden/unreviewed", readiness="Catalogue/acquisition core exists; streaming, playback sessions and retained viewing history planned", dialogs="Track/subtitle/quality settings; expanded player; unavailable episode; reviewed download/preferences/monitoring. No episode-card grid. Download-again explicitly preserves prior watched history.")
page("movies", "Movie library", "Watch & browse", "Browse movies already represented in the household library.",
     "Page title | Search | Genre/year/audio/quality filters | Sort and view toggle | Portrait cards with runtime and availability | Watchlist | Empty state | Acquisition-source status; unconfigured | Pagination",
     "Local movies | Empty | Filtered-empty | Acquisition unconfigured", readiness="Generic catalogue core; movie acquisition unconfigured")
page("movie-detail", "Movie · title & player", "Watch & browse", "Watch a local movie and inspect available versions.",
     "Poster/backdrop/title/year/runtime | Synopsis reveal and attribution | Play/watchlist actions | Version/audio selection | Embedded player and full transport controls | Subtitle and original-quality choices | File availability | Audio/quality summary | Source-unconfigured message | Similar themes",
     "Local playable | No local file | Multiple versions | Unsupported codec | Acquisition unconfigured", readiness="Catalogue core; movie acquisition unconfigured; playback planned", dialogs="Track/quality settings; unavailable media; no season selector")
page("tv", "TV library", "Watch & browse", "Browse local television series.",
     "Page title | Search | Genre/year/status/audio filters | Sort and view toggle | Poster cards | Season and downloaded counts | Watchlist action | Acquisition-source status | Pagination",
     "Local series | Empty | Partial series | Source unconfigured", readiness="Generic catalogue core; TV acquisition unconfigured")
page("tv-detail", "TV · title & player", "Watch & browse", "Watch local television episodes using the same player pattern.",
     "Series hero and identity | Synopsis reveal | Season selector | Episode dropdown and Next | Audio/version selector | Embedded original-quality player | Episode availability | Manage downloads with source status | Profile progress | Watchlist and monitoring | Related metadata",
     "Local playable | Missing episode | Source unconfigured | Unknown episode mapping", readiness="Catalogue core; TV acquisition unconfigured; playback planned", dialogs="Player controls; unavailable episode; exact season/episode navigation")
page("source-preview", "Source preview", "Watch & browse", "Inspect source evidence before linking it to a canonical title.",
     "Source/provider identity and observation date | Poster/title aliases/year/format | Synopsis-review status and attribution | Episode count/numbering | Existing canonical match when confirmed | Separate candidate identities | View known title action | Administrator review-mapping link | Import-observation review | Explicit acquisition-not-approved note",
     "Confirmed mapping | Unmapped | Ambiguous | Stale revision | Preview expired", dialogs="Import evidence review; link to administrator mapping workspace")
page("watchlist", "Watchlist", "Personal", "Organize viewing intent separately from acquisition monitoring.",
     "Planned/Watching/Completed/On hold/Dropped tabs | Search and sort | Poster/title cards | Personal progress | Change viewing-status control | Monitoring mode/automatic-grant summary | Open title | Review monitoring | Remove-from-list action | Empty state",
     "Populated | Empty tab | Monitoring off | Preferred DUB pending", readiness="Monitoring core exists; viewing-list states/progress planned", dialogs="Viewing-status change; remove-list confirmation; monitoring remains a separate choice")
page("watch-detail", "Monitoring review", "Personal", "Review a title-specific watch and its automation grant.",
     "Canonical title and selected feed | Existing/future/both mode | Enabled state | Notify setting | Explicit automatic-acquisition opt-in | Effective DUB/quality policy | Existing cutoff/backlog explanation | Preferred-DUB upgrade setting and retained originals | Permission/source health | Review current vs proposed values | Save/cancel",
     "New notify-only watch | Disabled watch | Source unavailable | Explicit automatic grant | Stale dependencies", dialogs="Time-limited monitoring review; automation consequence; no silent re-enable")
page("calendar", "Release calendar", "Personal", "Show mapped air dates and their uncertainty.",
     "Month/week navigation | Profile-watch/all-local-title scope | Timezone label | Calendar grid or agenda | Episode/title links | Air date with source attribution | Fresh/stale marker | Unknown schedule state | Distinguish broadcast from DUB availability | Review monitoring link",
     "Scheduled | No dates | Stale data | Provider unavailable | Unknown DUB timing", dialogs="Episode/title preview; dates do not authorize downloads")
page("notifications", "Notifications", "Personal", "Read durable profile events independently of external delivery.",
     "Unread/all/type filters | Event title/episode/DUB | Kind and timestamp | Read/unread marker | Related title/download/watch link | Mark-visible-read action | Delivery preference link | Provider recovery/failure notices | Empty state | Pagination",
     "Unread | Read | Empty | External delivery muted | Uncertain delivery", dialogs="Read markers are profile-specific; no automatic uncertain resend")
page("history", "Viewing & download history", "Personal", "Inspect profile viewing progress and acquisition history without exposing other profiles.",
     "Viewing/download tabs | Date and title filters | Title/episode | Progress or result | Device or source | Timestamp | Resume/open receipt action | Retained versions | Pagination | Clear-viewing-history review; never media deletion",
     "Viewing history | Transfer history | Empty | Failed receipt | Shared physical file", readiness="Transfer history exists; viewing history/progress planned", dialogs="Clear-viewing-history review; retention policy noted")
page("downloads", "Download manager", "Acquisition", "Understand active work, waits and failures at a glance.",
     "Active/waiting/paused/completed/attention tabs | Title filter | Current speed and remaining bytes | Grouped title batches | Per-episode state/progress | Explicit predecessor waits | Pause/resume/cancel controls | Open batch/transfer receipts | Schedule/bandwidth link | Snapshot time | History pagination",
     "Downloading | Queued | Verifying | Importing | Paused | Failed | Cancelled | Completed | Schedule/capacity blocked", dialogs="Pause/cancel review; failed predecessor holds successors; no media deletion")
page("download-review", "Review downloads", "Acquisition", "Confirm exactly the selected episodes, releases and numeric order.",
     "Canonical title/season | Episode selection checklist | Existing-download indication | DUB/provider/quality choice | Rejection reasons | Planned order | Missing/unavailable gaps | Explicit skip acknowledgement | Size/capacity summary | Permission/current-source check | Separate final confirmation | Back/cancel | Review-expiry/stale state",
     "Eligible | Partial selection | Gap | Existing transfer | Source/policy changed | Resource unavailable | Expired", dialogs="Single-use confirmation; zero acquisition before confirmation")
page("batch", "Sequential request", "Acquisition", "Inspect and control one saved ordered batch.",
     "Title and request receipt | Completed/active/waiting counts | Saved ordered positions | Shared transfer indicators | Actual progress | Predecessor explanation | Review pause/cancel | Explicit skip/review | Open individual transfer | Created/updated timestamps | Retained history",
     "Running | Predecessor paused/failed/cancelled | Explicitly skipped | Finished | Restore suspended", dialogs="Stop-before-skip; skipping does not delete or cancel shared media")
page("transfer", "Download details", "Acquisition", "Explain one transfer's progress, verification and recovery.",
     "Title/episode/source/DUB/quality | Transfer/job state and version | Bytes/speed/time estimates | Verification/import/cleanup stages | Retry/checkpoint history | Human-readable errors | Schedule/capacity wait | Current dependency/permission status | Library asset link | Pause/resume/cancel review",
     "Running | Verifying | Recovery | Failed | Imported/cleaned | Missing resource", dialogs="Versioned control review; library file preserved")
page("devices", "Devices & playback sessions", "Personal", "Select a device and manage independent profile playback.",
     "Current profile | Available/offline devices | Pair-device action and short-lived code | Device capabilities | Active session title/episode/position/audio/subtitles | Open or resume-on-device action | Stop session | Revoke device | Last seen | Conflict explanation",
     "No devices | Paired | Offline | Pairing expired | Two sessions conflict | Unsupported playback", readiness="Future playback-session/device-pairing work", dialogs="Pair approval; revoke confirmation; resume conflict. Android/TV clients are later phases.")
page("assistant", "Assistant", "Personal", "Make an explicit optional AI request with ordinary review boundaries.",
     "Connection-off state | What is sent explanation | Explicit prompt input/send | Suggested example intents | Structured result/proposal cards | Exact title selection | Review/open ordinary workflow action | Budget/cooldown/error feedback | No automatic forwarding | Plain local search alternative",
     "Disabled | Ready | Pending | Clarification | Proposal | Invalid output | Uncertain request | Rate limited", dialogs="No model authority; no silent retry; original request context is not a permanent chat transcript")
page("settings", "Settings", "Settings", "Locate personal preferences and administration without mixing authority.",
     "Personal settings group | Administration group | Searchable settings index concept | Current account/profile | Cards linking every settings page | Optional connection states | Admin-only labels | Help/version link",
     "Owner | Administrator | Restricted member", dialogs="Role gating in implementation; prototype labels admin pages")
page("profile-settings", "Profile & playback", "Settings", "Configure personal appearance, languages and viewing behavior.",
     "Appearance section | Default theme selected with palette preview | Shared theme tokens for future user-designed themes; no alternative theme yet | Profile avatar/name | Preferred audio/subtitle language | Spoiler protection | Default profile | Resume behavior | Autoplay next episode | Direct/original-quality preference | Subtitle size/style | Reduced motion and display density | Account/session link | Review/reset actions",
     "Default theme only | Inherited preferences | Custom preferences | Invalid values | Unsaved changes", readiness="Profile/language core; playback and persisted theme preferences planned", dialogs="Only the approved Default theme exists. Additional themes and switching wait for the user's designs; no production theme setting is changed by this prototype.")
page("audio-quality", "DUB & quality rules", "Settings", "Review all supported policy fields with inherited and title-specific scopes.",
     "Scope selector anime/movie/TV/title | Inheritance indicator | Any voice/preferred only/upgrade later/custom priority/original audio modes | Voice language and canonical group | Ordered tiers and wait periods | Original-retention upgrade rules | Resolution preference order | Video/audio codecs | HDR rule | Size limit | Subtitle requirement/language | HTTP/torrent permissions | Provider allowlist/priority | Queue priority | Deferred probe opt-in | Automatic acquisition and upgrade opt-ins | Review/save/reset",
     "Valid draft | Invalid tier order | Missing group | Inherited | Stale registry/policy | Source ineligible", dialogs="Full paginated review before persistence; unknown groups cannot be invented")
page("notification-settings", "Notification preferences", "Settings", "Control delivery without muting the underlying durable inbox.",
     "All/important/muted mode | Event-type explanation | In-app inbox behavior | Optional Telegram binding state | Per-watch notification link | Uncertain-delivery explanation | Review current/proposed mode | Save/reset",
     "All | Important | Muted | Bot unconfigured | Revoked binding", dialogs="Queued external deliveries recheck preference; muting does not disable monitoring")
page("accounts", "Accounts & access", "Administration", "Manage accounts, profile ownership and revocable sessions.",
     "Account list/search/roles/active state | Create account | Profile assignments | Administrator/member role distinction | Session/device list | Revoke-session action | Disable account | Password reset local flow | Last administrator guard | Audit link | Review controls",
     "Admin | Member forbidden | Disabled owner | Last-admin guard | Revoked session", "Administrator", dialogs="Role/ownership change review; no public self-registration")
page("providers", "Acquisition providers", "Administration", "Inspect only supported, explicitly reviewed source connections.",
     "Provider cards and capabilities | Metadata vs acquisition separation | AniLiberty feed state | Movie/TV source unconfigured | Permission basis/expiry | Last success/cooldown/failures | Pending mappings | Episode/file selection count | Add/review source link | Enable/disable review",
     "Unconfigured | Configured disabled | Enabled | Permission expired | Cooldown | Mapping attention", "Administrator", dialogs="Acquisition permission remains independent of source access")
page("provider-setup", "Provider enrollment", "Administration", "Review source episodes against exact torrent files.",
     "Release search/selection | Source release metadata | Torrent info/quality | Exact file index/name/size/hash | Explicit episode-to-file mapping rows | Existing selections retained | Permission basis and expiry | Voice evidence trust | Canonical mapping status | Complete review | Save disabled | Separate enable-polling review",
     "Preview | Ambiguous numbering | Conflicting file | Stale mapping | Permission pending | Saved disabled | Enabled", "Administrator", dialogs="Saving does not enable polling; activation can trigger existing automatic grants")
page("metadata", "Catalogue & metadata review", "Administration", "Review identity, episode numbering and English synopsis provenance.",
     "Source record/revision/timestamp | Search preview/import | Title aliases/kind/format/year | Candidate canonical matches | Create distinct identity choice | Explicit title mapping | Episode mapping/numbered-season outline | Special/cour ambiguity handling | Full synopsis and attribution/language review | Schedule freshness | Review/save | Stale-record feedback",
     "Unmapped | Ambiguous | Current | Stale | Synopsis unreviewed | Truncated outline | Source disabled", "Administrator", dialogs="Observation import, title mapping, episode mapping and English review are separate approvals")
page("storage", "Storage & library health", "Administration", "Inspect space and integrity without destructive cleanup by default.",
     "Storage-root cards/capacity/reservations | Root identity/mount health | Largest-title table with shared-byte caveat | Scan request and progress | Healthy/missing/corrupt/unknown-file results | Reattachment review | Staging/cleanup status | No automatic adoption/deletion | Backup-media policy link",
     "Healthy | Low capacity | Missing mount | Scan pending | Unknown file | Corrupt/missing asset | Offline root", "Administrator", dialogs="Scan non-destructive; reattachment requires quiescent work; adoption/retention remain backlog")
page("schedules", "Scheduling & bandwidth", "Administration", "Choose download windows and budgets without changing numeric sequence order.",
     "Timezone | Weekly day/time windows | Overnight/DST explanation | Outside-window behavior | Global/HTTP/torrent speed limits | Active-transfer slot limit | Capacity reserve | Next eligible window | Preview impact | Review/save",
     "Unlimited | Scheduled | Outside window | DST transition | Capacity blocked", "Administrator", dialogs="Admission deferrals do not consume retry budgets")
page("integrations", "Optional integrations", "Administration", "Configure optional services later without built-in personal destinations or keys.",
     "Telegram/Gemini/TVmaze cards | Disabled/unconfigured defaults | Capability and privacy explanation | Configurable endpoint fields | Private credential-file references; never reveal secrets | Explicit Gemini model choice | Test-connection action | Bot pairing/revocation | Limits/cooldown | Restore quarantine review | TMDB disabled note",
     "Disabled | Configured untested | Connected | Failure | Missing credentials/model | Restore suspended", "Administrator", dialogs="Credential fields disabled in prototype; no real test, message or model call")
page("backups", "Backup & restore", "Administration", "Inspect metadata backups and plan separate-database recovery.",
     "Backup schedule/status | Create metadata backup action | Bundle list/date/version/schema/size | Integrity verification | Media-excluded label | Protected destination status | Separate restore target | Compatibility and quarantine review | Restore-validation checklist | Operator reactivation steps | No automatic prune",
     "Ready | Running | Failed | Verified | Incompatible schema | Quarantined restore | Off-host destination absent", "Administrator", dialogs="Restore into separate empty DB; no overwrite of live database; media policy explicit")
page("system", "System health", "Administration", "Explain service/provider/storage health with actionable diagnostics.",
     "API/database/worker heartbeat cards | Version/schema | Provider last success/backoff | Queue wait/error summary | Storage/backup alerts | Recent failures | Redacted diagnostic export concept | Recovery guidance | Native service/update status | Audit link",
     "Ready | Worker stale | Provider outage | Storage unavailable | Backup failed | Maintenance", "Administrator", dialogs="No arbitrary shell execution or private-path disclosure to viewers")
page("audit", "Audit log", "Administration", "Inspect sensitive changes and durable receipts.",
     "Actor/action/time/result filters | Paginated audit table | Before/after summary | Receipt correlation | Authentication/review outcome | Source/mapping/policy/automation changes | Redacted details | Read-only export concept | Retention policy notice",
     "Populated | Empty | Filtered-empty | Restricted", "Administrator", dialogs="No credentials, signed URLs, raw model prompts or arbitrary SQL")
page("help", "Help & keyboard shortcuts", "Support", "Explain normal workflows and recovery choices.",
     "Workflow links | Keyboard shortcuts | Download state glossary | DUB vs subtitles explanation | Sequential queue rules | Original-quality playback explanation | Integration setup links | Local administrator contact guidance | Version/environment | Accessibility notes",
     "Online | Local offline help | Feature unavailable", "All signed-in users", dialogs="Guidance does not enable optional services")
page("states", "Empty, error & confirmation states", "Support", "Review the shared interface states that are part of every page.",
     "Loading/skeleton | Empty library | No results | Provider offline | 403 and 404 | Session expired | Player unavailable/unsupported | Missing storage | Review expired/stale | Unsaved changes | Confirm cancellation | Restore suspended | Toast/live region | Retry/back/alternative actions",
     "Each state shown as a static specimen", "Design review", "UI-only specimens; implementation must map authoritative backend errors", dialogs="Shared state gallery is a design artifact, not a product navigation destination")

page("account-settings", "Your account & security", "Settings", "Manage the signed-in account and its own sessions without administrator access.",
     "Current username and role | Owned profiles link | Local password-change fields: current, new and confirmation | Password visibility and requirements | Current session | Other owned login sessions with last activity | Revoke a session | Sign out current/all sessions review | Local recovery guidance | Administrator account-management link shown only to administrators",
     "Current account | Reauthentication required | Invalid password | Session revoked | Other sessions signed out | Administrator/member", "Signed-in account owner", "Authentication foundations; personal security web flow planned", dialogs="Reauthenticate for credential changes; review session revocation; never disclose or edit another account")

SHARED = [
    "Default theme applied across every page through one design-only token definition. Appearance shows the current theme; additional themes are reserved for the user's later designs.",
    "Desktop Sidebar with Home, Anime, Movies, TV, Watchlist, Downloads and secondary calendar/notifications/history/devices/assistant links.",
    "Top search, current profile/account menu, notification action, breadcrumbs where nested; Settings and server-status affordance.",
    "Skip-to-content link, semantic headings, visible focus, native labelled inputs, text-plus-icon status, reduced-motion support and responsive navigation.",
    "Admin pages visibly role-labelled; real authority checks remain server-side. Profile switching never merges viewing progress.",
    "Review/confirmation, expiry/staleness, busy/empty/error states and success feedback; no optimistic false success for destructive actions.",
    "Static prototype ribbon, Design map and page-spec links. These review-only controls are not product UI.",
]

BOUNDARIES = [
    "This is a complete page-template plan and linked HTML/CSS design prototype, not a running media application.",
    "Each canonical title/profile/transfer reuses a template. Do not create a unique HTML file for every real catalogue item.",
    "Embedded player replaces the rejected episode grid. Fullscreen/PiP and audio/seek affordances are design states; no playable media or backend is loaded.",
    "HTML links navigate; native controls and details disclose content. Filters, playback, saving and acquisition are not implemented and cannot affect the app.",
    "No JavaScript, application imports, API calls, external fonts/CDNs, analytics, live credentials, real messages or model calls.",
    "Telegram, Gemini and metadata remain unconfigured on the household server. Movie/TV acquisition is explicitly unconfigured; sample local libraries do not imply providers exist.",
    "Viewing history, playback sessions, device pairing and some web setup flows require later backend/UI implementation; they are planned screens.",
    "Physical deployment, off-host/media backup choices and broad maintenance/adoption/retention remain documented follow-up work.",
    "No standalone Android/TV/desktop client screens in this website plan. Device support can expose future clients when actually implemented.",
]
