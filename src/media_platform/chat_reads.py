"""Bounded chat summaries: profile episodes, reviewed synopses and redacted operations."""

import uuid
from typing import Any

from sqlalchemy import func, select

from media_platform import __version__
from media_platform.catalogue_schedule import calendar
from media_platform.chat_diagnostics import diagnostics, largest
from media_platform.config import Settings
from media_platform.db import Database
from media_platform.errors import AppError
from media_platform.models import (
    CatalogueEpisode,
    CataloguePart,
    CatalogueTitle,
    ProviderFeed,
    SourceRecord,
    TitleMapping,
    TrackingEpisode,
    User,
    Watch,
)
from media_platform.operations import Operations
from media_platform.planning import Planning
from media_platform.security import Principal

HELP = (
    "\nDiagnostics: /diagnostics, /largest [OFFSET] (admin), /calendar [OFFSET]."
    "\nRead: /health, /storage (admin), /missing [OFFSET], /upcoming [OFFSET], "
    "/synopsis TITLE_ID (hidden until explicit reveal).\n"
    "Cancellation and watch commands show a review first; /approve REVIEW_ID TOKEN applies it."
)


def parse_read(words: list[str]) -> tuple[str, dict[str, Any]] | None:
    try:
        if len(words) == 1 and words[0] in {"/health", "/storage", "/diagnostics"}:
            return "chat_" + words[0][1:], {}
        if words and words[0] in {"/largest", "/calendar"} and len(words) in {1, 2}:
            offset = int(words[1]) if len(words) == 2 else 0
            if 0 <= offset <= 100000:
                return "chat_" + words[0][1:], {"offset": offset}
        if words and words[0] in {"/missing", "/upcoming"} and len(words) in {1, 2}:
            offset = int(words[1]) if len(words) == 2 else 0
            if 0 <= offset <= 100000:
                return "chat_" + words[0][1:], {"offset": offset}
        if len(words) in {2, 3, 4} and words[0] == "/synopsis":
            title = str(uuid.UUID(words[1]))
            reveal = len(words) >= 3 and words[2] == "reveal"
            offset = int(words[3]) if len(words) == 4 else 0
            if (len(words) == 2 or reveal) and 0 <= offset <= 100000:
                return "chat_synopsis", {"title_id": title, "reveal": reveal, "offset": offset}
    except ValueError:
        pass
    return None


def gib(value: int) -> str:
    return f"{value / 1073741824:.2f} GiB"


class ChatReads:
    def __init__(self, db: Database, settings: Settings):
        self.db, self.planning, self.operations = db, Planning(db), Operations(db, settings)

    async def read(
        self, profile_id: uuid.UUID, kind: str, payload: dict[str, Any], current: Principal
    ) -> str:
        async with self.planning.catalogue.write() as session:
            await self.planning.profile(session, profile_id, current, owner=True)
            if kind == "chat_diagnostics":
                return await diagnostics(session, profile_id)
            if kind == "chat_largest":
                return await largest(session, current, payload["offset"])
            if kind == "chat_calendar":
                return await calendar(session, profile_id, payload["offset"])
            if kind == "chat_health":
                return f"Media Platform {__version__}: service responding, database available. Use /downloads for current transfer progress."
            if kind == "chat_storage":
                user = await session.get(User, current.user.id)
                if not user or user.role != "admin":
                    raise AppError(403, "forbidden", "Storage totals require an administrator.")
                roots = await self.operations.storage_status()
                if not roots:
                    return "Storage is not enrolled. Ask the administrator to finish storage setup."
                lines = []
                for root in roots:
                    if root.get("error_code"):
                        lines.append(f"{root['kind']}: unavailable ({root['error_code']}).")
                    else:
                        lines.append(
                            f"{root['kind']}: {gib(root['free_bytes'])} free of {gib(root['total_bytes'])}; "
                            f"reservations {gib(root['reserved_bytes'])}; "
                            f"managed library {gib(root['managed_library_bytes'])}."
                            + (" Low-space warning." if root["warning"] else "")
                        )
                return (
                    "\n".join(lines)
                    + "\nShared filesystems may appear twice; do not add the totals."
                )
            if kind == "chat_synopsis":
                title_id = uuid.UUID(payload["title_id"])
                title = await self.planning.catalogue.title(session, title_id)
                value = await self.planning.catalogue.synopsis(title_id, payload["reveal"])
                if value["status"] != "available":
                    return "No current reviewed English synopsis is available for this title."
                if value["hidden"]:
                    return f"{title.name[:100]}: English synopsis hidden for spoilers.\n/synopsis {title_id} reveal"
                offset, text = payload["offset"], value["text"]
                chunk = text[offset : offset + 1200]
                if not chunk:
                    return f"End of synopsis. Restart with /synopsis {title_id} reveal"
                reply = (
                    f"{title.name[:100]} — reviewed English synopsis\n"
                    + chunk
                    + f"\nSource: {value['provider'][:80]}; {value['attribution'][:300]}\n"
                    f"Characters {offset + 1}–{offset + len(chunk)} of {len(text)}."
                )
                if offset + len(chunk) < len(text):
                    reply += f"\n/synopsis {title_id} reveal {offset + len(chunk)}"
                return reply
            if kind not in {"chat_missing", "chat_upcoming"}:
                raise AppError(422, "invalid_action", "Unsupported summary.")
            condition = TrackingEpisode.details["missing"].as_boolean().is_(True)
            if kind == "chat_upcoming":
                condition = TrackingEpisode.details["announced"].as_boolean().is_(
                    True
                ) & TrackingEpisode.details["available"].as_boolean().is_(False)
            query = (
                select(
                    TrackingEpisode,
                    CatalogueEpisode,
                    CataloguePart,
                    CatalogueTitle,
                    Watch,
                    ProviderFeed,
                )
                .join(Watch, Watch.id == TrackingEpisode.watch_id)
                .join(CatalogueEpisode, CatalogueEpisode.id == TrackingEpisode.episode_id)
                .join(CataloguePart, CataloguePart.id == CatalogueEpisode.part_id)
                .join(CatalogueTitle, CatalogueTitle.id == Watch.title_id)
                .join(SourceRecord, SourceRecord.id == Watch.record_id)
                .join(TitleMapping, TitleMapping.record_id == SourceRecord.id)
                .join(ProviderFeed, ProviderFeed.id == Watch.feed_id)
                .where(
                    Watch.profile_id == profile_id,
                    CatalogueEpisode.title_id == Watch.title_id,
                    TitleMapping.title_id == Watch.title_id,
                    TitleMapping.state == "confirmed",
                    TitleMapping.identity_fingerprint == SourceRecord.identity_fingerprint,
                    func.coalesce(TrackingEpisode.details["monitored"].as_boolean(), True),
                    condition,
                )
                .order_by(CatalogueTitle.id, CataloguePart.id, CatalogueEpisode.number, Watch.id)
                .offset(payload["offset"])
                .limit(6)
            )
            rows = (await session.execute(query)).all()
            lines = []
            for tracked, episode, part, title, watch, feed in rows[:5]:
                lines.append(
                    f"{title.name[:90]} / {part.name[:50]} / episode {episode.number}: {tracked.status}.\n"
                    f"Last checked {tracked.updated_at.isoformat()}; monitoring {'on' if watch.enabled else 'paused'}."
                    + (" Provider needs attention." if feed.error_code or not feed.enabled else "")
                    + f"\n/options {episode.id}"
                )
            reply = (
                "\n\n".join(lines)
                or "No matching episodes in this profile's current tracker snapshot."
            )
            reply += (
                "\nUpcoming means announced but unavailable; release dates are not supplied."
                if kind == "chat_upcoming"
                else "\nMissing means not downloaded in this profile; availability and DUB eligibility are separate."
            )
            reply += " Tracker snapshots may be incomplete or outdated."
            if len(rows) > 5:
                reply += f"\n/{kind.removeprefix('chat_')} {payload['offset'] + 5}"
            return reply
