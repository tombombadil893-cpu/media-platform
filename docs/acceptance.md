# Backend acceptance and operator checks

End-to-end acceptance verifies a complete user workflow through the running API and background worker. It complements the isolated regression suite: a policy evaluator passing by itself does not establish that provider polling, authorization, durable jobs, media verification and import work together.

For application 0.12.0's optional chat/assistant workflow, see [Phase 2 acceptance and connection operations](phase-2-acceptance.md). The [Phase 2 coverage review](phase-2-coverage.md) lists original requirements that remain open. The backend-only demonstration below remains useful for longer provider/worker observation.

## Repeat the isolated demonstration

From PowerShell in the repository, run the installed release against a **new disposable database**:

```powershell
wsl.exe -d MediaPlatform-Dev -u media-dev -- /opt/media-platform/current/venv/bin/python tools/acceptance_platform.py --output docs/evidence/acceptance-repeat.json
```

The default run includes ten minutes of unattended checks, plus setup, recovery, scanning and restoration. It uses two accounts with different preferences, a generated four-second video/tone fixture, and a local permission-reviewed `manifest_v1` fixture server. It does not connect to AniLiberty or download another real episode. The tone's language tag tests policy and stream binding, not Russian speech.

The helper bootstraps an initial administrator and enrolls private storage using the same local services as the CLI. It then creates accounts, profiles, canonical identities, mappings, permissions, policies and watches through actual HTTP requests. The API and worker are independent installed-wheel processes. Database reads verify outcomes; the helper does not mark jobs completed, force provider polling timestamps, or directly import media.

The demonstration checks:

1. An announced release does not start a download. A subsequent available release is polled and downloaded automatically under an explicitly opted-in profile.
2. Killing the worker parent during a durable HTTP checkpoint stops its child. A new worker recovers the expired lease, sends an actual HTTP Range request, verifies/decodes the complete file and imports it once.
3. A second account's preferred-only DUB policy refuses an unavailable group. Cross-profile transfer, asset, policy, watch and notification access is rejected.
4. An HTTP 503 provider outage leaves the API and existing library usable. Polling recovers through normal backoff. Repeated conditional responses and tracker reconciliations do not duplicate transfers, assets or notifications.
5. Restarting API/worker preserves login sessions and completed history. A scan submitted through the API reports healthy media.
6. A quiesced metadata bundle restores into a separate empty database. Profiles, policies, completed transfer history, notifications and read markers match exactly. Saved sessions are revoked, feeds/watches disabled and runnable jobs cancelled. Fresh login and preference retrieval work through a separate restored API; no restored worker is started.
7. Private source query values do not appear in API responses. Those values, passwords and raw session tokens are absent from application logs and inspected job, audit, notification, plan and candidate metadata.

All runtime files stay below `/home/media-dev/media-platform-acceptance/run-*`, with private directory/file permissions. PostgreSQL uses a private Unix socket and no TCP listener; API ports are temporary loopback ports. The helper strips ambient application settings and never loads `/etc/media-platform/config.toml`. It stops its own processes in cleanup and retains private logs/fixtures for diagnosis. A failed run returns a nonzero exit and marks the evidence failed. Never publish private run directories or backup contents.

`--unattended-seconds` can extend the observation period; the minimum is 300 seconds. A ten-minute pass is a bounded development observation, not an overnight, week-long or physical-server reliability claim. Keeping the test process alive keeps the WSL session occupied; Windows sleep or shutdown can still interrupt it.

## Check the installed household app

These checks read the existing installation and acquire no media:

```powershell
wsl.exe -d MediaPlatform-Dev -u root -- /opt/media-platform/current/venv/bin/python tools/check_services.py --output docs/evidence/services-repeat.json
wsl.exe -d MediaPlatform-Dev -u root -- runuser -u media-platform -- env MEDIA_CONFIG=/etc/media-platform/config.toml /opt/media-platform/current/venv/bin/python tools/check_aniliberty_install.py --output docs/evidence/household-preserved-repeat.json
wsl.exe -d MediaPlatform-Dev -- systemctl status media-platform-api media-platform-worker media-platform-backup.timer --no-pager
```

The preservation helper checks the previously authorized episode's file hash, verification receipt and torrent cleanup. It also compares installed package files with this checkout, so it should fail if source changed without rebuilding. The service checker must **not** use `--exercise-recovery` on a populated household installation; fault injection belongs in disposable acceptance databases.

The API remains at `http://127.0.0.1:8765`. Readiness is available at `/health/ready`; authenticated operations require a revocable login. Existing household credentials are kept privately in `/var/lib/media-platform/live-test/credentials.json`. Do not paste them into chat, logs, evidence or the repository. There is no graphical library or playback client in Phase 1.

## Recovery and daily operation

If a transfer is interrupted, first restore its storage and network availability, then inspect its state. A worker restart recovers eligible durable jobs; manually paused/cancelled work is not permission to queue another copy. Preserve staging after verification/import failures. Do not delete media, reset queue rows or re-enroll a changed mount to make an error disappear. The [download guide](downloads.md) and [torrent guide](torrents-and-batches.md) describe pause/resume and owned-data cleanup.

Use the [operations guide](operations.md) for schedules, rate caps, scans, backup verification, separate-database restore and compatible rollback. Inspect the backup timer's **last successful execution**, not just whether it is enabled. WSL can stop while Windows is idle; a persistent timer catches up after restart but does not wake the PC. Local metadata bundles exclude media and do not protect against loss of the host disk.

## Acceptance still required on the production server

When the HP ProLiant is available, record the actual storage controller, disks, filesystems, free space, CPU capabilities, network and backup destination. Validate native installation, service startup after a physical reboot, interrupted downloads, missing mounts, library scans, expected concurrent load and restoration from a separately protected backup. Test an appropriately long unattended period on that host. WSL results cannot establish those properties.

AniLiberty is currently the only named acquisition adapter and operates on an explicitly reviewed episode/torrent-file selection. The local manifest fixture is not an additional anime website. TMDB remains disabled at the user's request; optional Gemini, broader named-provider coverage, automatic adoption of manually copied files, off-host/media backup policy and later graphical clients remain separate outstanding work. The [roadmap](roadmap.md) records phase approval boundaries.

## Sequential batch acceptance

Run the installed multi-worker sequence helper as the development user:

```powershell
wsl.exe -d MediaPlatform-Dev -u media-dev -- /opt/media-platform/current/venv/bin/python tools/acceptance_sequences.py --output docs/evidence/sequences-repeat.json
```

It creates two distinct original media files and an isolated PostgreSQL cluster, reviews/accepts a two-episode batch, pauses/resumes episode one, kills only its own workers, and verifies that episode two's first network request follows episode one's committed import. It verifies both hashes/decodes and restores its own metadata bundle into another database to check saved order and suspension. Run the existing combined Phase 2 helper alongside the targeted regression suite for chat/authorization coverage. Neither helper uses household media or external integrations. See the [Milestone 2.6 report](milestone-2-6.md).

## Guided chat batch acceptance

```powershell
wsl.exe -d MediaPlatform-Dev -u media-dev -- /opt/media-platform/current/venv/bin/python tools/acceptance_guided.py --output docs/evidence/guided-repeat.json
```

This helper uses the installed wheel, an isolated database, a local simulated Bot API and two original generated files. It navigates actual callbacks, chooses a release, reviews a batch, restarts the bot before confirmation, repeats confirmation, and then exercises the sequence helper's multi-worker download/pause/crash/import/restore checks. Restored menu capabilities and outgoing keyboards must be cleared. No household integration or media is used. See the [Milestone 2.7 report](milestone-2-7.md).

## Current pre-UI acceptance

The current release is 0.15.0 / `0017_transfer_notices`; [Milestone 2.8](milestone-2-8.md) records 441 full-suite tests, installed pre-UI and combined chat/assistant workflows, isolated live metadata contract smoke and actual household backup restoration. Run `tools/acceptance_pre_ui.py` with installed Python as `media-dev` in the explicitly selected development distribution. It uses disposable PostgreSQL, original generated media and local simulated metadata/Bot/Gemini services. Production hardware and real bot/model accounts remain untested; consult the current [coverage review](phase-2-coverage.md).
