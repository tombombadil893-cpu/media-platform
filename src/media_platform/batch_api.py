import uuid
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, Query
from sqlalchemy import select

from media_platform.batch_schemas import BatchCreate, BatchExecute, BatchSkip
from media_platform.batches import Batches
from media_platform.errors import AppError
from media_platform.models import DownloadBatch
from media_platform.planning_schemas import ConfirmPlan, PlanVersion
from media_platform.security import Principal


def add_batch_routes(app: FastAPI, batches: Batches, principal: Callable[..., Any]) -> None:
    Current = Annotated[Principal, Depends(principal)]
    prefix = "/api/v1/batches"

    @app.post(prefix, status_code=201)
    async def create(
        data: BatchCreate,
        current: Current,
        idempotency_key: Annotated[
            str, Header(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.:-]+$")
        ],
    ) -> Any:
        return await batches.create(data, idempotency_key, current)

    @app.get(prefix + "/profiles/{profile_id}")
    async def listing(
        profile_id: uuid.UUID,
        current: Current,
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
        offset: Annotated[int, Query(ge=0, le=100000)] = 0,
    ) -> Any:
        async with batches.db.sessions() as session:
            await batches.planning.profile(session, profile_id, current)
            rows = (
                await session.scalars(
                    select(DownloadBatch)
                    .where(DownloadBatch.profile_id == profile_id)
                    .order_by(DownloadBatch.created_at.desc(), DownloadBatch.id)
                    .offset(offset)
                    .limit(limit)
                )
            ).all()
            return [
                {
                    "id": r.id,
                    "title_id": r.title_id,
                    "state": r.state,
                    "version": r.version,
                    "created_at": r.created_at,
                    "expires_at": r.expires_at,
                }
                for r in rows
            ]

    @app.get(prefix + "/{batch_id}")
    async def get(batch_id: uuid.UUID, current: Current) -> Any:
        async with batches.db.sessions() as session:
            row = await session.get(DownloadBatch, batch_id)
            if row is None:
                raise AppError(404, "not_found", "Batch not found.")
            await batches.planning.profile(session, row.profile_id, current)
            return await batches.view(session, row)

    @app.post(prefix + "/{batch_id}/challenge")
    async def challenge(batch_id: uuid.UUID, data: PlanVersion, current: Current) -> Any:
        return await batches.challenge(batch_id, data, current)

    @app.post(prefix + "/{batch_id}/confirm")
    async def confirm(batch_id: uuid.UUID, data: ConfirmPlan, current: Current) -> Any:
        return await batches.confirm(batch_id, data, current)

    @app.post(prefix + "/{batch_id}/execute")
    async def execute(batch_id: uuid.UUID, data: BatchExecute, current: Current) -> Any:
        return await batches.execute(batch_id, data, current)

    @app.post(prefix + "/{batch_id}/cancel")
    async def cancel(batch_id: uuid.UUID, data: PlanVersion, current: Current) -> Any:
        return await batches.cancel(batch_id, data, current)

    @app.post(prefix + "/{batch_id}/skip")
    async def skip(batch_id: uuid.UUID, data: BatchSkip, current: Current) -> Any:
        return await batches.skip(batch_id, data, current)
