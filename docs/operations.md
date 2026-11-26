# Scheduling, storage reconciliation and recovery

Milestone 1.9 adds operational controls to the native Ubuntu backend. These are local configuration, CLI and authenticated admin API features; no graphical client is required. Defaults retain immediate downloads, unlimited bandwidth and two admitted download jobs. Existing source permissions and per-profile authorization still apply.

## Download windows and bandwidth

Configure `[download_operations]` at the **end** of `/etc/media-platform/config.toml`; the [complete example](../deploy/config.example.toml) shows valid TOML placement. Restart both API and worker after changing it so all processes use the same policy. For example:

```toml
[download_operations]
timezone = "Europe/London"
paused = false
max_concurrent = 2
download_bytes_per_second = 0
upload_bytes_per_second = 0
windows = [{ weekdays = [0,1,2,3,4,5,6], start = "23:00", end = "07:00" }]
bandwidth_windows = [{ weekdays = [0,1,2,3,4,5,6], start = "06:00", end = "23:00", download_bytes_per_second = 4194304, upload_bytes_per_second = 524288 }]
```

Weekdays run Monday=0 through Sunday=6. The overnight window belongs to its starting day; ends are exclusive. Empty `windows` means immediate downloads at any time. `paused=true` holds all new network acquisition. Existing individual pause/cancel controls remain available, and per-title `download_priority` controls queue order.

The schedule evaluates actual UTC instants in an IANA zone. Both occurrences of a repeated autumn hour can permit traffic; a nonexistent spring hour cannot invent a start. The next-opening preview walks real UTC minutes. A window closure checkpoints HTTP bytes or stops/flushes the native torrent engine, then leaves the transfer queued with `schedule_wait`. It does not consume a failure retry. Provider polling, scans and torrent cleanup remain eligible outside download windows. Verification already in progress can finish. Queued download recovery observes the current admission window.

Rates are **bytes per second**, with zero meaning unlimited and positive values at least 1024. Overlapping rate windows use the strictest positive cap. Fixed shares divide a global payload budget by `max_concurrent`; idle shares are not borrowed. For a 4 MiB/s cap and two admitted downloads, each gets at most 2 MiB/s even when only one is active. PostgreSQL serializes admission across workers sharing this configuration. Protocol overhead and kernel/native buffering are outside the payload budget; this is not a router-level instantaneous traffic cap. Native limits also apply to LAN/loopback peers. The older `torrent_download_limit` remains an additional per-transfer ceiling. Upload limits apply during active torrent downloading; post-completion seeding remains disabled.

Inspect the effective schedule using authenticated admin `GET /api/v1/operations/downloads` or:

```bash
sudo -u media-platform env MEDIA_CONFIG=/etc/media-platform/config.toml \
  /opt/media-platform/current/venv/bin/media-platform download-schedule
```

## Library rescanning and storage health

`POST /api/v1/operations/scans` queues a durable admin-only scan; overlapping requests reuse a pending scan. `GET /api/v1/operations/scans` lists receipts and `GET /api/v1/operations/scans/{id}` returns findings. The local equivalent is `media-platform scan-library` under the service account/configuration shown above.

Known assets are hashed and classified as healthy, missing, corrupt or unsafe. Content locks avoid racing imports; busy assets are reported without changing their last health state. Root identity/marker checks distinguish a missing mount from missing files. Scans record timestamps, not a continuous filesystem guarantee. A changed/missing asset is unavailable through the asset API and monitored episodes show `library_attention_required` if no retained healthy version remains. The app does not silently redownload or delete it.

Manually added files and nested private folders are inventoried without following links. Unmanaged files receive hashes and a matching known asset ID when their bytes match. Their names do not establish episode identity or DUB evidence, and inventory does not imply full media decoding. They remain in place for explicit review; automatic catalogue adoption is not implemented. Scan traversal is limited to 50,000 entries and ten directory levels, with the first 1,000 findings retained and an explicit truncation flag. No scan deletes files.

`GET /api/v1/operations/storage` or `media-platform storage-status` reports enrolled-root health, free space, outstanding reservations, managed library bytes and low-space warnings. Shared-filesystem reservations are conservative and are not added as separate physical usage totals.

## Private metadata backups

The root-only command quiesces the API and worker, creates a consistent PostgreSQL custom-format archive, copies configuration and referenced private source/resource descriptors, checks archive readability and hashes every bundled file. It restarts only services that were active before the backup. A maintenance lock serializes backups with installation/rollback.

```bash
sudo /opt/media-platform/current/venv/bin/media-platform-backup create
sudo /opt/media-platform/current/venv/bin/media-platform-backup verify /var/backups/media-platform/backup-TIMESTAMP-ID
```

Bundles are root-only directories under `/var/backups/media-platform`, with files mode 0600. They include accounts/password hashes, profiles, watches, DUB/quality rules, catalogue, history, database schema, private configuration and available source descriptors. New releases also retain their application wheel, dependency lock and release receipt for the bundle. **Ordinary backups exclude library media, partial media and torrent resume payloads.** Missing/expired resource descriptors are counted; obtaining fresh source authorization/resources can be necessary after restore. An incomplete backup keeps its private `incomplete-*` directory and is not presented as a completed bundle.

`media-platform-backup.timer` schedules metadata backups at **03:15 Europe/London**, with up to five minutes of randomized delay. `Persistent=true` catches a missed scheduled run when systemd next activates the timer. Each backup briefly stops the API/worker; transfers retain their existing durable recovery behavior. Backups are local, unencrypted and are not automatically deleted. Copy verified bundles to a separately protected backup destination for protection from host/disk loss. Media needs a separate backup policy.

```bash
sudo systemctl enable --now media-platform-backup.timer
systemctl list-timers media-platform-backup.timer
journalctl -u media-platform-backup.service
```

The installed milestone report records whether the timer was enabled and its actual acceptance outcome. WSL must be running for services/timers to execute; this is not a Windows wake-up task. Persistent timing does not establish physical-server boot acceptance.

## Restore into a separate database

Use the **matching application version and schema** recorded in the bundle. Verification is integrity checking of a trusted local backup, not authentication of an arbitrary third-party SQL archive. The restore command refuses an occupied target, never supplies PostgreSQL `--clean`/`--create`, and does not change the running app's configuration or database.

```bash
sudo -u postgres createdb --owner=media-platform media_platform_restored
sudo /opt/media-platform/current/venv/bin/media-platform-backup restore-database \
  /var/backups/media-platform/backup-TIMESTAMP-ID --database media_platform_restored
```

The archive restore uses PostgreSQL's single-transaction/error-stop mode. Afterwards, a quarantine transaction revokes sessions, disables feeds/watches, cancels runnable jobs, pauses unfinished transfers, invalidates unused plan authorizations and marks assets unchecked. Saved profile/DUB preferences and completed history remain. No restored worker is started. If any step fails, keep that separate target offline and investigate; do not activate it as the household database.

For activation on a replacement host, stop the API/worker, restore the saved configuration into a **separate local draft**, and review its database and storage paths. Restore media separately. Create the final storage directories as private `media-platform:media-platform` directories (0700); restore referenced descriptor files from the validated bundle as service-owned 0600 files. Do not copy unknown executable content or overwrite another live installation. The bundle's database retains the original storage root IDs and markers.

With `MEDIA_CONFIG` pointing to the reviewed draft and separate restored database, run as the service account:

```bash
/opt/media-platform/current/venv/bin/media-platform reattach-storage library
/opt/media-platform/current/venv/bin/media-platform reattach-storage staging
/opt/media-platform/current/venv/bin/media-platform storage-status
```

Reattachment refuses queued/running work, validates root ownership, verifies every known library file against its saved hash, preserves root IDs and binds the new filesystem identity. It creates a missing marker only after verification and rejects a conflicting marker. Missing media is refused unless the operator explicitly supplies `--allow-missing`, which records those assets as missing. Corrupt media is always refused. This explicit local recovery path is never invoked by a worker or API request.

Only after review should the operator activate the draft configuration, start services, scan the library, sign in again and selectively re-enable reviewed feeds/watches. Previously unfinished downloads may need partial-state discard, fresh resources and a new authorized plan; restoring metadata does not recreate omitted partial files. The acceptance helper `tools/check_operations_restore.py` exercises a fresh isolated PostgreSQL cluster without switching the household app.

## Upgrades and rollback

Build the pinned wheel and run the native installer after validation. The installer preserves configuration/data, applies packaged migrations and switches an atomic release symlink. Releases retain their wheel and service units. Back up before migrations.

`tools/rollback_native.py --release HASH` reviews an installed release against the current database and configuration; `--apply` performs a compatible code/service switch and checks readiness. A failed readiness check attempts to restore the previous release. Rollback never edits the database. **A schema mismatch is refused**; restore a matching application/database backup into a separate target instead. Populated operational scan history also prevents a lossy schema-0009 downgrade. Review version-specific migrations and the milestone evidence before choosing a recovery path.

Primary implementation references: [Python 3.14 zoneinfo](https://docs.python.org/3.14/library/zoneinfo.html), [PostgreSQL 18 pg_restore](https://www.postgresql.org/docs/18/app-pgrestore.html), [libtorrent bandwidth settings](https://www.libtorrent.org/reference-Settings.html). The installed native binding remains the separately validated 2.0.12.0 build.

Phase 2 adds an optional Telegram worker. Native maintenance also quiesces it when active, starting or reloading, and preserves its prior active state. Restores suspend bot states before network access, revoke bindings and drop unsent chat work. Separately managed Telegram/Gemini credential files are excluded from metadata bundles. See the [integration guide](integrations.md) for explicit restore review and fresh profile linking; both household connections remain unconfigured until the user chooses to connect them.

Application 0.11.0/schema `0011_assistant` also suspends new assistant requests on restore and invalidates all prior proposals. Review the connection and reactivate it through the administrator endpoint described in the [assistant guide](assistant.md), then make a new explicit request. Restored requests never resume themselves. Pending Telegram assistant input can be present in private database backups until it is processed or dropped; credential files remain separately managed. Populated assistant tables refuse a lossy downgrade, so use matching application/database bundles for recovery.

Application 0.13.0/schema `0013_sequences` adds [sequential batch admission](sequential-downloads.md). The earliest unfinished episode gates other downloads for that profile/title; unrelated titles/profiles can use the other global slot. Global concurrency and fixed bandwidth shares are unchanged. Waiting behind a predecessor consumes no queue attempts. Restore preserves order and shared references but suspends sequential receipts; there is no automatic or API unsuspend operation. Review restored work and create a fresh reviewed request after normal recovery. Populated sequential history refuses lossy downgrade.

Application 0.14.0/schema `0014_guided_chat` invalidates all guided menus on restore by clearing token hashes/options/results and outgoing keyboards. Populated menu history refuses a lossy downgrade. Pending chat keyboards in private metadata backups contain short-lived capabilities, so protect those bundles as before. Normal maintenance still preserves the disabled household Telegram worker.

## Pre-UI schema and notifications

Application 0.15.0/schema `0017_transfer_notices` adds metadata-preview approvals, reviewed metadata documents, channel preferences and transfer-notice receipts. Restore clears all preview contents/expiry and old menus, retaining reviewed documents, notification preferences and duplicate-prevention receipts under the existing revoked/suspended authority. The upgrade seeds historical terminal transfer receipts without emitting old completion notices. [Milestone 2.8](milestone-2-8.md) includes both populated fixture restore and actual household metadata-bundle restore. Broad retention and automatic adoption of unknown files remain the documented maintenance backlog.
