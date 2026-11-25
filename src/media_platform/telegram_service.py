"""Profile-scoped chat grants and durable, sanitized command/delivery receipts."""

import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from media_platform.acquisition import Acquisition
from media_platform.acquisition_chat import HELP as ACQUISITION_HELP
from media_platform.acquisition_chat import AcquisitionChat, parse
from media_platform.assistant import Assistant
from media_platform.assistant import reply as assistant_reply
from media_platform.assistant_schemas import AssistantRequest, parse_command
from media_platform.audit import audit
from media_platform.config import Settings
from media_platform.db import Database
from media_platform.download_schemas import TransferAction
from media_platform.downloads import Downloads
from media_platform.errors import AppError
from media_platform.integration_config import IntegrationError, credential
from media_platform.models import (
    AuthSession,
    CatalogueEpisode,
    CatalogueTitle,
    DownloadPlan,
    LibraryAsset,
    Notification,
    Profile,
    ProfileMembership,
    TelegramBinding,
    TelegramEvent,
    TelegramPairing,
    TelegramState,
    Transfer,
    User,
)
from media_platform.security import Principal, digest
from media_platform.storage import DownloadError

HELP = (
    "Commands: /downloads, /library, /status DOWNLOAD_ID.\n"
    "Controls: /pause DOWNLOAD_ID VERSION, /resume DOWNLOAD_ID VERSION, "
    "/cancel DOWNLOAD_ID VERSION. Copy the current version from /status.\n"
    + ACQUISITION_HELP
    + "\nOptional assistant: /ask REQUEST, /askep EPISODE_ID REQUEST, /proposal PROPOSAL_ID. "
    "Only explicit /ask requests are sent to configured Gemini. Manage or unlink this connection in the app."
)


def bot_key(settings: Settings) -> str:
    token = credential(settings.telegram, telegram=True)
    return digest(str(settings.telegram.base_url) + ":" + token.split(":", 1)[0])


class Telegram:
    def __init__(self, db: Database, settings: Settings):
        self.db, self.settings = db, settings
        self.downloads = Downloads(db, settings)
        self.planning = self.downloads.planning

    async def issue(self, profile_id: uuid.UUID, current: Principal) -> dict[str, Any]:
        key = bot_key(self.settings)
        async with self.db.sessions.begin() as session:
            await self.planning.profile(session, profile_id, current, owner=True)
            now = await session.scalar(select(func.clock_timestamp()))
            assert now
            # Only the newest unconsumed challenge for this profile remains actionable.
            await session.execute(
                update(TelegramPairing)
                .where(
                    TelegramPairing.profile_id == profile_id,
                    TelegramPairing.consumed_at.is_(None),
                )
                .values(consumed_at=now)
            )
            code = secrets.token_urlsafe(32)
            pairing = TelegramPairing(
                bot_key=key,
                user_id=current.user.id,
                profile_id=profile_id,
                session_id=current.session_id,
                code_hash=digest(code),
                expires_at=now + timedelta(minutes=5),
            )
            session.add(pairing)
            await session.flush()
            audit(session, "telegram.pairing_created", current.user.id, pairing.id)
            return {"code": code, "expires_at": pairing.expires_at}

    async def grant(self, session: AsyncSession, binding: TelegramBinding) -> Principal | None:
        if binding.revoked_at is not None:
            return None
        user = await session.get(User, binding.user_id)
        auth = await session.get(AuthSession, binding.session_id)
        profile = await session.get(Profile, binding.profile_id)
        member = await session.get(ProfileMembership, (binding.profile_id, binding.user_id))
        now = await session.scalar(select(func.clock_timestamp()))
        if (
            not user
            or not user.active
            or not auth
            or auth.revoked_at
            or not now
            or auth.expires_at <= now
            or not profile
            or profile.owner_id != user.id
            or not member
        ):
            return None
        return Principal(user, auth.id)

    async def revoke(self, binding_id: uuid.UUID, current: Principal) -> None:
        # Auth-session revocation is the common fence, including password changes.
        async with self.db.sessions() as session:
            binding = await session.get(TelegramBinding, binding_id)
            if not binding or binding.user_id != current.user.id:
                raise AppError(404, "not_found", "Connection not found.")
            session_id = binding.session_id
        async with self.db.sessions.begin() as session:
            auth = await session.get(AuthSession, session_id, with_for_update=True)
            binding = await session.get(TelegramBinding, binding_id, with_for_update=True)
            assert auth and binding
            now = await session.scalar(select(func.clock_timestamp()))
            auth.revoked_at = binding.revoked_at = now
            await session.execute(
                update(TelegramEvent)
                .where(
                    TelegramEvent.binding_id == binding_id,
                    TelegramEvent.state.in_(["pending", "ready"]),
                )
                .values(state="dropped", reply=None, payload={})
            )
            audit(session, "telegram.unlinked", current.user.id, binding_id)

    async def initialize(self, key: str) -> None:
        async with self.db.sessions.begin() as session:
            await session.execute(
                insert(TelegramState).values(bot_key=key, offset=0).on_conflict_do_nothing()
            )
            state = await session.get(TelegramState, key)
            assert state
            if state.suspended:
                raise IntegrationError("telegram_restore_review_required")
            # sendMessage has no idempotency key: never blindly resend an ambiguous send.
            await session.execute(
                update(TelegramEvent)
                .where(
                    TelegramEvent.bot_key == key,
                    TelegramEvent.state == "sending",
                )
                .values(state="uncertain", reply=None)
            )

    async def accept(self, key: str, value: dict[str, Any]) -> None:
        update_id = value.get("update_id")
        if type(update_id) is not int or not 0 <= update_id < 2**63 - 1:
            return
        async with self.db.sessions.begin() as session:
            # Serialize competing receivers before session/profile/grant mutation.
            await session.execute(text("SELECT pg_advisory_xact_lock(822012)"))
            state = await session.get(TelegramState, key, with_for_update=True)
            assert state
            if update_id < state.offset:
                return
            state.offset, state.last_poll_at = (
                update_id + 1,
                await session.scalar(select(func.clock_timestamp())),
            )
            message = value.get("message")
            if not isinstance(message, dict):
                return
            sender, chat, body, date = (message.get(k) for k in ("from", "chat", "text", "date"))
            if (
                not isinstance(sender, dict)
                or not isinstance(chat, dict)
                or not isinstance(body, str)
            ):
                return
            remote = sender.get("id")
            if (
                type(remote) is not int
                or not 0 < remote < 2**53
                or chat.get("id") != remote
                or chat.get("type") != "private"
                or sender.get("is_bot") is not False
                or any(
                    k in message
                    for k in ("forward_origin", "forward_date", "via_bot", "sender_chat")
                )
                or len(body) > 4096
                or type(date) is not int
                or not -30 <= datetime.now(UTC).timestamp() - date <= 300
            ):
                return
            words = body.split()
            binding = await session.scalar(
                select(TelegramBinding).where(
                    TelegramBinding.bot_key == key,
                    TelegramBinding.remote_id == remote,
                    TelegramBinding.revoked_at.is_(None),
                )
            )
            reply = None
            if len(words) == 2 and words[0] == "/link" and len(words[1]) == 43:
                pairing = await session.scalar(
                    select(TelegramPairing).where(
                        TelegramPairing.bot_key == key,
                        TelegramPairing.code_hash == digest(words[1]),
                        TelegramPairing.consumed_at.is_(None),
                        TelegramPairing.expires_at > func.clock_timestamp(),
                    )
                )
                if not pairing:
                    return
                owner = await session.get(User, pairing.user_id)
                if not owner:
                    return
                # Relinking must fence the old bot session before taking profile locks.
                # Otherwise an in-flight download control can hold that session while
                # waiting for the same profile, reversing the established lock order.
                user_ids = {owner.id} | ({binding.user_id} if binding else set())
                auth_ids = {pairing.session_id} | ({binding.session_id} if binding else set())
                await session.execute(
                    select(User.id)
                    .where(User.id.in_(user_ids))
                    .order_by(User.id)
                    .with_for_update(read=True)
                )
                await session.execute(
                    select(AuthSession.id)
                    .where(AuthSession.id.in_(auth_ids))
                    .order_by(AuthSession.id)
                    .with_for_update()
                )
                try:
                    await self.planning.profile(
                        session,
                        pairing.profile_id,
                        Principal(owner, pairing.session_id),
                        owner=True,
                    )
                except AppError:
                    return
                now = await session.scalar(select(func.clock_timestamp()))
                assert now
                if binding:
                    old = await session.get(AuthSession, binding.session_id, with_for_update=True)
                    assert old
                    old.revoked_at = binding.revoked_at = now
                    await session.flush()
                auth = AuthSession(
                    user_id=owner.id,
                    token_hash=digest(secrets.token_urlsafe(32)),
                    expires_at=now + timedelta(days=self.settings.telegram.binding_days),
                )
                session.add(auth)
                await session.flush()
                binding = TelegramBinding(
                    bot_key=key,
                    remote_id=remote,
                    user_id=owner.id,
                    profile_id=pairing.profile_id,
                    session_id=auth.id,
                    notice_at=now,
                    notice_id=uuid.UUID(int=0),
                )
                session.add(binding)
                pairing.consumed_at = now
                await session.flush()
                audit(session, "telegram.linked", owner.id, binding.id)
                reply = "Profile linked. " + HELP
            if not binding or not await self.grant(session, binding):
                return  # No replies to unauthenticated users or group chats.
            kind = "help"
            payload: dict[str, Any] = {}
            acquisition = parse(words)
            assistant_command = parse_command(words)
            if reply:
                kind = "linked"
            elif assistant_command:
                kind, payload = assistant_command
                if kind == "assistant_ask" and not self.settings.gemini.enabled:
                    kind, payload = "assistant_disabled", {}
            elif acquisition:
                kind, payload = acquisition
            elif len(words) == 1 and words[0] in {"/downloads", "/library", "/help", "/start"}:
                kind = words[0][1:]
            elif len(words) in {2, 3} and words[0] in {"/status", "/pause", "/resume", "/cancel"}:
                try:
                    transfer_id = uuid.UUID(words[1])
                    kind = words[0][1:]
                    if kind != "status":
                        if (
                            len(words) != 3
                            or not words[2].isdecimal()
                            or not 1 <= int(words[2]) <= 2147483647
                        ):
                            return
                        payload["version"] = int(words[2])
                    payload["transfer_id"] = str(transfer_id)
                except ValueError:
                    return
            session.add(
                TelegramEvent(
                    bot_key=key,
                    event_key=f"update:{update_id}",
                    binding_id=binding.id,
                    kind=kind,
                    payload=payload,
                    reply=reply,
                    state="ready" if reply else "pending",
                )
            )

    async def process(self, event_id: uuid.UUID) -> None:
        async with self.db.sessions.begin() as session:
            event = await session.get(TelegramEvent, event_id, with_for_update=True)
            if not event or event.state != "pending":
                return
            binding = await session.get(TelegramBinding, event.binding_id)
            current = await self.grant(session, binding) if binding else None
            now = await session.scalar(select(func.clock_timestamp()))
            if (
                not current
                or not binding
                or not now
                or now - event.created_at > timedelta(minutes=5)
            ):
                event.state = "dropped"
                event.payload = {}
                return
            kind, payload = event.kind, dict(event.payload)
            profile_id = binding.profile_id
        try:
            if kind == "assistant_disabled":
                reply = "Gemini is disabled. Use /search, /options or /help for ordinary controls."
            elif kind in {"assistant_ask", "assistant_read"}:
                service = Assistant(self.db, self.settings)
                value = (
                    await service.propose(
                        profile_id,
                        AssistantRequest.model_validate(payload),
                        "telegram:" + str(event_id),
                        current,
                    )
                    if kind == "assistant_ask"
                    else await service.get(profile_id, uuid.UUID(payload["turn_id"]), current)
                )
                reply = assistant_reply(value)
            elif kind.startswith("acq_"):
                reply = await AcquisitionChat(Acquisition(self.db, self.settings)).handle(
                    profile_id, kind, payload, event_id, current
                )
            elif kind in {"pause", "resume", "cancel"}:
                async with self.db.sessions() as session:
                    transfer = await session.get(Transfer, uuid.UUID(payload["transfer_id"]))
                    if not transfer or transfer.profile_id != profile_id:
                        raise AppError(404, "not_found", "Download not found.")
                row = await self.downloads.action(
                    transfer.id,
                    TransferAction.model_validate({"action": kind, "version": payload["version"]}),
                    current,
                )
                reply = f"Download {row.id}: {row.state}; version {row.version}."
            else:
                reply = await self.read(profile_id, kind, payload, current)
        except AppError as error:
            reply = f"Request stopped: {error.code}. Use /help, /options or /status to review current choices."
        except DownloadError as error:
            reply = (
                f"Download stopped: {error.code}. Review the plan and storage status in the app."
            )
        async with self.db.sessions.begin() as session:
            event = await session.get(TelegramEvent, event_id, with_for_update=True)
            if event and event.state == "pending":
                event.reply, event.state = reply[:3900], "ready"
                if kind.startswith("assistant_"):
                    event.payload = {}

    async def read(
        self, profile_id: uuid.UUID, kind: str, payload: dict[str, Any], current: Principal
    ) -> str:
        async with self.db.sessions() as session:
            await self.planning.profile(session, profile_id, current, owner=True)
            if kind == "status":
                row = await session.get(Transfer, uuid.UUID(payload["transfer_id"]))
                if not row or row.profile_id != profile_id:
                    raise AppError(404, "not_found", "Download not found.")
                view = await self.downloads.view(session, row)
                return f"Download {view.id}\n{view.state}: {view.bytes_downloaded}/{view.size_bytes} bytes\nVersion: {view.version}"
            if kind in {"downloads", "library"}:
                query = (
                    select(Transfer, CatalogueTitle.name, CatalogueEpisode.number)
                    .join(DownloadPlan, Transfer.plan_id == DownloadPlan.id)
                    .join(CatalogueEpisode, DownloadPlan.episode_id == CatalogueEpisode.id)
                    .join(CatalogueTitle, CatalogueEpisode.title_id == CatalogueTitle.id)
                    .where(Transfer.profile_id == profile_id)
                    .order_by(Transfer.created_at.desc())
                    .limit(10)
                )
                if kind == "library":
                    query = query.where(Transfer.state == "completed").join(
                        LibraryAsset, Transfer.asset_id == LibraryAsset.id
                    )
                entries = []
                for row, title, episode in await session.execute(query):
                    view = await self.downloads.view(session, row)
                    entries.append(
                        f"{title[:80]} — episode {episode}\n{view.state}; version {view.version}\n{view.id}"
                    )
                return "\n\n".join(entries) if entries else "No entries in this profile."
            return HELP

    async def notices(self, key: str) -> None:
        async with self.db.sessions.begin() as session:
            bindings = (
                await session.scalars(
                    select(TelegramBinding)
                    .where(
                        TelegramBinding.bot_key == key,
                        TelegramBinding.revoked_at.is_(None),
                    )
                    .order_by(TelegramBinding.id)
                    .limit(100)
                )
            ).all()
            for binding in bindings:
                if not await self.grant(session, binding):
                    continue
                notices = (
                    await session.scalars(
                        select(Notification)
                        .where(
                            Notification.profile_id == binding.profile_id,
                            or_(
                                Notification.created_at > binding.notice_at,
                                (Notification.created_at == binding.notice_at)
                                & (Notification.id > binding.notice_id),
                            ),
                            Notification.created_at > func.clock_timestamp() - timedelta(days=1),
                        )
                        .order_by(Notification.created_at, Notification.id)
                        .limit(20)
                    )
                ).all()
                for notice in notices:
                    # No untrusted descriptions, source URLs or raw error bodies leave the app.
                    reply = "Media update: " + notice.kind.replace("_", " ")
                    if notice.episode_id:
                        reply += ". Episode ID: " + str(notice.episode_id)
                    await session.execute(
                        insert(TelegramEvent)
                        .values(
                            id=uuid.uuid4(),
                            bot_key=key,
                            event_key=f"notice:{binding.id}:{notice.id}",
                            binding_id=binding.id,
                            kind="notification",
                            payload={},
                            reply=reply,
                            state="ready",
                        )
                        .on_conflict_do_nothing()
                    )
                    binding.notice_at, binding.notice_id = notice.created_at, notice.id

    async def claim_delivery(self, event_id: uuid.UUID) -> tuple[int, str] | None:
        async with self.db.sessions.begin() as session:
            event = await session.get(TelegramEvent, event_id, with_for_update=True)
            if not event or event.state != "ready":
                return None
            binding = await session.get(TelegramBinding, event.binding_id)
            now = await session.scalar(select(func.clock_timestamp()))
            if (
                not binding
                or not await self.grant(session, binding)
                or not now
                or now - event.created_at > timedelta(minutes=10)
            ):
                event.state, event.reply = "dropped", None
                return None
            event.state = "sending"
            return binding.remote_id, event.reply or "Request handled."

    async def delivered(self, event_id: uuid.UUID, state: str, retry_after: int = 0) -> None:
        async with self.db.sessions.begin() as session:
            event = await session.get(TelegramEvent, event_id, with_for_update=True)
            if event and event.state == "sending":
                event.state = state
                if state != "ready":
                    event.reply = None
                event.run_after = datetime.now(UTC) + timedelta(seconds=retry_after)
