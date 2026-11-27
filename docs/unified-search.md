# Unified anime search — 0.17.1

The user's correction is implemented: one Search action combines known catalogue titles and AniLiberty matches in one grid. The separate provider-search button and second result section are removed. Exact reviewed identity links deduplicate titles before filters, sorting, counting and pagination; matching under an alternative provider name still retains the canonical title's Downloaded/Watched labels. Unmapped titles open the existing source review flow.

Downloaded is computed from the selected profile's healthy completed media. Watched remains independent of file availability. Current identity mappings and library flags are recomputed even when a short-lived provider metadata snapshot is reused. Source failure preserves available catalogue matches and shows a partial-results notice. The [web guide](web-client.md#unified-search) documents cache bounds, source pacing, input limits and authority.

| Verification | Result |
|---|---|
| Focused regression | [35 tests passed](evidence/unified-search-tests.json), including existing browser/acquisition checks and new merged pagination, alternate-name deduplication, missing-year metadata, watched retention, profile isolation, session revocation, changed mapping, source-failure and cache checks. Isolated PostgreSQL migration round-trip/schema drift also passed. |
| Build | [TypeScript build, Ruff and mypy passed](evidence/unified-search-build.json); frontend lint has zero errors and nine existing advisories. All 109 source/static files match the wheel and installed release byte-for-byte. |
| Browser | [Live installed search verified](evidence/unified-search-browser.json): three cards in one grid, one Downloaded badge, one result under the Downloaded filter, equivalent global search, correct new-title review navigation, no horizontal overflow or browser errors. Screenshot inspected and kept private; no live catalogue dump committed. |
| Installation | [0.17.1 running](evidence/unified-search-install.json) with the existing schema `0019_playback_preparation`. |
| Household preservation | [Configuration and existing state preserved](evidence/unified-search-household-preserved.json): one prior transfer/asset, no watches/batches and optional integrations still disabled/unconfigured. |

The first test run exposed a SQL type-inference edge case when all transient results had unknown release years. Explicit integer typing corrected it; all 35 tests then passed against the final code.

Installed at `http://127.0.0.1:8765`, release `/opt/media-platform/releases/0e1b9fd9f0a6b6f1`. Pre-update backup: `/var/backups/media-platform/backup-20261127T100126Z-166fa771`. Search only reads metadata; no media was acquired for this change.

Blank-query seasonal/popular browsing, artwork and richer filters remain subsequent catalogue work. New titles still require existing source/identity/acquisition review. Movie/TV acquisition and optional external integrations remain unconfigured. This is WSL evidence, not physical-server acceptance.
