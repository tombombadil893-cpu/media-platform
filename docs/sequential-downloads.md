# Sequential multi-episode downloads

Application **0.13.0**, schema **0013_sequences**, makes new batch requests sequential by default. The existing API, PostgreSQL queue, HTTP/torrent workers and verification/import path remain in place. This implements the user's revised ordering requirement before the guided batch interface.

## Order and admission

A review saves each item's position, numeric order key and display label. Regular seasons/cours sort by season, part number and local episode number; episode 2 precedes episode 10. A season request excludes separate specials. Explicitly selected movies, OVAs, ONAs and specials follow regular parts, in that category order. Conflicting canonical positions require correction instead of guessing chronology. Absolute episode numbers and source filenames do not override reviewed canonical order.

The API accepts all approved items in one transaction, preserving the existing resource checks and storage reservations. Only the earliest unfinished, unskipped episode is eligible for a download worker. The next episode becomes eligible after the previous transfer is `completed`, meaning verification and library import have committed. A successful job alone does not release it. Waiting jobs consume no download attempts or active queue slots. Accepted work retains its authorization after the short review deadline, while execution still checks current ownership, identity, policy and source permission.

Ordering is coordinated across pending batches for the same profile and canonical title. Overlapping requests reuse transfers; disjoint requests join the same numeric order. A new request that would put an earlier episode ahead of an already running different transfer is refused for review/retry, rather than interrupting it. Inconsistent saved order across active requests is also refused atomically. Later catalogue edits never reorder an accepted receipt.

Other profiles/titles can use the remaining global download capacity. The global concurrency and fixed bandwidth-share settings are unchanged. Single-episode, tracker and legacy jobs pass through the same admission gate when a sequence exists for their profile/title. A per-profile/title filesystem lock additionally prevents network overlap while a cancelled or expired worker child is shutting down. UUID ordering used for database locks remains separate from episode execution order. No libtorrent piece-order setting is used to implement episode ordering.

## Gaps, pause and skip

Pause, cancellation, failure, retry backoff and schedule deferral hold later episodes. Resume/retry uses existing versioned download controls. If a waiting resource expires, refresh its approved descriptor through the existing resource/resume flow; the app does not substitute another candidate or DUB.

A new sequential review with unavailable/blocked selected items cannot be confirmed or executed until those gaps are resolved or explicitly skipped. Create a fresh review with `skip_episode_ids` containing the selected canonical episode IDs the user agrees to omit. Skips remain visible in the receipt, and no plan/resource is created for them. Manual candidate maps cover exactly the non-skipped selection. A reviewed batch never expands when new episodes become available.

For an already executed sequence, stop a queued/running transfer with its ordinary controls before skipping it. Then use:

```http
POST /api/v1/batches/BATCH_ID/skip
Content-Type: application/json

{"version": 3, "episode_id": "EPISODE_UUID", "confirm": true}
```

Supply the current batch version, not the example value. This owner-only action increments that version and records an audit event. It skips the item in that receipt; it does not delete media, cancel/resume a transfer or override another overlapping batch that still requires the episode. Repeated stale versions are rejected. Whole-batch cancellation remains limited to unexecuted reviews.

## Status and recovery

Batch responses include ordered `items` with `position`, `label` and `skipped`. The `sequence` object reports mode, suspension, total/completed/skipped counts, gaps and the shared profile/title `next_episode_id`/`next_label`. That shared head can belong to another overlapping batch. The batch's `executed` state records acceptance, not completion of every episode.

Queued transfer responses include `waiting_for_episode_id` and `waiting_for_label` when another episode blocks them. Existing optional Telegram `/downloads` and `/status` replies display this wait. Application 0.14.0 adds [guided creation, confirmation, batch status and skip buttons](guided-chat.md) through `/browse` and `/batches`.

Queue progress, item references and order survive restarts. Migration preserves older receipts as `legacy` with no fabricated positions; it does not rewrite their acceptance history. Restore preserves saved order/references but suspends every sequential receipt, alongside existing job cancellation, transfer pause and authorization quarantine. There is no automatic sequence reactivation or batch-unsuspend API: review restored work and create a fresh reviewed request after the normal storage/resource/account recovery. Populated sequential history refuses a lossy schema downgrade; recover using a matching application/database bundle.

See [batch API workflow](torrents-and-batches.md), [operations](operations.md) and [Milestone 2.6 evidence](milestone-2-6.md).

Application 0.14.0 retains the ordering and recovery contracts above while adding the guided interface.
