"""Private, expiring AniLiberty metadata/file previews without media acquisition."""

import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select

from media_platform.config import Settings
from media_platform.db import Database
from media_platform.discovery import discover
from media_platform.models import MetadataSnapshot
from media_platform.planning import Planning
from media_platform.security import Principal


class ProviderOnboarding:
    def __init__(self, db: Database, settings: Settings):
        self.db, self.settings, self.planning = db, settings, Planning(db)

    async def fetch(
        self, profile_id: uuid.UUID, action: dict[str, Any], current: Principal
    ) -> dict[str, Any]:
        async with self.planning.catalogue.write() as session:
            await self.planning.profile(session, profile_id, current, owner=True)
        if action["op"] == "anime_search":
            return await discover(self.settings, action["query"], browse={"operation": "search"})
        result = await discover(
            self.settings,
            "",
            browse={
                "operation": "preview",
                "release_id": action["release_id"],
                "torrent_id": action.get("torrent_id"),
            },
        )
        async with self.planning.catalogue.write() as session:
            await self.planning.profile(session, profile_id, current, owner=True)
            now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
            snapshot = MetadataSnapshot(
                actor_id=current.user.id,
                session_id=current.session_id,
                expires_at=now + timedelta(minutes=15),
                document={"provider": "aniliberty", "preview": result},
            )
            session.add(snapshot)
            await session.flush()
            return {"snapshot_id": str(snapshot.id), "preview": result}
