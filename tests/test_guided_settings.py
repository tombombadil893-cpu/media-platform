import pytest
from sqlalchemy import select
from test_batches import batch as batch
from test_downloads import media as media
from test_downloads import server as server
from test_guided_chat import button, buttons, review
from test_guided_chat import guided as guided
from test_planning import setup as setup
from test_telegram import bot as bot

from media_platform.models import ProfilePolicy, TelegramBinding, Transfer
from media_platform.planning_schemas import PolicyRules, PolicySet


async def policy_review(g, reply):
    reply = await g.send(button(reply, "Review preferences"), True)
    while any(b["text"] == "Continue review" for b in buttons(reply)):
        reply = await g.send(button(reply, "Continue review"), True)
    return reply


async def test_saved_dub_preferences_review_replay_and_title_override(guided, db):
    g = guided
    start = await g.send("/preferences anime")
    async with db.sessions() as session:
        row = await session.get(ProfilePolicy, (g.t.s.profile, "anime"))
        initial = row.version if row else 0
    modes = await g.send(button(start, "DUB mode"), True)
    groups = await g.send(button(modes, "preferred only"), True)
    draft = await g.send(button(groups, "Original Fixture Voices"), True)
    reviewed = await policy_review(g, draft)
    async with db.sessions() as session:
        row = await session.get(ProfilePolicy, (g.t.s.profile, "anime"))
        assert (row.version if row else 0) == initial
    token = button(reviewed, "Save reviewed preferences")
    assert "Saved anime" in (await g.send(token, True))["text"]
    assert "Already applied" in (await g.send(token, True))["text"]
    async with db.sessions() as session:
        row = await session.get(ProfilePolicy, (g.t.s.profile, "anime"))
        assert row.version == initial + 1 and row.rules["audio_mode"] == "preferred_only"
    title = await g.send(f"/preferences title:{g.t.s.title.id}")
    reviewed = await policy_review(g, title)
    await g.send(button(reviewed, "Save reviewed preferences"), True)
    async with db.sessions() as session:
        row = await session.get(ProfilePolicy, (g.t.s.profile, f"title:{g.t.s.title.id}"))
        assert row.rules["audio_mode"] == "preferred_only"


async def test_saved_preferences_reject_stale_and_invalid_drafts(guided, db):
    g = guided
    reviewed = await policy_review(g, await g.send("/preferences anime"))
    async with db.sessions() as session:
        row = await session.get(ProfilePolicy, (g.t.s.profile, "anime"))
        version, rules = (
            (row.version, PolicyRules.model_validate(row.rules))
            if row
            else (0, PolicyRules(audio_mode="any_voice"))
        )
    await g.t.s.p.set_policy(
        g.t.s.profile, "anime", PolicySet(version=version, rules=rules), g.t.s.current
    )
    stopped = await g.send(button(reviewed, "Save reviewed preferences"), True)
    assert "policy_review_stale" in stopped["text"]
    reply = await g.send("/preferences anime")
    reply = await g.send(button(reply, "Resolution priority"), True)
    reply = await g.send(button(reply, "Remove 1080"), True)
    reply = await g.send(button(reply, "Review preferences"), True)
    assert "incomplete or inconsistent" in reply["text"] and not any(
        "Save" in b["text"] for b in buttons(reply)
    )


async def test_notification_preferences_and_cancel_buttons_are_reviewed(guided, db):
    g = guided
    reply = await g.send("/notifications")
    reply = await g.send(button(reply, "muted"), True)
    async with db.sessions() as session:
        assert (await session.scalar(select(TelegramBinding))).notice_mode == "all"
    saved = button(reply, "Save notification preference")
    await g.send(saved, True)
    await g.send(saved, True)
    async with db.sessions() as session:
        row = await session.scalar(select(TelegramBinding))
        assert row.notice_mode == "muted" and row.preference_version == 2
    reply = await review(g)
    reply = await g.send(button(reply, "Confirm sequential"), True)
    cancel = await g.send(button(reply, "Cancel position 1"), True)
    async with db.sessions() as session:
        assert all(t.state == "queued" for t in (await session.scalars(select(Transfer))).all())
    token = button(cancel, "Confirm cancel")
    assert "cancelled" in (await g.send(token, True))["text"]
    assert "Already applied" in (await g.send(token, True))["text"]
    history = await g.send("/history")
    filtered = await g.send(button(history, "Show cancelled"), True)
    selected = await g.send(buttons(filtered)[0]["callback_data"], True)
    assert "cancelled" in selected["text"] and not any(
        b["text"] == "Resume" for b in buttons(selected)
    )


@pytest.mark.parametrize("scope", ["movie", "tv"])
async def test_unconfigured_media_types_have_reviewable_defaults(guided, db, scope):
    g = guided
    reply = await policy_review(g, await g.send("/preferences " + scope))
    await g.send(button(reply, "Save reviewed preferences"), True)
    async with db.sessions() as session:
        row = await session.get(ProfilePolicy, (g.t.s.profile, scope))
        assert row.rules["audio_mode"] == "original_audio" and not row.rules["automatic_enabled"]
