"""Metadata observations never establish identity, language review or media permission."""

import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from media_platform.audit import audit
from media_platform.catalogue import conflict
from media_platform.config import Settings
from media_platform.db import Database
from media_platform.errors import AppError
from media_platform.metadata_schemas import MetadataDocumentInput
from media_platform.metadata_transport import request
from media_platform.models import MetadataDocument, MetadataSnapshot, User
from media_platform.planning import Planning
from media_platform.security import Principal


class Metadata:
    def __init__(self, db: Database, settings: Settings):
        self.db, self.settings, self.planning = db, settings, Planning(db)

    async def search(self, profile_id: uuid.UUID, query: str, current: Principal) -> dict[str, Any]:
        async with self.planning.catalogue.write() as session:
            await self.planning.profile(session, profile_id, current, owner=True)
        result = await request(self.settings, "search", query)
        async with self.planning.catalogue.write() as session:
            await self.planning.profile(session, profile_id, current, owner=True)
        return result

    async def preview(
        self, profile_id: uuid.UUID, show_id: int, current: Principal
    ) -> dict[str, Any]:
        async with self.planning.catalogue.write() as session:
            await self.planning.profile(session, profile_id, current, owner=True)
        result = await request(self.settings, "lookup", show_id)
        document = MetadataDocumentInput.model_validate(result["document"])
        async with self.planning.catalogue.write() as session:
            await self.planning.profile(session, profile_id, current, owner=True)
            now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
            row = MetadataSnapshot(
                actor_id=current.user.id,
                session_id=current.session_id,
                expires_at=now + timedelta(minutes=15),
                document=document.model_dump(mode="json"),
            )
            session.add(row)
            await session.flush()
            return {
                "id": str(row.id),
                "expires_at": row.expires_at.isoformat(),
                "document": row.document,
                "identity": "review_required",
                "synopsis": "english_review_required",
                "acquisition_ready": False,
            }

    async def import_snapshot(
        self,
        profile_id: uuid.UUID,
        snapshot_id: uuid.UUID,
        current: Principal,
        *,
        existing: AsyncSession | None = None,
    ) -> dict[str, Any]:
        async with self.planning.catalogue.write(existing) as session:
            await self.planning.profile(session, profile_id, current, owner=True)
            user = await session.get(User, current.user.id)
            if not user or user.role != "admin":
                raise AppError(
                    403, "forbidden", "Shared catalogue changes require an administrator."
                )
            row = await session.get(MetadataSnapshot, snapshot_id, with_for_update=True)
            if not row or row.actor_id != current.user.id or row.session_id != current.session_id:
                raise AppError(404, "not_found", "Metadata review not found.")
            if row.record_id:
                return {"record_id": str(row.record_id), "already_imported": True}
            if row.document.get("provider") == "aniliberty":
                raise AppError(
                    422,
                    "metadata_source_mismatch",
                    "Use the provider onboarding review for this snapshot.",
                )
            now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
            if row.expires_at <= now:
                raise conflict("metadata_review_expired")
            document = MetadataDocumentInput.model_validate(row.document)
            record = await self.planning.catalogue.ingest(
                document.observation, current.user.id, transaction=session
            )
            saved = await session.get(MetadataDocument, record.id)
            if not saved:
                saved = MetadataDocument(record_id=record.id)
                session.add(saved)
            saved.revision, saved.fetched_at, saved.document = (
                record.revision,
                document.observation.observed_at,
                row.document,
            )
            row.record_id = record.id
            audit(
                session, "metadata.imported", current.user.id, record.id, revision=record.revision
            )
            return {
                "record_id": str(record.id),
                "revision": record.revision,
                "identity": "review_required",
                "synopsis": "english_review_required",
                "acquisition_ready": False,
            }
