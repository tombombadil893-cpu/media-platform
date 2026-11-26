"""Reviewed batch order and shared profile/title admission, independent of row lock order."""

import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from media_platform.catalogue import conflict
from media_platform.models import CatalogueEpisode, CataloguePart


def episode_order(part: CataloguePart, episode: CatalogueEpisode) -> list[int]:
    # Regular seasons/cours first, then explicitly selected movies/extras. No title guessing.
    category = {"season": 0, "cour": 0, "movie": 1, "ova": 2, "ona": 3, "special": 4}[part.kind]
    return [category, part.season, part.number, episode.number]


PENDING = """
SELECT b.profile_id, b.title_id, i.batch_id, i.episode_id, i.transfer_id,
       i.position, i.order_key, i.order_label, t.state AS transfer_state
FROM batch_items i JOIN download_batches b ON b.id=i.batch_id
LEFT JOIN transfers t ON t.id=i.transfer_id
WHERE b.sequential AND NOT b.sequence_suspended AND b.state='executed'
  AND NOT i.skipped AND (t.id IS NULL OR t.state <> 'completed')
"""

# The queue already holds its global admission lock. Read transfers without locking
# them: download controls and import commit use transfer -> job lock order.
ADMISSIBLE = text(
    """
(jobs.kind NOT IN ('http.download','torrent.download') OR NOT EXISTS (
  SELECT 1 FROM transfers current
  JOIN download_plans cp ON cp.id=current.plan_id
  JOIN catalogue_episodes ce ON ce.id=cp.episode_id
  LEFT JOIN LATERAL (
    """
    + PENDING
    + """
      AND b.profile_id=current.profile_id AND b.title_id=ce.title_id
    ORDER BY i.order_key, i.batch_id LIMIT 1
  ) head ON true
  WHERE current.job_id=jobs.id AND (
    (head.episode_id IS NOT NULL AND head.transfer_id IS DISTINCT FROM current.id)
    OR EXISTS (
      SELECT 1 FROM transfers other JOIN download_plans op ON op.id=other.plan_id
      JOIN catalogue_episodes oe ON oe.id=op.episode_id
      JOIN jobs oj ON oj.id=other.job_id
      WHERE other.profile_id=current.profile_id AND oe.title_id=ce.title_id
        AND other.id<>current.id AND other.state<>'completed' AND oj.state='running'
    )
  )
))
"""
)


async def head(
    session: AsyncSession, profile: uuid.UUID, title: uuid.UUID
) -> dict[str, Any] | None:
    row = (
        (
            await session.execute(
                text(
                    PENDING
                    + " AND b.profile_id=:profile AND b.title_id=:title ORDER BY i.order_key, i.batch_id LIMIT 1"
                ),
                {"profile": profile, "title": title},
            )
        )
        .mappings()
        .first()
    )
    return dict(row) if row else None


async def validate_enrollment(session: AsyncSession, profile: uuid.UUID, title: uuid.UUID) -> None:
    """Caller holds owner/profile, batch/plan locks and then the admission lock."""
    rows = (
        await session.execute(
            text(
                "SELECT DISTINCT episode_id, order_key FROM ("
                + PENDING
                + " AND b.profile_id=:profile AND b.title_id=:title) pending"
            ),
            {"profile": profile, "title": title},
        )
    ).all()
    by_episode: dict[uuid.UUID, tuple[int, ...]] = {}
    by_order: dict[tuple[int, ...], uuid.UUID] = {}
    for episode, key in rows:
        rank = tuple(key)
        if (episode in by_episode and by_episode[episode] != rank) or (
            rank in by_order and by_order[rank] != episode
        ):
            raise conflict("batch_order_conflict")
        by_episode[episode], by_order[rank] = rank, episode
    first = await head(session, profile, title)
    if not first:
        return
    running = (
        (
            await session.execute(
                text("""
        SELECT t.id FROM transfers t JOIN download_plans p ON p.id=t.plan_id
        JOIN catalogue_episodes e ON e.id=p.episode_id JOIN jobs j ON j.id=t.job_id
        WHERE t.profile_id=:profile AND e.title_id=:title AND t.state<>'completed' AND j.state='running'
    """),
                {"profile": profile, "title": title},
            )
        )
        .scalars()
        .all()
    )
    if any(transfer != first["transfer_id"] for transfer in running):
        raise conflict("batch_running_order_conflict")
