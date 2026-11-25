# Milestone 1.3 — catalogue and matching

Completed and validated on 23 November 2026 in Ubuntu 26.04.1 under `MediaPlatform-Dev` WSL 2. Application version `0.2.0` and schema `0002_catalogue` are installed as the existing native API and worker services. The unavailable Gen8 server remains unvalidated. The next milestone is 1.4, policies and plans.

## Delivered behavior

- Stable canonical title, part and episode identities; multilingual aliases and namespaced external IDs.
- Explicit separation of seasons, split cours, movies, OVAs, ONAs and specials, including local versus absolute episode numbering.
- Indexed local alias search with explained suggestions. Ambiguous names and conflicting IDs/hints require review; fuzzy matches never become silent confirmations.
- Bounded source observations with immutable revision history, duplicate replay protection and rejection of older conflicting snapshots.
- Persistent manual title and episode corrections, version checks and stale-decision detection when source identities or numbering change.
- Full English synopsis selection across reviewed candidates, with attribution and source provenance. Language labels alone never publish text; explicit reveal provides spoiler protection.
- Administrator review APIs and local catalogue create/import/search/resolve commands. Household members can read canonical metadata; raw source evidence and mutations remain administrative.

The [catalogue guide](catalogue.md) describes contracts, endpoints, numbering, review flows and limits. [Original fictional fixtures](../tests/fixtures/catalogue/title.json) exercise the implementation without importing live-provider data.

## Validation evidence

| Check | Result | Evidence |
|---|---|---|
| Combined regression suite | **52 passed in 86.45 seconds**, including the 25 foundation tests | [Tests](evidence/catalogue-tests.json) |
| Migration compatibility | Existing foundation account preserved; schema comparison and disposable upgrade/downgrade/re-upgrade passed | [Tests](evidence/catalogue-tests.json) |
| Multilingual identity | English, Japanese, romanized Japanese and Russian aliases resolve to the same canonical title; Unicode marks and sequel numbers remain distinct | [Tests](evidence/catalogue-tests.json) |
| Duplicate/conflicting evidence | Concurrent duplicate creation, external-ID conflicts, same-name ambiguity, format/year/part conflicts and cross-title targets checked | [Tests](evidence/catalogue-tests.json) |
| Episode distinctions | Split-cour local ambiguity, absolute numbering, fractional special labels, standalone OVA/ONA/movie/special formats and stale mappings checked | [Tests](evidence/catalogue-tests.json) |
| Persistent corrections | Saved corrections survive a new database connection and description refresh; changed identity/numbering and stale writes require review | [Tests](evidence/catalogue-tests.json) |
| English synopsis selection | Pending/non-English text suppressed, mislabeled Cyrillic text rejected, full text/attribution retained, longest reviewed candidate selected with fallback and refresh invalidation | [Tests](evidence/catalogue-tests.json) |
| API and CLI | Authenticated review workflow and permissions passed; real CLI child processes created, imported, searched and resolved fixtures in the disposable database | [Tests](evidence/catalogue-tests.json) |
| Static/package checks | Ruff passed; mypy passed for 17 modules; all 23 installed package files match source; unchanged foundation migration verified; dependencies and OpenAPI generation passed | [Package checks](evidence/catalogue-checks.json) |
| Native upgrade | Built wheel installed; API ready as 0.2.0; both services active under the unprivileged service account | [Installation](evidence/catalogue-install.json), [services](evidence/catalogue-services.json) |
| Existing development data | User/job/profile counts preserved; the prior completed diagnostic remains; no fictional catalogue records or default login installed | [Package checks](evidence/catalogue-checks.json), [services](evidence/catalogue-services.json) |
| Pre-upgrade backup | Private PostgreSQL archive created and archive listing read successfully | [Backup record](evidence/catalogue-backup.json) |

The backup's archive listing was checked; a full restore exercise was not performed in this milestone. Backup/restore acceptance remains Milestone 1.9. The production migration only adds catalogue structures and the database-local trigram extension; `0001_foundation` remains byte-for-byte unchanged.

## Boundaries that remain

This is the local catalogue/matching layer, not a live provider integration or downloader. No live metadata catalogue or media was fetched. Public provider access still does not establish reuse/acquisition permission. The installed catalogue remains empty until permitted records are deliberately added.

English review requires a human assessment. The script check catches predominantly non-Latin text but cannot distinguish every Latin-script language or establish plot accuracy. Similarity is a suggestion mechanism, not identity proof. New external-ID proposals also require a persisted source confirmation before episode mapping or synopsis publication.

Observations are complete bounded snapshots, not pagination patches; future adapters must honor that contract. More advanced metadata enrichment, provider refresh policies, automated language verification, Gemini assistance and operational retention remain later work. Future download planning must act only on current confirmed mappings and retain their versions.

The approved torrent removal policy is unchanged and awaits Milestone 1.7. Physical server/storage/network validation remains open. Phases 2 and later are not authorized by this milestone's completion.
