import uuid
from collections.abc import Callable
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, Query, Response
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert

from media_platform import gemini_settings
from media_platform.audit import audit
from media_platform.errors import AppError
from media_platform.gemini_transport import configured
from media_platform.integration_config import IntegrationError, connection_status, credential
from media_platform.models import (
    AssistantControl,
    AssistantTurn,
    AuthSession,
    TelegramBinding,
    TelegramEvent,
    TelegramState,
    User,
)
from media_platform.schemas import Input
from media_platform.security import Principal
from media_platform.telegram_service import Telegram, bot_key


class Reactivate(Input):
    confirm: Literal[True]


def add_integration_routes(
    app: FastAPI, service: Telegram, principal: Callable[..., Any], admin: Callable[..., Any]
) -> None:
    Current = Annotated[Principal, Depends(principal)]
    Admin = Annotated[Principal, Depends(admin)]
    prefix = "/api/v1/integrations"

    @app.get(prefix + "/gemini/settings")
    async def gemini_settings_get(current: Admin) -> Any:
        try:
            return gemini_settings.public(service.settings)
        except IntegrationError as error:
            raise AppError(409, error.code, "Private Gemini settings could not be read.") from None

    @app.put(prefix + "/gemini/settings")
    async def gemini_settings_put(data: gemini_settings.GeminiUpdate, current: Admin) -> Any:
        try:
            async with service.db.sessions.begin() as session:
                user = await session.get(User, current.user.id, with_for_update=True)
                auth = await session.get(AuthSession, current.session_id, with_for_update=True)
                now = await session.scalar(select(func.clock_timestamp()))
                assert now
                if (
                    not user
                    or not user.active
                    or user.role != "admin"
                    or not auth
                    or auth.user_id != user.id
                    or auth.revoked_at
                    or auth.expires_at <= now
                ):
                    raise AppError(403, "forbidden", "An active administrator session is required.")
                await session.execute(
                    insert(AssistantControl).values(id=1, suspended=False).on_conflict_do_nothing()
                )
                await session.get(AssistantControl, 1, with_for_update=True)
                result = gemini_settings.save(service.settings, data)
                await session.execute(
                    update(AssistantTurn)
                    .where(AssistantTurn.state.in_(["requesting", "proposed"]))
                    .values(
                        state="invalidated", proposal={}, error_code="gemini_configuration_changed"
                    )
                )
                audit(
                    session,
                    "gemini.settings_updated",
                    current.user.id,
                    enabled=data.enabled,
                    search_grouping=data.search_grouping,
                    key_replaced=data.api_key is not None,
                    key_removed=data.remove_key,
                )
            return result
        except IntegrationError as error:
            messages = {
                "gemini_settings_conflict": "Settings changed elsewhere. Reload this page before saving.",
                "gemini_endpoint_requires_new_key": "Enter a new key or remove the saved key when changing the endpoint.",
                "gemini_free_configuration_required": "Add an endpoint, model and key, and confirm the project has billing disabled before enabling Gemini.",
            }
            raise AppError(
                409,
                error.code,
                messages.get(
                    error.code,
                    "Gemini settings could not be saved. Check the fields and try again.",
                ),
            ) from None

    @app.post(prefix + "/gemini/reactivate")
    async def gemini_reactivate(data: Reactivate, current: Admin) -> Any:
        try:
            config = gemini_settings.effective(service.settings)
            configured(config)
            credential(config)
        except IntegrationError as error:
            raise AppError(
                409, error.code, "Configure Gemini before reviewing activation."
            ) from None
        async with service.db.sessions.begin() as session:
            state = await session.get(AssistantControl, 1, with_for_update=True)
            if state:
                state.suspended = False
            audit(session, "assistant.restore_reviewed", current.user.id)
        return {"status": "reviewed", "old_proposals_invalidated": True}

    @app.post(prefix + "/telegram/reactivate")
    async def reactivate(data: Reactivate, current: Admin) -> Any:
        try:
            key = bot_key(service.settings)
        except IntegrationError as error:
            raise AppError(
                409, error.code, "Configure Telegram before reviewing activation."
            ) from None
        async with service.db.sessions.begin() as session:
            state = await session.get(TelegramState, key, with_for_update=True)
            if state:
                state.suspended = False
            audit(session, "telegram.restore_reviewed", current.user.id)
        return {"status": "reviewed", "new_pairing_required": True}

    @app.get(prefix)
    async def status(current: Admin) -> Any:
        try:
            gemini_status = connection_status(gemini_settings.effective(service.settings), True)
        except IntegrationError as error:
            gemini_status = {"enabled": False, "implemented": True, "state": error.code}
        async with service.db.sessions() as session:
            last_poll = await session.scalar(
                select(TelegramState.last_poll_at)
                .order_by(TelegramState.last_poll_at.desc().nullslast())
                .limit(1)
            )
            assistant_control = await session.get(AssistantControl, 1)
        return {
            "telegram": {
                **connection_status(service.settings.telegram, True),
                "last_poll_at": last_poll,
            },
            "gemini": {
                **gemini_status,
                "restore_review_required": bool(assistant_control and assistant_control.suspended),
            },
        }

    @app.post(prefix + "/telegram/profiles/{profile_id}/pairing", status_code=201)
    async def pair(profile_id: uuid.UUID, current: Current) -> Any:
        try:
            return await service.issue(profile_id, current)
        except IntegrationError as error:
            raise AppError(
                409, error.code, "Configure and enable Telegram before linking a profile."
            ) from None

    @app.get(prefix + "/telegram/bindings")
    async def bindings(current: Current) -> Any:
        async with service.db.sessions() as session:
            rows = (
                await session.scalars(
                    select(TelegramBinding)
                    .where(
                        TelegramBinding.user_id == current.user.id,
                    )
                    .order_by(TelegramBinding.created_at.desc())
                    .limit(100)
                )
            ).all()
            return [
                {
                    "id": b.id,
                    "profile_id": b.profile_id,
                    "session_id": b.session_id,
                    "created_at": b.created_at,
                    "active": await service.grant(session, b) is not None,
                }
                for b in rows
            ]

    @app.delete(prefix + "/telegram/bindings/{binding_id}", status_code=204)
    async def unlink(binding_id: uuid.UUID, current: Current) -> Response:
        await service.revoke(binding_id, current)
        return Response(status_code=204)

    @app.get(prefix + "/telegram/deliveries")
    async def deliveries(current: Current, limit: Annotated[int, Query(ge=1, le=100)] = 50) -> Any:
        async with service.db.sessions() as session:
            rows = (
                await session.scalars(
                    select(TelegramEvent)
                    .join(TelegramBinding)
                    .where(
                        TelegramBinding.user_id == current.user.id,
                    )
                    .order_by(TelegramEvent.created_at.desc())
                    .limit(limit)
                )
            ).all()
            return [
                {
                    "id": e.id,
                    "binding_id": e.binding_id,
                    "kind": e.kind,
                    "state": e.state,
                    "created_at": e.created_at,
                }
                for e in rows
            ]
