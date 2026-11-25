import uuid
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Query
from sqlalchemy import select

from media_platform.download_schemas import (
    AssetView,
    ExecutePlan,
    ResourceCreate,
    ResourceView,
    TransferAction,
    TransferView,
)
from media_platform.downloads import Downloads
from media_platform.errors import AppError
from media_platform.models import ImportJournal, LibraryAsset, StorageRoot, TorrentTask, Transfer
from media_platform.security import Principal
from media_platform.torrent_schemas import (
    TorrentInspect,
    TorrentResourceCreate,
    TorrentResourceView,
    TorrentTaskView,
)
from media_platform.torrents import Torrents


def add_download_routes(
    app: FastAPI, downloads: Downloads, principal: Callable[..., Any], admin: Callable[..., Any]
) -> None:
    Current = Annotated[Principal, Depends(principal)]
    Admin = Annotated[Principal, Depends(admin)]
    Limit = Annotated[int, Query(ge=1, le=100)]
    Offset = Annotated[int, Query(ge=0, le=100000)]
    prefix = "/api/v1/downloads"

    @app.get(prefix + "/storage")
    async def storage(current: Admin) -> Any:
        async with downloads.db.sessions() as session:
            rows = (await session.scalars(select(StorageRoot).order_by(StorageRoot.kind))).all()
            return [{"id": row.id, "kind": row.kind, "path": row.path} for row in rows]

    @app.post(prefix + "/resources", response_model=ResourceView, status_code=201)
    async def resource(data: ResourceCreate, current: Admin) -> Any:
        return await downloads.add_resource(data, current.user.id)

    @app.post(prefix + "/torrent-resources", response_model=TorrentResourceView, status_code=201)
    async def torrent_resource(data: TorrentResourceCreate, current: Admin) -> Any:
        return await Torrents(downloads.db, downloads.settings).add_resource(data, current.user.id)

    @app.post(prefix + "/torrent-inspect")
    async def torrent_inspect(data: TorrentInspect, current: Admin) -> Any:
        from media_platform.torrent_meta import inspect

        return inspect(data.metainfo_base64.get_secret_value())

    @app.get(prefix + "/{transfer_id}/torrent", response_model=TorrentTaskView)
    async def torrent_task(transfer_id: uuid.UUID, current: Current) -> Any:
        async with downloads.db.sessions() as session:
            row = await session.get(Transfer, transfer_id)
            if row is None:
                raise AppError(404, "not_found", "Download not found.")
            await downloads.planning.profile(session, row.profile_id, current)
            task = await session.get(TorrentTask, transfer_id)
            if task is None:
                raise AppError(404, "not_found", "Torrent task not found.")
            return task

    @app.post(prefix + "/execute", response_model=TransferView, status_code=201)
    async def execute(data: ExecutePlan, current: Current) -> Any:
        return await downloads.execute(data, current)

    @app.get(prefix + "/profiles/{profile_id}", response_model=list[TransferView])
    async def transfers(
        profile_id: uuid.UUID, current: Current, limit: Limit = 50, offset: Offset = 0
    ) -> Any:
        async with downloads.db.sessions() as session:
            await downloads.planning.profile(session, profile_id, current)
            rows = (
                await session.scalars(
                    select(Transfer)
                    .where(Transfer.profile_id == profile_id)
                    .order_by(Transfer.created_at.desc(), Transfer.id)
                    .offset(offset)
                    .limit(limit)
                )
            ).all()
            return [await downloads.view(session, row) for row in rows]

    @app.get(prefix + "/{transfer_id}", response_model=TransferView)
    async def transfer(transfer_id: uuid.UUID, current: Current) -> Any:
        async with downloads.db.sessions() as session:
            row = await session.get(Transfer, transfer_id)
            if row is None:
                raise AppError(404, "not_found", "Download not found.")
            await downloads.planning.profile(session, row.profile_id, current)
            return await downloads.view(session, row)

    @app.post(prefix + "/{transfer_id}/actions", response_model=TransferView)
    async def action(transfer_id: uuid.UUID, data: TransferAction, current: Current) -> Any:
        return await downloads.action(transfer_id, data, current)

    @app.get(prefix + "/{transfer_id}/asset", response_model=AssetView)
    async def asset(transfer_id: uuid.UUID, current: Current) -> Any:
        async with downloads.db.sessions() as session:
            row = await session.get(Transfer, transfer_id)
            if row is None:
                raise AppError(404, "not_found", "Download not found.")
            await downloads.planning.profile(session, row.profile_id, current)
            asset = await session.get(LibraryAsset, row.asset_id) if row.asset_id else None
            if row.state != "completed" or asset is None:
                raise AppError(404, "not_found", "Verified library asset not available.")
            if asset.integrity_state in {"missing", "corrupt", "unsafe"}:
                raise AppError(
                    409,
                    "library_asset_" + asset.integrity_state,
                    "The last library scan found a problem with this file.",
                )
            journal = await session.get(ImportJournal, row.id)
            view = AssetView.model_validate(asset)
            # Byte identity is shared; the verified stream selection belongs to
            # this transfer/profile, not whichever profile imported the bytes first.
            if journal:
                view.media_report = journal.media_report
            return view
