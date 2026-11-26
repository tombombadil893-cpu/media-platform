import uuid
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, Query

from media_platform.acquisition import Acquisition
from media_platform.acquisition_schemas import (
    DiscoverySearch,
    ProviderPreview,
    Selection,
    WatchChange,
)
from media_platform.download_schemas import TransferView
from media_platform.planning_schemas import ChallengeResult, ConfirmPlan, PlanVersion
from media_platform.security import Principal, digest
from media_platform.tracking_schemas import WatchSet, WatchView


def add_acquisition_routes(
    app: FastAPI, service: Acquisition, principal: Callable[..., Any]
) -> None:
    Current = Annotated[Principal, Depends(principal)]
    prefix = "/api/v1/acquisition/profiles/{profile_id}"

    @app.post(prefix + "/provider-preview")
    async def provider_preview(
        profile_id: uuid.UUID, data: ProviderPreview, current: Current
    ) -> Any:
        from media_platform.provider_onboarding import ProviderOnboarding

        return await ProviderOnboarding(service.db, service.settings).fetch(
            profile_id, {"op": "anime_preview", **data.model_dump()}, current
        )

    @app.post(prefix + "/search")
    async def search(profile_id: uuid.UUID, data: DiscoverySearch, current: Current) -> Any:
        return await service.search(profile_id, data, current)

    @app.get(prefix + "/titles/{title_id}")
    async def title(
        profile_id: uuid.UUID,
        title_id: uuid.UUID,
        current: Current,
        offset: Annotated[int, Query(ge=0, le=100000)] = 0,
    ) -> Any:
        return await service.title(profile_id, title_id, current, offset)

    @app.get(prefix + "/episodes/{episode_id}/options")
    async def options(profile_id: uuid.UUID, episode_id: uuid.UUID, current: Current) -> Any:
        return await service.options(profile_id, episode_id, current)

    @app.post(prefix + "/selections", status_code=201)
    async def selection(
        profile_id: uuid.UUID,
        data: Selection,
        current: Current,
        idempotency_key: Annotated[str, Header(min_length=1, max_length=128)],
    ) -> Any:
        return await service.select(profile_id, data, idempotency_key, current)

    @app.post(prefix + "/plans/{plan_id}/challenge", response_model=ChallengeResult)
    async def challenge(
        profile_id: uuid.UUID, plan_id: uuid.UUID, data: PlanVersion, current: Current
    ) -> Any:
        return await service.challenge(profile_id, plan_id, data.version, current)

    @app.post(prefix + "/plans/{plan_id}/confirm", response_model=TransferView)
    async def confirm(
        profile_id: uuid.UUID, plan_id: uuid.UUID, data: ConfirmPlan, current: Current
    ) -> Any:
        return await service.confirm(
            profile_id, plan_id, data.version, digest(data.token.get_secret_value()), current
        )

    @app.get(prefix + "/watches")
    async def watches(profile_id: uuid.UUID, current: Current) -> Any:
        return await service.watches(profile_id, current)

    @app.put(prefix + "/watches", response_model=WatchView)
    async def watch(profile_id: uuid.UUID, data: WatchSet, current: Current) -> Any:
        return await service.tracking.set_watch(profile_id, data, current)

    @app.patch(prefix + "/watches/{watch_id}", response_model=WatchView)
    async def change(
        profile_id: uuid.UUID, watch_id: uuid.UUID, data: WatchChange, current: Current
    ) -> Any:
        return await service.change_watch(profile_id, watch_id, data, current)
