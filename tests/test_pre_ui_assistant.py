import json
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select, update
from test_assistant import connect
from test_assistant import gemini as gemini
from test_batches import batch as batch
from test_downloads import media as media
from test_downloads import server as server
from test_guided_chat import button, buttons, review
from test_guided_chat import guided as guided
from test_planning import setup as setup
from test_telegram import bot as bot

from media_platform.assistant_schemas import ModelProposal
from media_platform.models import (
    AssistantControl,
    Notification,
    TelegramEvent,
    Transfer,
    User,
    Watch,
)
from media_platform.tracking import Tracking
from media_platform.tracking_schemas import FeedSet
from media_platform.worker import Worker


async def clear_assistant_budget(db):
    async with db.sessions.begin() as session:
        await session.execute(
            update(AssistantControl).values(
                next_allowed_at=datetime.now(UTC) - timedelta(seconds=2)
            )
        )


@pytest.mark.parametrize(
    "proposal",
    [
        {"action": "request_batch", "query": "Story", "season": 1, "episode_numbers": [2, 1]},
        {"action": "manage_watch", "query": "Story", "scope": "anime"},
        {"action": "show_largest", "query": "other user"},
        {"action": "request_batch", "query": "Story", "automatic_enabled": True},
        {"action": "discover_plot", "query": "https://secret"},
    ],
)
def test_extended_proposals_reject_invented_authority_and_inconsistent_shapes(proposal):
    with pytest.raises(ValidationError):
        ModelProposal.model_validate(proposal)


async def test_assistant_batch_resolution_requires_human_identity_and_confirmation(
    guided, db, gemini, tmp_path
):
    g = guided
    connect(g.t.settings, tmp_path, gemini)
    gemini.proposal = {
        "action": "request_batch",
        "query": "Original planning",
        "season": 1,
        "batch_mode": "all_known",
    }
    titles = await g.send("/ask Download all known episodes of Original planning season 1")
    async with db.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(Transfer)) == 0
    title = await g.send(button(titles, "Original planning"), True)
    episodes = await g.send(button(title, "Season 1"), True)
    assert "Selected 2 of 2" in episodes["text"]
    choices = await g.send(button(episodes, "Choose releases"), True)
    reviewed = await g.send(button(choices, "Review ordered"), True)
    async with db.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(Transfer)) == 0
        assert all(
            "message" not in event.payload
            for event in (await session.scalars(select(TelegramEvent))).all()
        )
    await g.send(button(reviewed, "Confirm sequential"), True)
    async with db.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(Transfer)) == 2
    assert len(gemini.requests) == 1 and "Original Fixture Voices" not in json.dumps(
        gemini.requests[0]["body"]
    )


async def test_assistant_local_storage_answer_is_admin_only_and_not_sent_to_model(
    guided, db, gemini, tmp_path
):
    g = guided
    connect(g.t.settings, tmp_path, gemini)
    gemini.proposal = {"action": "show_largest"}
    denied = await g.send("/ask What takes the most space?")
    assert "forbidden" in denied["text"]
    async with db.sessions.begin() as session:
        await session.execute(
            update(User).where(User.id == g.t.s.current.user.id).values(role="admin")
        )
    await clear_assistant_budget(db)
    answer = await g.send("/ask What takes the most space?")
    assert "Recorded unique physical bytes: 0" in answer["text"]
    assert all(
        "managed library" not in json.dumps(request["body"])
        and "filesystem" not in json.dumps(request["body"])
        for request in gemini.requests
    )
    async with db.sessions() as session:
        events = list(
            (
                await session.scalars(
                    select(TelegramEvent).where(TelegramEvent.kind == "assistant_ask")
                )
            ).all()
        )
        assert events[-1].payload.get("requires_admin") is True


async def test_guided_watch_grant_is_separate_from_policy_and_reviewed(guided, db):
    from pydantic import SecretStr

    g = guided
    settings = g.t.settings
    settings.provider_origins = [g.t.server.origin]
    settings.provider_allow_loopback_http = True
    now = datetime.now(UTC)
    await Tracking(db, settings).set_feed(
        FeedSet(
            record_id=g.t.s.record.id,
            endpoint=SecretStr(g.t.server.origin + "/manifest"),
            permission_basis="owned",
            permission_reason="Original generated fixture source",
            reviewed_at=now,
            permission_expires_at=now + timedelta(days=1),
            trust_release_metadata=True,
        ),
        g.t.s.current.user.id,
    )
    titles = await g.send("/browse Original planning")
    title = await g.send(button(titles, "Original planning"), True)
    feeds = await g.send(button(title, "Monitoring"), True)
    draft = await g.send(buttons(feeds)[0]["callback_data"], True)
    draft = await g.send(button(draft, "Automatic: on"), True)
    reviewed = await g.send(button(draft, "Review monitoring"), True)
    assert "Automatic policy: off" in reviewed["text"]
    async with db.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(Watch)) == 0
    approval = button(reviewed, "Save reviewed monitoring")
    await g.send(approval, True)
    await g.send(approval, True)
    async with db.sessions() as session:
        watch = await session.scalar(select(Watch))
        assert watch.automatic and watch.version == 1
        assert await session.scalar(select(func.count()).select_from(Transfer)) == 0


async def test_manual_download_completion_notifies_once_with_titles_and_voice(guided, db):
    g = guided
    reviewed = await review(g)
    await g.send(button(reviewed, "Confirm sequential"), True)
    await Worker(db, g.t.settings).run(once=True)
    await g.worker.cycle()
    notices = [message for message in g.bot.sends if message["text"].startswith("Media update:")]
    assert len(notices) == 1 and "Original planning story" in notices[0]["text"]
    assert "Original Fixture Voices" in notices[0]["text"] and "ru" in notices[0]["text"]
    await g.worker.cycle()
    assert len([m for m in g.bot.sends if m["text"].startswith("Media update:")]) == 1
    async with db.sessions() as session:
        notice = await session.scalar(select(Notification))
        assert notice.watch_id is None and notice.kind == "download_completed"
