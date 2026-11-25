import pytest
from sqlalchemy import select
from test_batches import authorize
from test_batches import batch as batch
from test_batches import media as media
from test_batches import server as server
from test_batches import setup as setup

from media_platform.batch_schemas import BatchExecute
from media_platform.download_schemas import ExecutePlan
from media_platform.errors import AppError
from media_platform.models import DownloadPlan, Transfer
from media_platform.planning_schemas import PlanVersion
from media_platform.worker import Worker


async def execute_individually(t, row):
    item = row["items"][0]
    plan = item["plan"]
    transfer = await t.b.downloads.execute(
        ExecutePlan(
            plan_id=plan.id, version=plan.version, resource_id=t.resources[item["episode_id"]]
        ),
        t.s.current,
    )
    return plan, transfer


async def test_batch_adopts_its_individually_started_item_without_cancelling_it(batch, db):
    t = batch
    row, _ = await authorize(t)
    plan, transfer = await execute_individually(t, row)
    executed = await t.b.execute(row["id"], BatchExecute(version=row["version"]), t.s.current)
    assert transfer.id in {item["transfer"].id for item in executed["items"]}
    async with db.sessions() as session:
        assert (await session.get(DownloadPlan, plan.id)).state == "authorized"
    for _ in range(2):
        await Worker(db, t.settings).run(once=True)
    async with db.sessions() as session:
        assert all(
            row.state == "completed" for row in (await session.scalars(select(Transfer))).all()
        )


async def test_cancelling_unexecuted_batch_cannot_cancel_an_individually_started_item(batch, db):
    t = batch
    row, _ = await authorize(t)
    plan, transfer = await execute_individually(t, row)
    with pytest.raises(AppError) as error:
        await t.b.cancel(row["id"], PlanVersion(version=row["version"]), t.s.current)
    assert error.value.code == "use_download_controls"
    async with db.sessions() as session:
        assert (await session.get(DownloadPlan, plan.id)).state == "authorized"
        assert (await session.get(Transfer, transfer.id)).state == "queued"
