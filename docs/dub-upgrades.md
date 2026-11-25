# DUB priorities and retained upgrades

Application 0.7.2 adds the remaining DUB strategies to the existing profile/title policy API. Audio language, voice type and canonical group must be supported by trusted publisher metadata or human review. Subtitles and release filenames never establish a DUB. The [planning guide](planning.md) describes identity, permissions and confirmation; the [AniLiberty guide](aniliberty.md) describes deferred torrent verification.

## Four DUB strategies

| `audio_mode` | Selection | Later behavior |
|---|---|---|
| `any_voice` | Any verified voiced audio in the requested language | No DUB upgrade tracking |
| `preferred_only` | Only `preferred_group_id`, a reviewed active canonical group | Wait without falling back |
| `upgrade_later` | Prefer `preferred_group_id`; otherwise accept another verified voice | Report a strictly better DUB when it becomes available |
| `custom_priority` | Ordered canonical groups and an optional final voice fallback, with explicit waits | Report a release in a strictly better tier |

`original_audio` and `any_audio` remain separate choices for other use cases. Every strategy still applies the size, quality, codec, provider, protocol, subtitle and acquisition requirements. A better DUB cannot bypass a failed requirement. DUB priority precedes quality ranking in the two upgrade modes; equal DUB ranks use the existing deterministic quality ranking.

## Delayed fallback

For `custom_priority`, supply one to sixteen unique `dub_tiers`. Each tier contains either `group_id` or `fallback`, never both. A fallback must be last and is either `any_voice` or the specifically attested `multi_voice` kind. The first tier starts immediately. Later `wait_seconds` values must be non-decreasing and cannot exceed 30 days.

For example, this `PolicySet.rules` shape prefers one group immediately, another after six hours, then any voiced Russian release after a day. Replace the illustrative UUIDs with groups registered through the DUB API before saving it:

```json
{
  "audio_mode": "custom_priority",
  "audio_language": "ru",
  "dub_tiers": [
    {"group_id": "11111111-1111-4111-8111-111111111111", "wait_seconds": 0},
    {"group_id": "22222222-2222-4222-8222-222222222222", "wait_seconds": 21600},
    {"fallback": "any_voice", "wait_seconds": 86400}
  ],
  "resolutions": [1080, 720],
  "protocols": ["http", "torrent"],
  "automatic_enabled": false,
  "automatic_upgrades": false,
  "download_priority": 0
}
```

Waits start when the app first observes an available release for the canonical episode, not when the provider says it was published. An announcement does not start the clock. Refreshes preserve the clock; rebinding a candidate to another canonical episode resets its contribution. Migration `0008_dub_upgrades` conservatively starts existing available records at migration time. Polling/reconciliation must run before a newly eligible fallback is acted on. Previews expose `dub_preference.waiting_started_at`, the chosen rank and `dub_priority_wait` rejection reasons.

This example uses the normal preverified media contract. A source such as AniLiberty additionally needs the explicit deferred-probe settings described in its guide. Missing properties are not filled with guesses.

## Upgrade authorization and retention

An enabled watch reports `dub_upgrade_available` in the profile's persistent notification inbox when a completed episode has a strictly better eligible DUB. These are local app notifications, not email or Telegram messages. Manual upgrades use the normal new-plan, challenge, confirmation and execution flow.

Automatic upgrades require all of the following: an upgrade DUB strategy, `automatic_enabled: true`, `automatic_upgrades: true`, an automatic enabled watch that includes the episode, current permissions, a healthy feed, confirmed mappings and a usable resource. Both automatic flags default to false. A disabled watch or an existing unfinished, paused, failed or cancelled transfer blocks creation of another automatic replacement; use the existing transfer's controls to resolve it.

An upgrade creates a separate transfer and verified library version. It never deletes the completed original. The episode remains `downloaded` while `upgrade_transfer_id`, `upgrade_state` and `upgrade_error_code` explain the replacement. Failed verification preserves the existing asset. An unchanged release does not repeatedly upgrade; a provider may reuse a release ID only if changed evidence and a strictly better DUB justify a new version.

Profiles retain independent policies and audio selections. Identical already-verified torrent bytes may be reused across profiles after hashing and checking them against the new plan; this cannot skip authorization or the new profile's media requirements. The asset API returns that transfer's verification report, so one profile's selected audio does not overwrite another's report.

`download_priority` ranges from -100 to 100; larger values give queued jobs priority. It is copied from the authorized policy snapshot when enqueuing and does not preempt a running transfer. Title policies replace the category policy in full, so include all intended rules when saving an override.

## Current household configuration

The live test has a reviewed AniLiberty canonical group and alias. Its 720p/deferred-probe allowance is limited to **How to Keep a Mummy**. The general anime policy retains its ordinary 1080p defaults. The household has no enabled watches or automatic upgrades. The reviewed feed polls hourly. TMDB and optional Gemini matching are disabled.

Schema downgrade refuses to discard active upgrade policies or non-default download priorities. Use a compatible application/database backup for rollback; the operations milestone still needs a full restore exercise.
