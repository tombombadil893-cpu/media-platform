# Catalogue and matching — Milestone 1.3

The catalogue is a shared metadata layer. User accounts, profile access and preferences remain separate. It runs locally without provider credentials, Gemini, a browser UI or network acquisition. All checked-in examples are original fictional fixtures.

## Identity model

Each canonical title has a stable UUID, display name, media kind (`anime`, `movie`, `tv`), format (`series`, `movie`, `ova`, `ona`, `special`) and optional year. Alternate names carry a language tag. A movie title uses movie format; a TV title uses series format. Anime can use any supported format.

Parts distinguish whole seasons, individual cours, movies, OVAs, ONAs and specials. A regular part has a positive season number. Whole seasons use part number 1; split cours use separate part numbers under the same season. The service rejects overlapping whole-season and cour structures within one season. Movies/OVAs/ONAs/specials use season 0 and their own numbered parts. A TV series permits seasons and specials; a standalone film has movie parts.

Episodes have stable UUIDs and positive local numbers within a part. Regular episodes may also have an absolute number unique across their title. Specials do not occupy that regular timeline. A provider label such as `12.5`, `SP01` or `01` is retained as source evidence and can map explicitly to a canonical episode; it is never silently converted into a regular episode. A movie part contains one item numbered 1.

External IDs are namespaced, for example `kitsu-anime`, `tmdb-tv` or `tmdb-movie`, to avoid collisions between different entity types. One `(namespace, external_id)` can point to one canonical title and optionally a part of that title. A conflicting ID aborts canonical creation atomically. Repeated canonical names with the same kind, format and year are flagged as possible duplicates; an administrator can explicitly allow a genuine homonym. Different years/formats may legitimately share names. No title merge or destructive catalogue deletion is implemented.

## Search and resolution

Stored aliases support English, Japanese, romanized Japanese and Russian without relying on transliteration. Unicode normalization handles compatibility characters, case and punctuation spacing while preserving digits, accents and Japanese voicing marks. Cross-language matches require an actual stored alias. Search uses indexed PostgreSQL trigram suggestions and returns bounded results with a `truncated` flag. The extension is installed by the catalogue migration in the application's database. [PostgreSQL 18 pg_trgm documentation](https://www.postgresql.org/docs/18/pgtrgm.html)

Resolution follows this order:

1. A saved manual confirmation or rejection takes precedence. Identity drift returns `stale_mapping` and retains the old decision for review.
2. Known external IDs identify a target. Disagreeing IDs or conflicting kind/format/year/part evidence produce `conflict`.
3. Exact aliases and similar titles produce candidates with reasons. Multiple viable exact aliases produce `ambiguous`. Similarity scores never confirm an identity.
4. Missing candidates produce `unmatched`.

`external_id` is an ID-based proposal, not a persisted confirmation of a new provider record. Source-title and episode mappings require explicit confirmation in this milestone. Episode suggestions require a confirmed, current title mapping and a declared local or absolute numbering mode. Local episode 1 in two cours remains ambiguous until a part is selected. Unknown or fractional numbering requires a manual mapping.

A stale result may contain the old target ID for review. Consumers must check the status and revisions; a non-null ID alone is not authorization to download. Future policy and transfer milestones must recheck those revisions when acting.

## Source observations and corrections

`ObservationInput` is an offline adapter boundary. It contains a provider slug, non-secret source ID, timezone-aware observation timestamp, titles and optional kind/format/year/part hints, external IDs, episode labels and synopsis candidates. It has no download URL, torrent, credential, command or free-form raw payload field. Unknown fields are rejected. It performs no HTTP requests and does not imply permission to use a live provider.

Every changed snapshot gets a monotonically increasing revision. Identical content is idempotent; reordering lists does not create a revision. The record retains the highest observation timestamp, and an older different snapshot cannot overwrite newer evidence. Historical snapshots remain available to administrators. The original source text is retained as evidence and is never automatically added to the verified alias list.

Snapshots are complete for that source record, not patches. They are bounded to 40 titles, 20 namespaced IDs, 200 episode entries and four synopsis candidates, with the API's overall 64 KiB request limit. A future adapter must choose a suitable source-record scope and handle pagination; it must not submit an incomplete page as a complete series snapshot. Per-part catalogue episode lists themselves are paginated and support longer catalogues.

Title mappings require the current observation revision and mapping version. Use version 0 for a first decision. Changing a title mapping advances its version and invalidates previous episode decisions. Episode decisions require both that mapping version and their own version. Reasons are retained for manual corrections; audit events record the target changes and versions. Old decisions are retained for review rather than overwritten by provider refreshes.

Title identity signatures include title names, kind, format, year, part hints and external IDs. Episode/synopsis additions do not invalidate a title mapping. A change to a particular episode's ID/number/kind/numbering mode invalidates that episode decision. A changed title identity makes the entire source mapping stale. A description-only refresh leaves identity decisions intact.

## English synopses

Source language labels are untrusted claims. Every new synopsis begins `pending`; it is not returned by the catalogue synopsis endpoint. An administrator must read the text and mark it `verified_english` or `rejected`. Review requires an English language tag and passes a conservative script check that rejects predominantly non-Latin text. That check is **not** a language detector: the reviewer must distinguish English from other Latin-script languages and verify factual accuracy.

Only reviewed English text from a current source snapshot with a current confirmed title mapping is eligible. The selector chooses the longest eligible text across sources, preserves the complete plain text and returns its attribution, source ID, provider, review date and observation revision. Missing eligible text returns `missing_verified_english`; Russian descriptions are not substituted or automatically translated. Changed text, language or attribution creates a fresh pending candidate. Identical previously reviewed content can retain its review across refreshes.

Synopsis text is hidden by default for spoiler protection. `GET /titles/{id}/synopsis?reveal=true` explicitly returns the full text. Search results contain no synopsis text. Administrators can inspect raw source candidates in the review endpoints, including non-English evidence; those endpoints are not the catalogue's display contract. Clients must render all metadata as text, never execute it or treat it as trusted HTML.

To correct an inaccurate synopsis, submit a corrected permitted source observation, confirm its title mapping, review the corrected English candidate and reject the inaccurate candidate. More provider-specific metadata quality policies and live adapters belong to later milestones.

## API additions

All routes below start with `/api/v1/catalogue` and require a bearer login. Reads of canonical metadata are available to household members. Source evidence, resolution review and all writes require an administrator. Existing API body limits, shared rate limits, request IDs and audit logging apply.

| Routes | Purpose |
|---|---|
| `POST /titles`, `GET /titles`, `GET /titles/{id}` | Create/list/read canonical titles |
| `GET /search?q=...` | Exact/fuzzy alias candidates; never auto-confirms |
| `GET` / `POST /titles/{id}/aliases`, `DELETE /titles/{id}/aliases/{alias_id}` | Inspect, add or remove verified aliases; primary alias is protected |
| `GET /titles/{id}/identities`, `PUT /identities/{namespace}/{external_id}` | Inspect and version-check external-ID associations |
| `GET` / `POST /titles/{id}/parts` | Season/cour/movie/OVA/ONA/special structure |
| `GET` / `POST /parts/{id}/episodes` | Canonical episode identity and numbering |
| `POST /observations`, `GET /sources` | Import a bounded snapshot or list observed records |
| `GET /sources/{id}/observations` | Immutable source revision history |
| `GET /sources/{id}/resolution`, `PUT /sources/{id}/mapping` | Explain and confirm/reject/correct title mappings |
| `GET /sources/{id}/episodes/{source_episode_id}/resolution` | Explain exact numbering candidates or saved mapping |
| `PUT /sources/{id}/episodes/{source_episode_id}/mapping` | Confirm/correct an episode mapping |
| `GET /sources/{id}/synopses` | Administrative raw candidate review |
| `PUT /synopses/{id}/review` | Version-checked human English review/rejection |
| `GET /titles/{id}/synopsis?reveal=true` | Full eligible English synopsis and provenance |

List endpoints accept `limit` (1–100) and `offset`; search accepts a limit up to 50 and reports truncation. Contract details are generated in local OpenAPI when API documentation is explicitly enabled. Example mapping request:

```json
{
  "state": "confirmed",
  "title_id": "<canonical-title-uuid>",
  "part_id": "<optional-canonical-part-uuid>",
  "version": 0,
  "observation_revision": 1,
  "reason": "Checked the provider record against the canonical title and cour"
}
```

Omit `part_id` or set it to null for a title-wide record. A `409` means the version, revision or existing identity conflicts; refresh and review before retrying. Sending `state: rejected` requires null title/part IDs. Reviewing or correcting metadata does not enqueue downloads.

## Local CLI and examples

New commands are `catalogue-create FILE`, `catalogue-import FILE`, `catalogue-search QUERY` and `catalogue-resolve RECORD_UUID`. They use the same service and schema validation as the API. File commands read one bounded JSON document and never fetch a URL. CLI operations trust the local OS service-account boundary; no API token is printed or persisted.

Input examples are [the fictional title](../tests/fixtures/catalogue/title.json) and [its source observation](../tests/fixtures/catalogue/observation.json). Do not import these into a real household catalogue unless you deliberately want demonstration records. The automated tests load them only into a disposable database.

Example read-only search inside Ubuntu, as root:

```bash
runuser -u media-platform -- env MEDIA_CONFIG=/etc/media-platform/config.toml /opt/media-platform/current/venv/bin/media-platform catalogue-search 'title or alias'
```

The installed catalogue starts empty. No default administrator is added. The [foundation guide](foundation.md) explains the hidden-password bootstrap command.

## Validation and deployment

Run `tools/test_foundation.py` with the development Python environment described in the foundation guide. It now exercises both milestones, creates a private PostgreSQL cluster on ext4, proves a foundation account survives the catalogue upgrade, compares the final schema to the models, tests migration reversal only in the disposable database and shuts that database down in cleanup.

The new schema revision is `0002_catalogue`, on top of the unchanged `0001_foundation`. Application version is `0.2.0`. Build and install the new wheel using the existing native installer, preserving configuration and existing data. A database backup must precede an upgrade of a used installation. Do not run the catalogue downgrade on live data: it removes the catalogue tables. The extension is retained on downgrade because it may be shared or pre-existing. Restoring an older code release alone does not undo a schema migration.

Production hardware validation, live provider permissions, download policy enforcement and media acquisition remain outside this milestone. The next step is Milestone 1.4, policies and plans.
