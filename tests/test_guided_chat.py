import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from alembic import command
from pydantic import SecretStr
from sqlalchemy import func, select, update
from sqlalchemy.engine import make_url
from test_batches import batch as batch
from test_downloads import media as media
from test_downloads import server as server
from test_planning import setup as setup
from test_telegram import bot as bot
from test_telegram import configure, message, pair

from media_platform.backup import create, pg, restore_database, sql
from media_platform.catalogue_schemas import EpisodeCreate, TitleCreate
from media_platform.guided_chat import GuidedChat, callback
from media_platform.migrate import migration_config
from media_platform.models import (
    ChatMenu,
    DownloadBatch,
    HttpResource,
    Job,
    ReleaseCandidate,
    TelegramEvent,
    Transfer,
)
from media_platform.planning_schemas import PolicyRules, PolicySet
from media_platform.telegram_worker import TelegramWorker
from media_platform.worker import Worker


def buttons(reply):
    return [b for row in reply.get("reply_markup", {}).get("inline_keyboard", []) for b in row]


def button(reply, prefix):
    matches = [b for b in buttons(reply) if b["text"].startswith(prefix)]
    assert len(matches) == 1, (prefix, reply)
    return matches[0]["callback_data"]


def click_update(number, data, remote=111, **changes):
    query = {
        "id": f"fixture-callback-{number}",
        "from": {"id": remote, "is_bot": False},
        "message": {
            "message_id": 100,
            "date": int(datetime.now(UTC).timestamp()),
            "chat": {"id": remote, "type": "private"},
            "from": {"id": 123456, "is_bot": True},
        },
        "data": data,
    }
    query.update(changes)
    return {"update_id": number, "callback_query": query}


@pytest.fixture
async def guided(batch, db, client, tmp_path, bot):
    t = batch
    configure(t.settings, tmp_path, bot)
    worker = TelegramWorker(db, t.settings)
    await worker.connect()
    await pair(client, t.s.headers, t.s.profile, worker, bot)
    g = SimpleNamespace(t=t, worker=worker, bot=bot, number=1, db=db)

    async def send(data, click=False, **changes):
        g.number += 1
        before = len(bot.sends)
        bot.updates = [
            click_update(g.number, data, **changes) if click else message(g.number, data)
        ]
        await worker.cycle()
        replies = [s for s in bot.sends[before:] if not s["text"].startswith("Media update:")]
        return replies[-1] if replies else None

    g.send = send
    return g


async def choices(g):
    reply = await g.send("/browse Original planning")
    reply = await g.send(button(reply, "Original planning"), True)
    reply = await g.send(button(reply, "Season 1"), True)
    reply = await g.send(button(reply, "Select all"), True)
    return await g.send(button(reply, "Choose releases"), True)


async def review(g):
    return await g.send(button(await choices(g), "Review ordered"), True)


async def count(db, model):
    async with db.sessions() as session:
        return await session.scalar(select(func.count()).select_from(model))


async def test_guided_selection_dub_confirmation_replay_and_sequential_import(guided, db):
    g = guided
    selected = await choices(g)
    options = await g.send(button(selected, "DUB / release: S1 / episode 1"), True)
    assert "ru multi voice" in options["text"] and "Original Fixture Voices" in options["text"]
    selected = await g.send(buttons(options)[0]["callback_data"], True)
    reviewed = await g.send(button(selected, "Review ordered"), True)
    assert "one episode at a time" in reviewed["text"] and await count(db, Transfer) == 0
    confirm = button(reviewed, "Confirm sequential")
    result = await g.send(confirm, True)
    assert "executed" in result["text"] and "Waiting for" in result["text"]
    assert await count(db, Transfer) == 2
    await g.worker.connect()
    await g.send(confirm, True)
    assert await count(db, Transfer) == 2
    for _ in range(2):
        await Worker(db, g.t.settings).run(once=True)
    listed = await g.send("/batches")
    done = await g.send(buttons(listed)[0]["callback_data"], True)
    assert "2 completed" in done["text"]
    assert any(method == "answerCallbackQuery" for method, _ in g.bot.requests)
    async with db.sessions() as session:
        incoming = list((await session.scalars(select(TelegramEvent))).all())
        menus = list((await session.scalars(select(ChatMenu))).all())
        token = confirm.rsplit(":", 1)[1]
        assert token not in json.dumps([e.payload for e in incoming])
        assert token not in json.dumps([m.options for m in menus])
        assert all(e.markup is None for e in incoming if e.state == "sent")


async def test_gap_requires_explicit_skip_and_selection_does_not_grow(guided, db):
    g = guided
    await g.t.s.cat.create_episode(g.t.s.part.id, EpisodeCreate(number=3), None)
    selected = await choices(g)
    await g.t.s.cat.create_episode(g.t.s.part.id, EpisodeCreate(number=4), None)
    reviewed = await g.send(button(selected, "Review ordered"), True)
    assert "Gaps must" in reviewed["text"] and not any(
        b["text"].startswith("Confirm") for b in buttons(reviewed)
    )
    skipped = await g.send(button(reviewed, "Skip gap"), True)
    assert "3 episodes" in skipped["text"] and "1 skipped" in skipped["text"]
    await g.send(button(skipped, "Confirm sequential"), True)
    assert await count(db, Transfer) == 2


@pytest.mark.parametrize(
    "change", ["expired", "wrong_token", "other_profile", "group", "forwarded"]
)
async def test_buttons_cannot_cross_authority_boundaries(guided, db, client, change):
    g = guided
    reviewed = await review(g)
    data = button(reviewed, "Confirm sequential")
    kwargs = {}
    if change == "expired":
        async with db.sessions.begin() as session:
            await session.execute(
                update(ChatMenu).values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
            )
    elif change == "wrong_token":
        data = data[:-16] + "0" * 16
    elif change == "other_profile":
        other = (
            await client.post(
                "/api/v1/profiles", headers=g.t.s.headers, json={"name": "Other guided profile"}
            )
        ).json()["id"]
        g.number += 1
        await pair(client, g.t.s.headers, other, g.worker, g.bot, number=g.number)
    else:
        original = click_update(1, data)["callback_query"]["message"]
        if change == "group":
            original["chat"] = {"id": -111, "type": "group"}
        else:
            original["forward_origin"] = {"type": "user"}
        kwargs["message"] = original
    await g.send(data, True, **kwargs)
    assert await count(db, Transfer) == 0


async def test_confirmation_rolls_back_all_items_and_can_retry(guided, db):
    g = guided
    reviewed = await review(g)
    data = button(reviewed, "Confirm sequential")
    async with db.sessions.begin() as session:
        await session.execute(
            update(HttpResource)
            .where(HttpResource.id == g.t.resources[g.t.second.id])
            .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
    stopped = await g.send(data, True)
    assert "batch_resource_required" in stopped["text"]
    assert await count(db, Transfer) == await count(db, Job) == 0
    async with db.sessions.begin() as session:
        assert (await session.scalar(select(DownloadBatch))).state == "proposed"
        await session.execute(
            update(HttpResource).values(expires_at=datetime.now(UTC) + timedelta(hours=1))
        )
    await g.send(data, True)
    assert await count(db, Transfer) == 2


async def test_changed_release_choice_is_rejected_before_review(guided, db):
    g = guided
    selected = await choices(g)
    options = await g.send(button(selected, "DUB / release: S1 / episode 1"), True)
    selected = await g.send(buttons(options)[0]["callback_data"], True)
    async with db.sessions.begin() as session:
        await session.execute(update(ReleaseCandidate).values(version=ReleaseCandidate.version + 1))
    stopped = await g.send(button(selected, "Review ordered"), True)
    assert "release_choice_changed" in stopped["text"] and await count(db, DownloadBatch) == 0


async def test_skip_requires_review_and_stopped_transfer(guided, db):
    g = guided
    reviewed = await review(g)
    current = await g.send(button(reviewed, "Confirm sequential"), True)
    skip = await g.send(button(current, "Review skip at position 1"), True)
    assert await count(db, Transfer) == 2 and "This does not cancel" in skip["text"]
    stopped = await g.send(button(skip, "Confirm skip"), True)
    assert "stop_download_before_skipping" in stopped["text"]
    current = await g.send(button(current, "Pause position 1"), True)
    current = await g.send(button(current, "Confirm pause"), True)
    skip = await g.send(button(current, "Review skip at position 1"), True)
    result = await g.send(button(skip, "Confirm skip"), True)
    assert "1 skipped" in result["text"]
    await g.send(button(skip, "Confirm skip"), True)
    async with db.sessions() as session:
        assert (await session.scalar(select(DownloadBatch))).version == 5
        assert (
            await session.scalar(
                select(func.count()).select_from(Transfer).where(Transfer.state == "paused")
            )
            == 1
        )


async def test_identical_title_names_stay_distinct_and_unicode_labels_bounded(guided):
    g = guided
    await g.t.s.cat.create_title(
        TitleCreate(name="Original planning story 🎬" * 5, kind="anime", format="series"), None
    )
    reply = await g.send("/browse Original planning")
    assert len(buttons(reply)) == 2
    assert len({b["callback_data"] for b in buttons(reply)}) == 2
    assert all(len(b["callback_data"].encode()) <= 64 for b in buttons(reply))
    assert len(reply["text"].encode("utf-16-le")) // 2 <= 4096


async def test_duplicate_pending_confirmation_events_commit_once(guided, db):
    g = guided
    reviewed = await review(g)
    data = button(reviewed, "Confirm sequential")
    for _ in range(2):
        g.number += 1
        await g.worker.service.accept(g.worker.key, click_update(g.number, data))
    async with db.sessions() as session:
        events = list(
            (
                await session.scalars(select(TelegramEvent).where(TelegramEvent.state == "pending"))
            ).all()
        )
        binding = events[0].binding_id
    async with db.sessions() as session:
        from media_platform.models import TelegramBinding

        current = await g.worker.service.grant(session, await session.get(TelegramBinding, binding))
    await asyncio.gather(
        *(GuidedChat(db, g.t.settings).handle(e.id, binding, current) for e in events)
    )
    assert await count(db, Transfer) == 2
    assert callback(data)["menu_id"]


async def test_policy_change_after_review_blocks_confirmation(guided, db):
    g = guided
    reviewed = await review(g)
    await g.t.s.p.set_policy(
        g.t.s.profile,
        "anime",
        PolicySet(rules=PolicyRules(audio_mode="original_audio")),
        g.t.s.current,
    )
    result = await g.send(button(reviewed, "Confirm sequential"), True)
    assert "batch_stale" in result["text"] and await count(db, Transfer) == 0


async def test_ineligible_dub_is_visible_but_not_selectable(guided):
    g = guided
    await g.t.s.p.set_policy(
        g.t.s.profile,
        "anime",
        PolicySet(rules=PolicyRules(audio_mode="original_audio")),
        g.t.s.current,
    )
    selected = await choices(g)
    options = await g.send(button(selected, "DUB / release: S1 / episode 1"), True)
    assert "Blocked:" in options["text"]
    assert not any(b["text"].startswith("fixture-release") for b in buttons(options))


async def test_pagination_exposes_gaps_before_any_confirmation(guided):
    g = guided
    for number in range(3, 9):
        await g.t.s.cat.create_episode(g.t.s.part.id, EpisodeCreate(number=number), None)
    reviewed = await review(g)
    assert "episode 6" in reviewed["text"] and "episode 7" not in reviewed["text"]
    assert not any(b["text"].startswith("Confirm") for b in buttons(reviewed))
    second = await g.send(button(reviewed, "Next page"), True)
    assert "episode 7" in second["text"] and "episode 8" in second["text"]
    assert "Gaps must" in second["text"]


async def test_uncertain_menu_delivery_is_not_resent_and_api_rejects_internal_hash(
    guided, db, client
):
    g = guided
    reviewed = await review(g)
    async with db.sessions() as session:
        batch_row = await session.scalar(select(DownloadBatch))
        response = await client.post(
            f"/api/v1/batches/{batch_row.id}/confirm",
            headers=g.t.s.headers,
            json={"version": batch_row.version, "token": "0" * 43, "token_hash": "0" * 64},
        )
        assert response.status_code == 422
    g.bot.mode = "disconnect"
    await g.send("/browse")
    count_before = len(g.bot.sends)
    g.bot.mode = "normal"
    await g.worker.connect()
    await g.worker.cycle()
    assert len(g.bot.sends) == count_before
    assert await count(db, Transfer) == 0
    assert button(reviewed, "Confirm sequential")


async def test_guided_restore_invalidates_all_menus_and_refuses_lossy_downgrade(guided, tmp_path):
    g = guided
    await review(g)
    with pytest.raises(RuntimeError, match="Guided chat history"):
        await asyncio.to_thread(command.downgrade, migration_config(g.t.settings), "0013_sequences")
    config = tmp_path / "config.toml"
    config.write_text("database_url = " + json.dumps(g.t.settings.database_url.get_secret_value()))
    config.chmod(0o600)
    parent = tmp_path / "backups"
    parent.mkdir(mode=0o700)
    bundle = create(g.t.settings, config, parent)["backup"]
    name = "guided_restore_" + uuid.uuid4().hex
    pg(g.t.settings, "createdb", [name])
    target = g.t.settings.model_copy(
        update={
            "database_url": SecretStr(
                make_url(g.t.settings.database_url.get_secret_value())
                .set(database=name)
                .render_as_string(hide_password=False)
            )
        }
    )
    try:
        restore_database(Path(bundle), target)
        assert (
            sql(
                target,
                "SELECT count(*) FROM chat_menus WHERE token_hash IS NOT NULL OR options <> '[]'::jsonb OR results <> '{}'::jsonb",
            )
            == "0"
        )
        assert sql(target, "SELECT count(*) FROM telegram_events WHERE markup IS NOT NULL") == "0"
        assert sql(target, "SELECT count(*) FROM jobs WHERE state IN ('queued','running')") == "0"
    finally:
        pg(g.t.settings, "dropdb", [name])
