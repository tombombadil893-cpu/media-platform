import uuid
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header

from media_platform.assistant import Assistant
from media_platform.assistant_schemas import AssistantRequest
from media_platform.security import Principal


def add_assistant_routes(app: FastAPI, service: Assistant, principal: Callable[..., Any]) -> None:
    Current = Annotated[Principal, Depends(principal)]
    prefix = "/api/v1/assistant/profiles/{profile_id}/proposals"

    @app.post(prefix, status_code=201)
    async def propose(
        profile_id: uuid.UUID,
        data: AssistantRequest,
        current: Current,
        idempotency_key: Annotated[str, Header(min_length=1, max_length=128)],
    ) -> Any:
        return await service.propose(profile_id, data, idempotency_key, current)

    @app.get(prefix + "/{turn_id}")
    async def proposal(profile_id: uuid.UUID, turn_id: uuid.UUID, current: Current) -> Any:
        return await service.get(profile_id, turn_id, current)
