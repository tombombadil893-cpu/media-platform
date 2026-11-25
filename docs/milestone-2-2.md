# Milestone 2.2 — Interactive acquisition

Application **0.10.0**, schema **0010_telegram**, is installed and passes development acceptance on **25 November 2026** in `MediaPlatform-Dev` WSL. **Telegram and Gemini remain disabled and unconfigured on the household installation.** No personal connection URL, token, chat destination or Gemini model was added. No real external message or new household media download was sent/queued.

## Delivered behavior

- Authenticated local catalogue search and live AniLiberty title discovery. Results retain separate title identities; only exact source IDs with current reviewed mappings link to local titles. Unmapped matches require operator review.
- Explicit season/cour/episode browsing, candidate options showing DUB/audio, quality, size and rejection reasons, and idempotent manual selections. Saved DUB/quality rules remain mandatory.
- Human-readable Telegram reviews with short-lived session-bound confirmation commands. Confirmation and download enqueue commit in one transaction using the existing policy, identity, permission, resource and storage checks. Repeated selections/confirmations, competing requests and process restart preserve an existing transfer, including paused/cancelled/failed work.
- Watch creation/listing and versioned mode, disable and explicit re-enable controls. New chat watches notify only. Changing a mode preserves the enabled state and the separate automatic grant.
- API functionality independent of Telegram/Gemini, plus deterministic commands for the optional Telegram worker. Provider search runs in an isolated child process, shares polling locks/cooldown and returns sanitized transient metadata. The optional native worker has access to its private state directory for that provider lock and remains stopped/disabled.

See the [workflow, API and command guide](interactive-acquisition.md) and [optional connection setup](integrations.md). No new database migration or runtime package dependency was required.

## Validation

| Check | Result | Evidence |
|---|---|---|
| Full regression and migrations | **321 passed in 692.94 seconds**; no schema drift; migration round trip and prior data preserved; 13 existing native-binding deprecation warnings | [Full suite](evidence/milestone-2-2-tests.json) |
| Build/static | Ruff passes; mypy passes **58 modules**; all **72 package files** match the built wheel; example integrations remain disabled/unconfigured | [Build](evidence/milestone-2-2-build.json) |
| Installed API/bot/download processes | **Passed in 50.31 seconds**: local title/episode/candidate search, review without queueing, explicit confirmation, actual generated-media download/verification/import, bot restart/replay with one transfer, library read, versioned watch controls, unlink protection and redaction | [Process acceptance](evidence/milestone-2-2-process-acceptance.json) |
| Live provider through the installed API | AniLiberty search finds the previously reviewed release and links its exact canonical identity; no catalogue dump or new acquisition | [Native acceptance](evidence/milestone-2-2-native-acceptance.json) |
| Native installation | API/worker ready on 0.10.0; native libtorrent remains pinned at 2.0.12.0; installed systemd units verify | [Installation](evidence/milestone-2-2-install.json), [services](evidence/milestone-2-2-services.json) |
| Household preserved | Existing episode SHA-256, verification receipt and torrent cleanup intact; configuration byte-for-byte unchanged; one asset/transfer, zero watches and zero Telegram rows; Telegram unit inactive/disabled | [Library](evidence/milestone-2-2-household-preserved.json), [configuration/counts](evidence/milestone-2-2-native-acceptance.json) |
| Backup and fresh restore | New ten-file metadata bundle with zero missing resource descriptors; isolated restore preserves one user/profile, two policies and one asset, with automatic work disabled; temporary cluster stopped | [Backup](evidence/milestone-2-2-backup.json), [restore](evidence/milestone-2-2-household-restore.json) |
| Final state | API ready, core services/backup timer active, optional Telegram service inactive; evidence consistent and local links checked in ten documentation files | [Final receipt](evidence/milestone-2-2-final.json) |

The full suite covers stale policy/permission/expiry and session/profile/token rejection, missing-resource rollback without consuming confirmation, strict preferred DUB behavior, concurrent/repeated commands, crash replay after a committed effect, notify-only watch creation, disabled-watch preservation, exact-ID versus similar-name matching, discovery permission/cooldown and unconfigured-child refusal. No final application code changed after that passing run.

The installed release is `/opt/media-platform/releases/a57112502eb72b7a`; wheel SHA-256 is `a57112502eb72b7a7d067aea7a939d6bcc621699a6ce24a1c43e279fce5a94e1`. The previous 0.9.0 installation was backed up before upgrade to `/var/backups/media-platform/backup-20261125T144558Z-325f6d49`; see [the pre-upgrade receipt](evidence/milestone-2-2-before-upgrade.json). The matching 0.10.0 bundle is `/var/backups/media-platform/backup-20261125T150015Z-39d03e79`. These bundles exclude media.

## Scope and next step

The household episode remains **How to Keep a Mummy, season 1 episode 1**, with its previously verified Russian track. New download acceptance used original generated media and a local simulated Bot API; synthetic tones are not speech evidence. Only provider metadata search used the live AniLiberty service. There was no real Telegram/Gemini connection or physical ProLiant validation.

New remote titles still need explicit operator title, episode and torrent-file mappings through existing catalogue/feed APIs before acquisition. This increment does not guess file identities, automatically onboard whole provider seasons, add another named provider, or provide buttons/graphical clients. Chat commands are deterministic; Gemini execution and natural-language proposals remain **Milestone 2.3**, the next step within the approved phase. Physical-server work and the other Phase 1 deferred scope remain open; Phase 3 and later remain unapproved.
