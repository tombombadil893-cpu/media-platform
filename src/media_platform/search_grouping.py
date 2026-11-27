"""Optional Gemini grouping with durable budgets and deterministic fallback."""

import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert

from media_platform import anime_grouping as grouping
from media_platform.catalogue import fingerprint
from media_platform.config import Settings
from media_platform.errors import AppError
from media_platform.gemini_settings import effective, unchanged
from media_platform.gemini_transport import generate_groups
from media_platform.integration_config import IntegrationError
from media_platform.models import AssistantControl, AssistantTurn
from media_platform.planning import Planning
from media_platform.security import Principal


async def group_results(
    planning: Planning,
    settings: Settings,
    profile_id: uuid.UUID,
    current: Principal,
    entries: list[dict[str, Any]],
) -> tuple[list[list[int]], str]:
    fallback = grouping.fallback(entries)
    try:
        config = effective(settings)
    except IntegrationError:
        return fallback, "title_matching"
    if (
        not (
            config.enabled
            and config.search_grouping
            and config.free_project_confirmed
            and config.model
            and config.base_url
            and config.credential_file
        )
        or not 2 <= len(entries) <= 80
        or any(entry.get("provider") == "local" for entry in entries)
    ):
        return fallback, "title_matching"
    public = grouping.public_context(entries)
    # Receipt cache includes local constraints, algorithm/config and login scope;
    # none of those private fields is sent to the model.
    digest = fingerprint(
        {
            "schema": 1,
            "entries": public,
            "constraints": [
                {
                    "canonical_id": e.get("canonical_id"),
                    "blocked": e.get("blocked"),
                    "season": e.get("season"),
                    "cour": e.get("cour"),
                }
                for e in entries
            ],
            "model": config.model,
            "configuration_revision": config.runtime_revision,
            "endpoint": config.base_url,
            "session": str(current.session_id),
        }
    )
    async with planning.catalogue.write() as session:
        await planning.profile(session, profile_id, current, owner=True)
        await session.execute(
            insert(AssistantControl).values(id=1, suspended=False).on_conflict_do_nothing()
        )
        control = await session.get(AssistantControl, 1, with_for_update=True)
        assert control
        now = await session.scalar(select(func.clock_timestamp()))
        assert now
        if control.suspended or not unchanged(settings, config):
            return fallback, "title_matching"
        prior = await session.scalar(
            select(AssistantTurn).where(
                AssistantTurn.profile_id == profile_id,
                AssistantTurn.actor_id == current.user.id,
                AssistantTurn.idempotency_key == "group:" + digest,
            )
        )
        if prior:
            if prior.state == "proposed" and prior.expires_at > now:
                try:
                    return grouping.validate(
                        grouping.ModelGroups.model_validate(prior.proposal), entries
                    ), "gemini"
                except ValueError:
                    pass
            return fallback, "title_matching"
        hourly = await session.scalar(
            select(func.count())
            .select_from(AssistantTurn)
            .where(AssistantTurn.created_at > now - timedelta(hours=1))
        )
        daily = await session.scalar(
            select(func.count())
            .select_from(AssistantTurn)
            .where(AssistantTurn.created_at > now - timedelta(days=1))
        )
        if (
            control.next_allowed_at > now
            or (hourly or 0) >= config.requests_per_hour
            or (daily or 0) >= config.requests_per_day
        ):
            return fallback, "title_matching"
        control.next_allowed_at = now + timedelta(seconds=config.min_interval_seconds)
        row = AssistantTurn(
            profile_id=profile_id,
            actor_id=current.user.id,
            session_id=current.session_id,
            purpose="search_grouping",
            idempotency_key="group:" + digest,
            request_fingerprint=digest,
            state="requesting",
            proposal={},
            expires_at=now + timedelta(hours=24),
            deadline=now + timedelta(seconds=config.timeout_seconds + 15),
        )
        session.add(row)
        await session.flush()
        receipt = row.id
    output, failure = None, None
    try:
        output = await generate_groups(config, public)
        grouping.validate(output, entries)
    except IntegrationError as error:
        failure = error
    except ValueError:
        failure = IntegrationError("gemini_response_invalid")
    try:
        async with planning.catalogue.write() as session:
            await planning.profile(session, profile_id, current, owner=True)
            control = await session.get(AssistantControl, 1, with_for_update=True)
            loaded = await session.get(AssistantTurn, receipt, with_for_update=True)
            assert loaded and control
            row = loaded
            if control.suspended or row.state != "requesting" or not unchanged(settings, config):
                row.state, row.proposal = "invalidated", {}
                return fallback, "title_matching"
            if failure:
                row.state, row.error_code = "failed", failure.code
                if failure.code in {
                    "gemini_timeout",
                    "gemini_unavailable",
                    "gemini_connection_failed",
                }:
                    row.state = "uncertain"
                if failure.retry_after:
                    now = await session.scalar(select(func.clock_timestamp()))
                    assert now
                    control.next_allowed_at = max(
                        control.next_allowed_at, now + timedelta(seconds=failure.retry_after)
                    )
                return fallback, "title_matching"
            assert output
            row.state, row.proposal = "proposed", output.model_dump(mode="json")
            return grouping.validate(output, entries), "gemini"
    except AppError:
        async with planning.db.sessions.begin() as session:
            await session.execute(
                update(AssistantTurn)
                .where(AssistantTurn.id == receipt, AssistantTurn.state == "requesting")
                .values(state="invalidated", proposal={})
            )
        raise
