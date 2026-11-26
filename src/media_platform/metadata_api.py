import uuid
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import Depends, FastAPI

from media_platform.metadata import Metadata
from media_platform.metadata_schemas import (
    MetadataImport,
    MetadataLookup,
    MetadataQuery,
    RetrievalQuery,
)
from media_platform.security import Principal


def add_metadata_routes(app: FastAPI, service: Metadata, principal: Callable[..., Any]) -> None:
    Current = Annotated[Principal, Depends(principal)]
    prefix = "/api/v1/metadata/profiles/{profile_id}"

    @app.post(prefix + "/search")
    async def search(
        profile_id: uuid.UUID, data: MetadataQuery, current: Current
    ) -> dict[str, Any]:
        return await service.search(profile_id, data.query, current)

    @app.post(prefix + "/preview")
    async def preview(
        profile_id: uuid.UUID, data: MetadataLookup, current: Current
    ) -> dict[str, Any]:
        return await service.preview(profile_id, data.show_id, current)

    @app.post(prefix + "/import")
    async def import_snapshot(
        profile_id: uuid.UUID, data: MetadataImport, current: Current
    ) -> dict[str, Any]:
        return await service.import_snapshot(profile_id, data.snapshot_id, current)

    @app.post(prefix + "/discover")
    async def discover(
        profile_id: uuid.UUID, data: RetrievalQuery, current: Current
    ) -> dict[str, Any]:
        from media_platform.retrieval import Retrieval

        return await Retrieval(service.db).search(profile_id, data, current)
