# Catalogue-first anime search

Application 0.20.0 / schema 0022_anime_discovery implements the user's approved 30 November search redesign. Search reads the household's persistent public-title cache and local library immediately. Uncached/stale queries refresh from Shikimori in the background, independently of acquisition providers and Gemini. The browser polls while that query is updating, then stops.

## Names and identity

Shikimori supplies Japanese/romaji, Russian, English and alternative names where available. The API's current fixed origin is https://shikimori.io: the previous shikimori.one endpoint was observed redirecting there during acceptance. Both metadata and artwork work through the existing pinned Linux transport. This adapter uses the public API without account credentials. See the [upstream API implementation](https://github.com/shikimori/shikimori/blob/master/app/controllers/api/v1/animes_controller.rb).

AnimeDiscovery records are public discovery evidence, not canonical catalogue titles. Search normalization tolerates punctuation/case and Russian ё/е. Local typo suggestions compare cached aliases; they never establish identity. Unknown titles still need the online metadata lookup. The index grows from searches and detail views rather than copying an entire external catalogue.

Provider matching compares complete aliases with explicit season/cour handling and rejects known format/year conflicts. It does not fuzzy-merge sequels, remakes or films. Unknown provider years require an explicit edition choice rather than automatic selection. Multiple editions remain individual choices. Existing current confirmed provider-ID mappings alone establish library Downloaded/Watched/Watchlist status; public title resemblance cannot claim ownership. The canonical player route is retained for linked library results.

The lookup sends the user's explicit title query to Shikimori. Gemini is absent from this search path. Synopsis publication remains governed by the existing reviewed-English contract; raw remote descriptions are not stored or displayed. No query, title alias, metadata record or provider check grants acquisition permission.

## Provider experience

Opening a discovery detail starts each configured provider check independently. Russian and romaji aliases are tried before an English fallback, with bounded requests and existing provider pacing/backoff. The page remains visible while slower sources run. Checking, no match, temporary outage, listed release and available episodes are distinct states.

Previously matched provider IDs are retained in the public cache and refreshed through their detail endpoint. Episode count, publisher DUB attestation, reported quality (when available), and check time are displayed. Unknown properties remain explicit. A saved per-profile preference supplies the initial selection; a late response cannot replace an open review. Explicit per-title choice remains available.

The selected provider creates only a session/profile-bound navigation snapshot. Full Series/From Episode/Watch still use the existing separate strategy review and confirmation. Changing provider can reuse an existing title strategy when the discovery entries include its current source. Existing mappings, source revocation, policy, media verification, transfer idempotency and restore protections remain in force.

## Persistence, bounds and operation

- anime_catalogue_enabled defaults to false. The user authorized enabling it on the household server for this release. Existing provider, Gemini and Telegram configuration is otherwise preserved.
- Metadata queries/details are cached for 24 hours; provider availability for five minutes; no-match results for one hour; errors for one minute. Reads may serve prior metadata during refresh.
- At most 32 background tasks run/wait per API process, with separate pools of two metadata and four provider operations. Identical keys coalesce; unrelated searches do not share the former whole-search lock. Shutdown cancels tasks and terminates their children.
- Metadata requests reserve a shared PostgreSQL pacing budget (two seconds between starts); network I/O occurs outside transactions in a bounded child, with eight-second transport and 20-second parent limits. Rate-limit backoff is retained. Only fixed metadata/artwork origins and paths are accepted, without implicit redirects.
- Search fetches up to 30 metadata results, returns bounded pages and compares typo candidates among up to 5,000 recent cached titles. It is not guaranteed to find every possible title or unofficial translation.
- Public cache rows and preferred providers survive restart and backup. They confer no executable authority; restore still suspends strategies and accepted jobs under the existing contracts. Cache population never creates canonical titles, mappings, watches, plans or transfers.

The legacy grouped-search endpoint remains for compatible clients. The website's normal anime/global search uses the new catalogue-first endpoint; movies/TV and local status filtering remain supported. Existing provider isolation/pacing is not bypassed to make results appear sooner.
