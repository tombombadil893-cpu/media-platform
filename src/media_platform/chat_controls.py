"""Bounded, binding/session-scoped reviews; effects and consumption commit together."""

import hmac
import re
import secrets
import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from media_platform.acquisition import Acquisition
from media_platform.acquisition_schemas import WatchChange
from media_platform.audit import audit
from media_platform.catalogue import conflict, fingerprint
from media_platform.config import Settings
from media_platform.db import Database
from media_platform.download_schemas import TransferAction
from media_platform.errors import AppError
from media_platform.models import (
    CatalogueEpisode,
    ChatAction,
    DownloadPlan,
    ProfileMembership,
    ProviderFeed,
    SourceRecord,
    TelegramBinding,
    TelegramEvent,
    Transfer,
    Watch,
)
from media_platform.security import Principal, digest
from media_platform.tracking_schemas import WatchSet


def parse_approval(words: list[str]) -> tuple[str, dict[str, Any]] | None:
    try:
        if (
            len(words) == 3
            and words[0] == "/approve"
            and re.fullmatch(r"[A-Za-z0-9_-]{43}", words[2])
        ):
            return "chat_approve", {
                "action_id": str(uuid.UUID(words[1])),
                "token_hash": digest(words[2]),
            }
    except ValueError:
        pass
    return None


class ChatControls:
    def __init__(self, db: Database, settings: Settings):
        self.db, self.acquisition = db, Acquisition(db, settings)
        self.planning = self.acquisition.planning

    async def binding(
        self, session: AsyncSession, binding_id: uuid.UUID, current: Principal
    ) -> TelegramBinding:
        binding = await session.get(TelegramBinding, binding_id)
        if (
            not binding
            or binding.user_id != current.user.id
            or binding.session_id != current.session_id
            or binding.revoked_at is not None
        ):
            raise AppError(404, "not_found", "Connection not found.")
        await self.planning.profile(session, binding.profile_id, current, owner=True)
        if not await session.get(ProfileMembership, (binding.profile_id, current.user.id)):
            raise AppError(404, "not_found", "Connection not found.")
        return binding

    async def snapshot(
        self, session: AsyncSession, binding: TelegramBinding, kind: str, payload: dict[str, Any]
    ) -> tuple[dict[str, Any], str]:
        if kind == "cancel":
            row = await session.get(Transfer, uuid.UUID(payload["transfer_id"]))
            if not row or row.profile_id != binding.profile_id:
                raise AppError(404, "not_found", "Download not found.")
            if row.version != payload["version"]:
                raise conflict()
            if row.state in {"completed", "cancelled"}:
                raise conflict("download_" + row.state)
            plan = await session.get(DownloadPlan, row.plan_id)
            assert plan
            episode = await session.get(CatalogueEpisode, plan.episode_id)
            assert episode
            title = await self.planning.catalogue.title(session, episode.title_id)
            return {"id": str(row.id), "version": row.version, "plan": str(plan.id)}, (
                f"Review cancellation: {title.name[:100]} / episode {episode.number}.\n"
                f"Download {row.id}; version {row.version}; currently {row.state}.\n"
                "Cancellation stops this transfer. Library media and retained partial files are preserved."
            )
        watch = None
        if kind == "acq_change":
            data = WatchChange.model_validate({k: v for k, v in payload.items() if k != "watch_id"})
            watch = await session.get(Watch, uuid.UUID(payload["watch_id"]))
            if not watch or watch.profile_id != binding.profile_id:
                raise AppError(404, "not_found", "Watch not found.")
            if watch.version != data.version:
                raise conflict()
            values = WatchSet.model_validate(
                {
                    "feed_id": watch.feed_id,
                    "title_id": watch.title_id,
                    "version": watch.version,
                    "enabled": watch.enabled if data.enabled is None else data.enabled,
                    "automatic": watch.automatic,
                    "notifications": watch.notifications,
                    "monitoring_mode": data.monitoring_mode or watch.monitoring_mode,
                }
            )
        elif kind == "acq_watch":
            values = WatchSet.model_validate(payload)
            if values.automatic or values.version != 0:
                raise conflict("chat_automatic_grant_forbidden")
        else:
            raise AppError(422, "invalid_action", "Unsupported chat control.")
        feed = await session.get(ProviderFeed, values.feed_id)
        if not feed:
            raise AppError(404, "not_found", "Feed not found.")
        resolution = await self.planning.catalogue._resolve(session, feed.record_id)
        if resolution.status != "confirmed" or resolution.title_id != values.title_id:
            raise conflict("confirmed_title_required")
        if not watch and await session.scalar(
            select(Watch.id).where(
                Watch.profile_id == binding.profile_id, Watch.record_id == feed.record_id
            )
        ):
            raise conflict()
        record = await session.get(SourceRecord, feed.record_id)
        title = await self.planning.catalogue.title(session, values.title_id)
        assert record
        snapshot = {
            "values": values.model_dump(mode="json"),
            "feed_version": feed.version,
            "record_revision": record.revision,
            "mapping": resolution.model_dump(mode="json"),
        }
        old = (
            f"Currently enabled {watch.enabled}; {watch.monitoring_mode}.\n"
            if watch
            else "New watch.\n"
        )
        return snapshot, (
            f"Review monitoring: {title.name[:100]}.\n"
            + old
            + f"After approval: enabled {values.enabled}; {values.monitoring_mode}; "
            f"automatic {'on' if values.automatic else 'off'}.\n"
            "Existing downloads and library media are preserved. Saved download policy still applies."
        )

    async def review(
        self,
        event_id: uuid.UUID,
        binding_id: uuid.UUID,
        kind: str,
        payload: dict[str, Any],
        current: Principal,
    ) -> str:
        async with self.planning.catalogue.write() as session:
            binding = await self.binding(session, binding_id, current)
            event = await session.get(TelegramEvent, event_id, with_for_update=True)
            if (
                not event
                or event.binding_id != binding_id
                or event.kind != kind
                or event.payload != payload
            ):
                raise AppError(404, "not_found", "Command not found.")
            if event.state != "pending":
                return (
                    event.reply
                    or "Review already delivered. Repeat the original command for a new review."
                )
            snapshot, description = await self.snapshot(session, binding, kind, payload)
            now = await session.scalar(select(func.clock_timestamp()))
            assert now
            token = secrets.token_urlsafe(32)
            row = ChatAction(
                id=uuid.uuid4(),
                event_id=event.id,
                binding_id=binding.id,
                kind=kind,
                payload=payload,
                snapshot_hash=fingerprint(snapshot),
                token_hash=digest(token),
                expires_at=now + timedelta(minutes=2),
                state="pending",
            )
            session.add(row)
            # Commit the short-lived outgoing token with its receipt; a crash cannot
            # strand a hash-only review before the outgoing event is made ready.
            reply = (
                description
                + f"\nNo change yet.\n/approve {row.id} {token}\nExpires {row.expires_at.isoformat()}."
            )
            event.reply, event.state = reply, "ready"
            audit(session, "chat.action_reviewed", current.user.id, row.id, kind=kind)
            return reply

    async def confirm(
        self, binding_id: uuid.UUID, action_id: uuid.UUID, token_hash: str, current: Principal
    ) -> str:
        async with self.planning.catalogue.write() as session:
            binding = await self.binding(session, binding_id, current)
            row = await session.get(ChatAction, action_id, with_for_update=True)
            if not row or row.binding_id != binding.id:
                raise AppError(404, "not_found", "Review not found.")
            if not row.token_hash or not hmac.compare_digest(row.token_hash, token_hash):
                raise conflict("chat_confirmation_invalid")
            if row.state == "executed":
                assert row.result
                return row.result
            now = await session.scalar(select(func.clock_timestamp()))
            assert now
            if row.state != "pending" or row.expires_at <= now:
                raise conflict("chat_confirmation_expired")
            snapshot, _ = await self.snapshot(session, binding, row.kind, row.payload)
            if fingerprint(snapshot) != row.snapshot_hash:
                raise conflict("chat_review_stale")
            if row.kind == "cancel":
                transfer = await self.acquisition.downloads.action(
                    uuid.UUID(row.payload["transfer_id"]),
                    TransferAction(action="cancel", version=row.payload["version"]),
                    current,
                    existing=session,
                )
                result = f"Download {transfer.id}: {transfer.state}; version {transfer.version}."
            elif row.kind == "acq_watch":
                watch = await self.acquisition.tracking.set_watch(
                    binding.profile_id,
                    WatchSet.model_validate(row.payload),
                    current,
                    existing=session,
                )
                result = f"Watch {watch.id}; version {watch.version}; enabled {watch.enabled}; {watch.monitoring_mode}; automatic off."
            else:
                changed = await self.acquisition.change_watch(
                    binding.profile_id,
                    uuid.UUID(row.payload["watch_id"]),
                    WatchChange.model_validate(
                        {k: v for k, v in row.payload.items() if k != "watch_id"}
                    ),
                    current,
                    existing=session,
                )
                result = f"Watch {changed.id}; version {changed.version}; enabled {changed.enabled}; {changed.monitoring_mode}."
            row.state, row.result = "executed", result
            audit(session, "chat.action_confirmed", current.user.id, row.id, kind=row.kind)
            return result
