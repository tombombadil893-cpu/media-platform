"""Durable per-transfer/version receipts shared by manual downloads and watches."""

import uuid

from sqlalchemy import case, exists, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from media_platform.db import Database
from media_platform.models import DownloadPlan, Job, Notification, Transfer, TransferNotice


async def record_notice(
    session: AsyncSession, transfer: Transfer, kind: str, watch_id: uuid.UUID | None = None
) -> None:
    claimed = await session.scalar(
        insert(TransferNotice)
        .values(transfer_id=transfer.id, version=transfer.version, kind=kind)
        .on_conflict_do_nothing()
        .returning(TransferNotice.transfer_id)
    )
    if not claimed:
        return
    plan = await session.get(DownloadPlan, transfer.plan_id)
    assert plan
    notice = Notification(
        profile_id=transfer.profile_id,
        watch_id=watch_id,
        episode_id=plan.episode_id,
        kind=kind,
        event_key=f"download:{transfer.id}:{transfer.version}:{kind}",
        details={"transfer_id": str(transfer.id), "code": transfer.error_code},
    )
    session.add(notice)
    await session.flush()
    receipt = await session.get(TransferNotice, (transfer.id, transfer.version, kind))
    assert receipt
    receipt.notification_id = notice.id


async def collect(db: Database) -> None:
    async with db.sessions.begin() as session:
        kind = case((Transfer.state == "completed", "download_completed"), else_="download_failed")
        query = (
            select(Transfer, kind)
            .join(DownloadPlan, DownloadPlan.id == Transfer.plan_id)
            .outerjoin(Job, Job.id == Transfer.job_id)
            .where(
                DownloadPlan.mode != "automatic",
                Transfer.state.notin_(["cancelled", "paused"]),
                or_(Transfer.state.in_(["completed", "failed"]), Job.state == "failed"),
                ~exists(
                    select(TransferNotice.transfer_id).where(
                        TransferNotice.transfer_id == Transfer.id,
                        TransferNotice.version == Transfer.version,
                        TransferNotice.kind == kind,
                    )
                ),
            )
            .order_by(Transfer.id)
            .limit(100)
        )
        for transfer, event_kind in (await session.execute(query)).all():
            await record_notice(session, transfer, event_kind)
