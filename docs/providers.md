# Provider validation

Initial assessment: 23 November 2026; updated 24 November for Milestone 1.8. Network success establishes connectivity, not permission to acquire media. Milestone 1.1 fetched no provider media. The later user-authorized AniLiberty test successfully downloaded one reviewed episode through the app; see [the integration guide](aniliberty.md) and [live evidence](evidence/aniliberty-live-download.json).

## Release providers

| Provider | Contract and technical evidence | Authentication and limits | Acquisition decision |
|---|---|---|---|
| AniLiberty / AniLibria | Implemented `aniliberty_v1` using the current public OpenAPI. A reviewed release, episode and selected torrent file were resolved and imported by the worker. Publisher voice credits, block flags and metainfo identity are checked. | The reviewed release and torrent endpoints work without a credential. Global published rate-limit ceiling remains unverified; bounded paced polling and backoff apply. | Enabled for the reviewed household selection after checking publisher rules, explicit source permission and the user's requested live test. No mandatory post-completion seeding rule was found. Coverage is one selected episode, not unrestricted catalogue acquisition. |
| SHIZA Project | Official website has release/catalogue, schedule and torrent sections. Supported public API and RSS contract not verified. | Account access requirements, quotas, and integration authorization unresolved. | Disabled. Metadata/availability use also needs compatible terms. |
| AniDUB | Russian group's official site links catalogue, app and tracker. Do not confuse it with unrelated English-dub tracking services sharing the name. | Public API/RSS, credentials, quota and supported automation contract unresolved. | Disabled pending supported access and permission. |
| AnimeVost | Official catalogue, episode updates and schedule are visible. No supported public acquisition API established. | Authentication, quotas and automation permission unresolved. | Disabled. A browser player is not a supported download API. |

Sources: [AniLiberty OpenAPI](https://api.anilibria.app/api/docs/v1/), [SHIZA Project](https://shizaproject.com/), [AniDUB](https://anidub.com/), [AnimeVost](https://animevost.org/).

The machine-readable [provider probe](evidence/provider-probe.json) records the OpenAPI hash and field names, not catalogue descriptions or signed download URLs. The global security declaration and observed unauthenticated status access must both inform adapter tests.

Broad catalogue coverage is not yet established. The live test covers one older series' first episode. Ongoing, split-cour, special and movie selections need further bounded evaluation. A general film/TV acquisition provider has not been selected; TMDB does not supply media downloads.

All automated acquisition must satisfy the approved torrent policy: no scheduled post-completion seeding. Providers requiring continuing seeding cannot silently override that policy.

## Metadata providers

| Source | Evidence and use | Remaining prerequisite |
|---|---|---|
| Kitsu | One bounded public catalogue request succeeded using `Accept: application/vnd.api+json`. Returned fields included titles, synopsis and episode count. No catalogue prose was persisted. | Review current usage/caching/attribution terms and broader field quality before enabling routine synchronization. One synopsis does not prove completeness or its language for every record. |
| Official MyAnimeList API | Candidate alternative to evaluate directly. | API registration/access, current terms and required field coverage. No credentialed request was made. |
| AniList | Published terms restrict competing non-complementary list/tracker services and mass collection. | Clarify suitability before using it as a metadata source for this application. Household use is not assumed to settle the restriction. |
| Jikan public API | Maintainer says the public service was discontinued on 1 October 2026. | Excluded. Self-hosting would be a separate dependency/scope decision. |
| TMDB | Proposed movie/TV metadata source, currently disabled. | User explicitly chose to leave it disabled on 24 November rather than require a credential. No replacement metadata service was enabled implicitly. |

Sources: [Kitsu API contract](https://hummingbird-me.github.io/api-docs/), [Kitsu terms](https://kitsu.app/terms), [official MAL API reference](https://myanimelist.net/apiconfig/references/api/v2), [AniList terms](https://docs.anilist.co/guide/terms-of-use), [Jikan maintainer announcement](https://github.com/jikan-me/jikan-rest/issues/613), [TMDB FAQ](https://developer.themoviedb.org/docs/faq).

The initial Kitsu request used a generic JSON Accept header and returned 406. The corrected [Kitsu probe](evidence/kitsu-probe.json) returned 200 with the documented media type. Its response used `max-age=0, private, must-revalidate`; this must not be treated as permission for indefinite storage. Source-specific retention and terms remain a separate decision.

## Adapter requirements

An adapter declares search, details, episode availability, DUB evidence, candidate resolution, feed and health capabilities independently. Unsupported operations return an explicit unsupported result.

Use timeouts, bounded responses, backoff with jitter, `Retry-After`, per-provider concurrency limits and conditional requests where supported. Do not invent published quota numbers. Preserve source identifiers and observations separately from canonical identities; unknown DUB or episode evidence remains unknown.

Permission records need the source, intended operation, basis, relevant terms/evidence URL, review date, and applicable restrictions. Acquisition defaults to disabled. Do not automatically follow a newly advertised mirror into an unrestricted download allowlist.

## Permitted test data

Milestone 1.6 implements `manifest_v1`, the application's own documented contract for explicitly configured owned/licensed/permission-reviewed sources. Its fixture server publishes original generated media and release observations. It is not an AniLiberty or other named-site adapter. Fresh-install defaults remain `provider_origins = []` with no feeds or enabled acquisition. The current household instance has one explicitly configured AniLiberty feed and a completed episode. See the [tracking guide](tracking.md) for the permission record and strict manifest contract, and [AniLiberty configuration](aniliberty.md) for the live opt-ins.

The official [AniLibria documentation repository](https://github.com/anilibria/docs) labels its older API versions deprecated and points to the current V1 documentation. Milestone 1.6 did not connect a live release source. The Milestone 1.8 review used the current contract, [publisher rules](https://aniliberty.top/rules), actual block flags and a bounded explicit selection. Other named-provider prerequisites above remain open.

Use locally generated video patterns, tone audio tracks and original subtitle text. The preflight generator creates a private torrent with no tracker and never starts a peer session. This provides authorized test data without relying on availability or rights for a commercial title.

Tone language tags deliberately test metadata parsing only. Later matching and DUB tests must include contradictory evidence and real, permitted spoken-language samples before claiming speech identification.
