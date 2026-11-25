import asyncio

import pytest
from alembic import command
from sqlalchemy import select
from test_tracking import feed_server as feed_server
from test_tracking import media as media
from test_tracking import poll, reconcile
from test_tracking import server as server
from test_tracking import setup as setup
from test_tracking import tracker as tracker

from media_platform.migrate import migration_config
from media_platform.models import Transfer, Watch
from media_platform.tracking_schemas import WatchSet


async def test_existing_http_transfer_and_watch_survive_schema_five_to_six(tracker):
    t = tracker
    await poll(t)
    await reconcile(t)
    async with t.db.sessions() as session:
        before = await session.scalar(select(Transfer))
        expected = (before.id, before.resource_id, before.sha256, before.job_id, before.plan_id)
    # Disposable test DB only: exercise the actual prior schema with a live-shaped HTTP row.
    await asyncio.to_thread(command.downgrade, migration_config(t.settings), "0005_tracking")
    await asyncio.to_thread(command.upgrade, migration_config(t.settings), "head")
    await asyncio.to_thread(command.check, migration_config(t.settings))
    async with t.db.sessions() as session:
        after = await session.scalar(select(Transfer))
        watch = await session.get(Watch, t.watch.id)
        assert (after.id, after.resource_id, after.sha256, after.job_id, after.plan_id) == expected
        assert after.protocol == "http" and after.torrent_resource_id is None
        assert watch.monitoring_mode == "existing_and_future" and watch.cutoff_at is None
    await reconcile(t)
    async with t.db.sessions() as session:
        assert len((await session.scalars(select(Transfer))).all()) == 1


async def test_downgrade_refuses_to_erase_monitoring_cutoff(tracker):
    t = tracker
    await t.t.set_watch(
        t.s.profile,
        WatchSet(
            feed_id=t.feed.id, title_id=t.s.title.id, version=1, monitoring_mode="future_only"
        ),
        t.s.current,
    )
    with pytest.raises(RuntimeError, match="restore a compatible backup"):
        await asyncio.to_thread(command.downgrade, migration_config(t.settings), "0005_tracking")
    await asyncio.to_thread(command.check, migration_config(t.settings))
