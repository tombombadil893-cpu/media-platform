"""Optional read-only proposals. Model output never invokes acquisition or mutation APIs."""

import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from media_platform.assistant_schemas import AssistantRequest, ModelProposal
from media_platform.audit import audit
from media_platform.catalogue import conflict, fingerprint
from media_platform.config import Settings
from media_platform.db import Database
from media_platform.errors import AppError
from media_platform.gemini_settings import effective, unchanged
from media_platform.gemini_transport import configured, generate
from media_platform.integration_config import IntegrationError
from media_platform.models import (
    AssistantControl,
    AssistantTurn,
    CatalogueEpisode,
    CataloguePart,
    Profile,
    User,
)
from media_platform.planning import Planning
from media_platform.security import Principal


class Assistant:
    def __init__(self, db: Database, settings: Settings):
        self.db, self.settings = db, settings
        self.planning = Planning(db)

    async def context(
        self, session: AsyncSession, profile: Profile, episode_id: uuid.UUID | None
    ) -> dict[str, Any]:
        if episode_id is None:
            return {
                "public": {"episode": None, "options": [], "truncated": False},
                "references": {},
            }
        episode = await session.get(CatalogueEpisode, episode_id)
        if not episode:
            raise AppError(404, "not_found", "Episode not found.")
        title = await self.planning.catalogue.title(session, episode.title_id)
        part = await session.get(CataloguePart, episode.part_id)
        assert part
        effective = await self.planning.effective_policy(session, profile, title)
        choices = await self.planning._choices(session, episode_id, effective, None)
        references, options = {}, []
        for index, choice in enumerate(choices[:20]):
            ref = f"c{index}"
            audio = choice.get("audio") or {}
            group = audio.get("group") or {}
            references[ref] = choice
            options.append(
                {
                    "ref": ref,
                    "eligible": choice["eligible"],
                    "provider": choice["provider"],
                    "quality": choice["quality"],
                    "audio": {
                        "language": audio.get("language"),
                        "kind": audio.get("kind"),
                        "dub_group": group.get("name"),
                    },
                    "reasons": choice["reasons"],
                    "pending_checks": choice.get("pending_checks", []),
                }
            )
        return {
            "public": {
                "episode": {
                    "title": title.name,
                    "part": part.name,
                    "season": part.season,
                    "number": episode.number,
                },
                "saved_policy": {
                    "audio_language": effective["audio_language"],
                    "audio_mode": effective["rules"]["audio_mode"],
                    "resolutions": effective["rules"]["resolutions"],
                },
                "options": options,
                "truncated": len(choices) > 20,
            },
            "references": references,
        }

    def validate(
        self, proposed: ModelProposal, context: dict[str, Any], episode_id: uuid.UUID | None
    ) -> dict[str, Any]:
        result = proposed.model_dump(mode="json", exclude_none=True, exclude={"candidate_ref"})
        if proposed.action in {"review_candidate", "explain_options"}:
            if episode_id is None:
                raise IntegrationError("gemini_response_invalid")
            result["episode_id"] = str(episode_id)
        if proposed.action == "review_candidate":
            selected = context["references"].get(proposed.candidate_ref)
            if not selected or not selected["eligible"]:
                raise IntegrationError("gemini_response_invalid")
            result["candidate_id"] = selected["candidate_id"]
            result["dependencies_hash"] = fingerprint(selected["dependencies"])
            audio, quality = selected.get("audio") or {}, selected["quality"]
            episode = context["public"]["episode"]
            group = audio.get("group") or {}
            result["summary"] = (
                f"{episode['title'][:100]} / {episode['part'][:60]} / episode {episode['number']}. "
                f"{quality['resolution']}p {quality['video_codec']}; {quality['size_bytes']} bytes. "
                f"Audio: {audio.get('language')} / {audio.get('kind')} / "
                f"{group.get('name', 'no reviewed DUB group')[:80]}. Saved policy applies."
            )
        return result

    async def view(
        self, session: AsyncSession, row: AssistantTurn, profile: Profile
    ) -> dict[str, Any]:
        now = await session.scalar(select(func.clock_timestamp()))
        assert now
        if row.state == "requesting" and row.deadline <= now:
            row.state, row.error_code, row.proposal = "uncertain", "assistant_interrupted", {}
        if row.state == "proposed":
            stale = row.expires_at <= now
            if not stale and row.proposal.get("action") == "review_candidate":
                context = await self.context(session, profile, row.episode_id)
                choice = next(
                    (
                        c
                        for c in context["references"].values()
                        if c["candidate_id"] == row.proposal["candidate_id"]
                    ),
                    None,
                )
                stale = (
                    not choice
                    or not choice["eligible"]
                    or fingerprint(choice["dependencies"]) != row.proposal["dependencies_hash"]
                )
            if stale:
                row.state, row.error_code, row.proposal = (
                    "invalidated",
                    "assistant_proposal_stale",
                    {},
                )
        proposal = {k: v for k, v in row.proposal.items() if k != "dependencies_hash"}
        action = proposal.get("action")
        command = None
        if action in {"search_local", "search_provider"}:
            command = ("/search " if action == "search_local" else "/provider ") + proposal["query"]
        elif action == "review_candidate":
            command = f"/select {proposal['episode_id']} {proposal['candidate_id']}"
        elif action == "explain_options":
            command = f"/options {proposal['episode_id']}"
        elif action in {
            "show_downloads",
            "show_library",
            "show_watches",
            "show_health",
            "show_storage",
            "show_missing",
            "show_upcoming",
            "show_largest",
            "show_diagnostics",
            "show_calendar",
        }:
            command = "/" + action.removeprefix("show_")
        elif action in {
            "discover_plot",
            "similar_titles",
            "request_batch",
            "find_missing",
            "check_dub",
            "manage_watch",
            "manage_preferences",
        }:
            command = f"/assist {row.id}"
        answer = None
        if action in {"show_largest", "show_diagnostics", "show_calendar"}:
            from media_platform.catalogue_schedule import calendar
            from media_platform.chat_diagnostics import diagnostics, largest

            user = await session.get(User, row.actor_id)
            assert user
            if action == "show_largest":
                answer = await largest(session, Principal(user, row.session_id))
            elif action == "show_diagnostics":
                answer = await diagnostics(session, row.profile_id)
            else:
                answer = await calendar(session, row.profile_id)
        return {
            "id": str(row.id),
            "state": row.state,
            "expires_at": row.expires_at.isoformat(),
            "proposal": proposal,
            "command": command,
            "error_code": row.error_code,
            "execution": "human_review_required",
            "answer": answer,
        }

    async def propose(
        self, profile_id: uuid.UUID, data: AssistantRequest, key: str, current: Principal
    ) -> dict[str, Any]:
        try:
            config = effective(self.settings)
            configured(config)
        except IntegrationError as error:
            raise AppError(
                409, error.code, "Assistant unavailable; ordinary commands remain available."
            ) from None
        request_hash = fingerprint(
            {
                "message": data.message.get_secret_value(),
                "episode_id": str(data.episode_id),
                "endpoint": config.base_url,
                "model": config.model,
                "configuration_revision": config.runtime_revision,
            }
        )
        async with self.planning.catalogue.write() as session:
            profile = await self.planning.profile(session, profile_id, current, owner=True)
            await session.execute(
                insert(AssistantControl).values(id=1, suspended=False).on_conflict_do_nothing()
            )
            control = await session.get(AssistantControl, 1, with_for_update=True)
            assert control
            if not unchanged(self.settings, config):
                raise conflict("gemini_configuration_changed")
            if control.suspended:
                raise AppError(
                    409,
                    "assistant_restore_review_required",
                    "Review the restored connection first.",
                )
            previous = await session.scalar(
                select(AssistantTurn)
                .where(
                    AssistantTurn.profile_id == profile_id,
                    AssistantTurn.actor_id == current.user.id,
                    AssistantTurn.idempotency_key == key,
                )
                .with_for_update()
            )
            if previous:
                if (
                    previous.purpose != "navigation"
                    or previous.session_id != current.session_id
                    or previous.request_fingerprint != request_hash
                ):
                    raise conflict("idempotency_conflict")
                return await self.view(session, previous, profile)
            now = await session.scalar(select(func.clock_timestamp()))
            assert now
            count = await session.scalar(
                select(func.count())
                .select_from(AssistantTurn)
                .where(
                    AssistantTurn.actor_id == current.user.id,
                    AssistantTurn.created_at > now - timedelta(hours=1),
                )
            )
            daily = await session.scalar(
                select(func.count())
                .select_from(AssistantTurn)
                .where(AssistantTurn.created_at > now - timedelta(days=1))
            )
            if (
                control.next_allowed_at > now
                or (count or 0) >= config.requests_per_hour
                or (daily or 0) >= config.requests_per_day
            ):
                raise AppError(
                    429, "assistant_rate_limited", "Wait before requesting another proposal."
                )
            context = await self.context(session, profile, data.episode_id)
            control.next_allowed_at = now + timedelta(seconds=config.min_interval_seconds)
            row = AssistantTurn(
                profile_id=profile_id,
                actor_id=current.user.id,
                session_id=current.session_id,
                episode_id=data.episode_id,
                idempotency_key=key,
                request_fingerprint=request_hash,
                state="requesting",
                proposal={},
                expires_at=now + timedelta(minutes=10),
                deadline=now + timedelta(seconds=config.timeout_seconds + 15),
            )
            session.add(row)
            await session.flush()
            turn_id = row.id
            audit(session, "assistant.requested", current.user.id, turn_id)
        proposal, failure = {}, None
        try:
            output = await generate(
                config,
                {"request": data.message.get_secret_value(), "context": context["public"]},
            )
            proposal = self.validate(output, context, data.episode_id)
        except IntegrationError as error:
            failure = error
        try:
            async with self.planning.catalogue.write() as session:
                profile = await self.planning.profile(session, profile_id, current, owner=True)
                control = await session.get(AssistantControl, 1, with_for_update=True)
                loaded = await session.get(AssistantTurn, turn_id, with_for_update=True)
                assert loaded and control
                row = loaded
                if control.suspended or not unchanged(self.settings, config):
                    row.state, row.proposal, row.error_code = (
                        "invalidated",
                        {},
                        "assistant_restore_review_required",
                    )
                if row.state == "requesting":
                    if failure:
                        row.state = (
                            "uncertain"
                            if failure.code
                            in {"gemini_timeout", "gemini_connection_failed", "gemini_unavailable"}
                            else "failed"
                        )
                        row.error_code = failure.code
                        if failure.retry_after:
                            now = await session.scalar(select(func.clock_timestamp()))
                            assert now
                            control.next_allowed_at = max(
                                control.next_allowed_at,
                                now + timedelta(seconds=failure.retry_after),
                            )
                    else:
                        row.state, row.proposal = "proposed", proposal
                    audit(session, "assistant.finished", current.user.id, row.id, state=row.state)
                return await self.view(session, row, profile)
        except AppError:
            # A grant may be revoked during the remote call. Never publish its result.
            async with self.db.sessions.begin() as session:
                await session.execute(
                    update(AssistantTurn)
                    .where(AssistantTurn.id == turn_id, AssistantTurn.state == "requesting")
                    .values(state="invalidated", proposal={}, error_code="assistant_grant_revoked")
                )
            raise

    async def get(
        self, profile_id: uuid.UUID, turn_id: uuid.UUID, current: Principal
    ) -> dict[str, Any]:
        async with self.planning.catalogue.write() as session:
            profile = await self.planning.profile(session, profile_id, current, owner=True)
            row = await session.get(AssistantTurn, turn_id, with_for_update=True)
            if (
                not row
                or row.purpose != "navigation"
                or row.profile_id != profile_id
                or row.actor_id != current.user.id
                or row.session_id != current.session_id
            ):
                raise AppError(404, "not_found", "Proposal not found.")
            return await self.view(session, row, profile)


def reply(value: dict[str, Any]) -> str:
    if value["state"] != "proposed":
        return (
            f"Assistant: {value['error_code'] or value['state']}. "
            f"/proposal {value['id']} checks this receipt. Ordinary /search and /options remain available."
        )
    proposal = value["proposal"]
    if value.get("answer"):
        return value["answer"] + f"\n{value['command']} refreshes this database snapshot."
    if proposal["action"] == "clarify":
        return {
            "needs_episode": "Choose an episode with /title, then use /askep EPISODE_ID YOUR_REQUEST.",
            "unclear_request": "Please specify the title or the release choice you want help with.",
            "unsupported_action": "That change needs the app's ordinary controls; use /help.",
        }[proposal["clarification"]]
    return (
        "Suggested next step: "
        + proposal.get("summary", proposal.get("query", proposal["action"]))
        + f"\n{value['command']}\nReview the selection before confirming a download. "
        + f"Proposal expires {value['expires_at']}.\n/proposal {value['id']}"
    )
