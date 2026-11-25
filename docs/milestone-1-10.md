# Milestone 1.10 — Installed backend acceptance

The implemented backend **passes Milestone 1.10 development acceptance on 25 November 2026**, using installed application **0.8.0**, schema **0009_operations**, in the `MediaPlatform-Dev` Ubuntu WSL distribution. The full demonstration passed in **772.96 seconds**, including **600 seconds of unattended observation**. This milestone adds a repeatable installed-wheel demonstration and operating documentation. Application source, schema and household settings are unchanged. The deferred scope listed below remains open.

## Evidence

| Check | Result | Evidence |
|---|---|---|
| Complete HTTP/API/worker workflow | **Passed**: announcement, automatic acquisition, parent crash, Range resume, full decode/import, profile isolation, provider outage, unattended polling, restart, scan and separate restore | [Integrated run](evidence/milestone-1-10-end-to-end.json) |
| Ten-minute unattended observation | **44 health/duplicate checks**, eleven provider requests including eight conditional 304 responses; outage recovered through normal backoff; exactly one transfer, one asset and nine legitimate notifications | [Integrated run](evidence/milestone-1-10-end-to-end.json) |
| Installed-wheel harness/static checks | Ruff and formatting pass; module loads from the installed release; harness SHA-256 matches the completed run | [Static receipt](evidence/milestone-1-10-static.json) |
| Native torrent faults and backup regression | **11 passed in 54.16 seconds**; real torrent child/parent crash recovery, completion pause ordering, tracker constraints and backup validation; one existing native-binding deprecation warning | [Focused tests](evidence/milestone-1-10-native-recovery-tests.json) |
| Schema compatibility | Upgrade preserves earlier foundation/catalogue/planning/storage fixtures; no schema drift; disposable migration round trip passes | [Migration checks with focused tests](evidence/milestone-1-10-native-recovery-tests.json) |
| Installed services and account boundaries | API/worker active and enabled, unprivileged database role, localhost listener, unauthorized admin requests rejected | [Services](evidence/milestone-1-10-services.json) |
| Real Russian-DUB episode preserved | File checksum matches; prior full-decode receipt and stopped/imported/cleaned ordering retained; owned torrent data removed; all **62 installed package files** match source | [Household preservation](evidence/milestone-1-10-household-preserved.json) |
| Missed backup schedule catches up | WSL was stopped overnight. Persistent timer ran at **12:49:59 GMT** after startup; bundle created **12:50:01 UTC**, ten files verified, zero missing descriptors, no media included; source services restarted | [Backup catch-up](evidence/milestone-1-10-backup-catch-up.json) |
| Latest actual household backup restores | Restored into a fresh isolated cluster; one account/profile, two policies, one asset, zero watches/runnable jobs; constraints valid; source DB unchanged; temporary cluster stopped | [Household restore](evidence/milestone-1-10-household-restore.json) |
| Final installation/documentation check | Household account/profile/asset/completed-transfer counts unchanged, zero watches; API/worker/backup timer active; temporary test PostgreSQL stopped; harness evidence hashes agree; eight documentation files have valid local links | [Final checks](evidence/milestone-1-10-final.json) |

The prior full **269-test** regression baseline is the unchanged application's [Milestone 1.9 evidence](evidence/milestone-1-9-tests.json), recorded on 24 November. It was not rerun or relabelled as a new 280-test suite. The eleven checks above are a targeted rerun of existing tests, complemented by the new real-process demonstration.

The isolated demonstration killed the worker parent after a **524,288-byte durable checkpoint**. Its child stopped; a newly started worker recorded an expired attempt followed by a successful attempt, sent a Range/If-Range request, and imported the fully decoded **7,964,730-byte** generated file. A separate preferred-only profile refused the unavailable DUB group, and cross-profile reads/read-marker changes were rejected. Each profile received one outage notification; subsequent polls did not repeat it.

After an API/worker restart, the saved session and completed history remained usable. The API-requested scan found one healthy asset and deleted zero files. An eight-file metadata bundle restored two accounts/profiles, both policies, both watches and the asset into a separate empty database; preferences, notifications/read markers and transfer history matched exactly. Restored automatic work was disabled, an old bearer token was rejected, and a fresh login read the original preferred-only policy. Logs and inspected metadata passed secret-redaction checks. All temporary API/worker/provider/PostgreSQL processes were stopped after the run.

## Reproduction and operating documentation

Use the [acceptance guide](acceptance.md) for the installed-wheel command, fixture boundaries, household read-only checks and production-server prerequisites. The new helper is [acceptance_platform.py](../tools/acceptance_platform.py). It creates a private Linux work directory and isolated PostgreSQL cluster, bootstraps local administration/storage, then uses HTTP for user configuration and workflow actions. Independent installed API/worker processes execute the work. Fixture database reads inspect outcomes; they never force queue completion or import media on behalf of the app.

Operational guides now point to the delivered AniLiberty, DUB-upgrade, torrent, scan and backup behavior. Older promises that these already-delivered features were future work were corrected. Automatic broad retention is explicitly still outstanding.

During harness development, the app correctly rejected a generated video whose H.264 colour metadata did not match the fixture's declared SDR properties. The fixture was corrected and given a preflight probe. The harness also distinguishes the two legitimate profile-specific provider-outage notifications from duplicated notifications. These were acceptance-fixture/assertion corrections; no application changes were required.

## Household state and remaining boundaries

The household still has the previously authorized **How to Keep a Mummy, season 1 episode 1**, with selected Russian audio. Its SHA-256 is `f83de7e0edf567fa10c39857e2845bfc144632bd0fa1d3ca1d93918dd57b189a`. No new real episode, household watch or automatic upgrade was configured for this milestone. Native torrent regression uses local generated fixtures; the integrated HTTP fixture's tone audio is not Russian speech. The real episode's DUB selection remains based on publisher attestation and matching stream language, not speech recognition.

The installed release remains `/opt/media-platform/releases/5d2c3fb9cd4ed20c`. Its API is `http://127.0.0.1:8765`. Daily backups are local metadata bundles, exclude media and have no automatic pruning. A stopped WSL distribution cannot perform an overnight run; the observed persistent-timer catch-up does not establish physical-server reboot reliability.

This acceptance covers the currently implemented backend. It does **not** close every item in the original project brief. The physical ProLiant deployment, a protected off-host backup destination/media backup policy, broader named-provider coverage, optional metadata/Gemini integrations, broad orphan/log/history retention and automatic adoption of manually copied media remain outstanding. TMDB stays disabled by the user's instruction. Graphical/playback clients and Phase 2 Telegram/Gemini integration require their separate approval. No later phase is included in this milestone.
