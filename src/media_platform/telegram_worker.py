"""Optional outbound-only Bot API process; credentials never enter queue payloads."""

import asyncio
import json
import logging
import signal
import ssl
import urllib.error
import urllib.request
from typing import Any

from sqlalchemy import func, select, text

from media_platform.config import Settings
from media_platform.db import Database
from media_platform.integration_config import IntegrationError, credential
from media_platform.models import TelegramEvent, TelegramState
from media_platform.security import digest
from media_platform.telegram_service import Telegram

logger = logging.getLogger(__name__)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str
    ) -> None:
        return None


class BotAPI:
    def __init__(self, settings: Settings):
        self.settings = settings.telegram
        self.token = credential(self.settings, telegram=True)
        self.opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            NoRedirect(),
            urllib.request.HTTPSHandler(context=ssl.create_default_context()),
        )

    def call(self, method: str, payload: dict[str, Any]) -> Any:
        if method not in {
            "getMe",
            "getWebhookInfo",
            "getUpdates",
            "sendMessage",
            "answerCallbackQuery",
        }:
            raise IntegrationError("telegram_method_not_supported")
        request = urllib.request.Request(
            f"{self.settings.base_url}/bot{self.token}/{method}",
            data=json.dumps(payload).encode(),
            method="POST",
            headers={"Content-Type": "application/json", "Accept-Encoding": "identity"},
        )
        try:
            try:
                response = self.opener.open(request, timeout=self.settings.poll_seconds + 5)
            except urllib.error.HTTPError as error:
                response = error
            with response:
                status = response.status
                body = response.read(2097153)
            if len(body) > 2097152:
                raise IntegrationError("telegram_response_invalid")
            value = json.loads(body)
            if not isinstance(value, dict):
                raise IntegrationError("telegram_response_invalid")
            if status == 429 or value.get("error_code") == 429:
                retry = value.get("parameters", {}).get("retry_after", 60)
                if type(retry) is not int:
                    retry = 60
                raise IntegrationError("telegram_rate_limited", min(3600, max(1, retry)))
            if status in {401, 403} or value.get("error_code") in {401, 403}:
                raise IntegrationError("telegram_access_rejected")
            if status != 200 or value.get("ok") is not True or "result" not in value:
                raise IntegrationError("telegram_response_invalid")
            return value["result"]
        except OSError, ValueError, TypeError, AttributeError:
            raise IntegrationError("telegram_connection_failed") from None


class TelegramWorker:
    def __init__(self, db: Database, settings: Settings):
        self.db, self.settings = db, settings
        self.service = Telegram(db, settings)
        self.stop = asyncio.Event()
        self.api: BotAPI | None = None
        self.key: str | None = None

    async def connect(self) -> None:
        self.api = BotAPI(self.settings)
        # Namespace the grant using the exact credential snapshot used for requests.
        self.key = digest(
            str(self.settings.telegram.base_url) + ":" + self.api.token.split(":", 1)[0]
        )
        await self.service.initialize(self.key)
        me = await asyncio.to_thread(self.api.call, "getMe", {})
        if (
            not isinstance(me, dict)
            or me.get("is_bot") is not True
            or me.get("id") != int(self.api.token.split(":", 1)[0])
        ):
            raise IntegrationError("telegram_bot_identity_mismatch")
        webhook = await asyncio.to_thread(self.api.call, "getWebhookInfo", {})
        if not isinstance(webhook, dict) or webhook.get("url") != "":
            raise IntegrationError("telegram_webhook_requires_review")

    async def cycle(self) -> None:
        assert self.key and self.api
        async with self.db.sessions() as session:
            state = await session.get(TelegramState, self.key)
            assert state
            offset = state.offset
        updates = await asyncio.to_thread(
            self.api.call,
            "getUpdates",
            {
                "offset": offset,
                "limit": 100,
                "timeout": self.settings.telegram.poll_seconds,
                "allowed_updates": ["message", "callback_query"],
            },
        )
        if (
            not isinstance(updates, list)
            or len(updates) > 100
            or any(not isinstance(u, dict) for u in updates)
        ):
            raise IntegrationError("telegram_response_invalid")
        # The next upstream offset acknowledges only transactions committed below.
        for value in updates:
            await self.service.accept(self.key, value)
            query = value.get("callback_query")
            if (
                isinstance(query, dict)
                and isinstance(query.get("id"), str)
                and 0 < len(query["id"]) <= 256
            ):
                try:
                    await asyncio.to_thread(
                        self.api.call, "answerCallbackQuery", {"callback_query_id": query["id"]}
                    )
                except IntegrationError:
                    # Acknowledgement is cosmetic; a delivery failure never replays an effect.
                    pass
        async with self.db.sessions.begin() as session:
            state = await session.get(TelegramState, self.key)
            assert state
            state.last_poll_at = await session.scalar(select(func.clock_timestamp()))
        async with self.db.sessions() as session:
            ids = (
                await session.scalars(
                    select(TelegramEvent.id)
                    .where(
                        TelegramEvent.bot_key == self.key,
                        TelegramEvent.state == "pending",
                    )
                    .order_by(TelegramEvent.created_at, TelegramEvent.id)
                    .limit(100)
                )
            ).all()
        for event_id in ids:
            await self.service.process(event_id)
        await self.service.notices(self.key)
        async with self.db.sessions() as session:
            ids = (
                await session.scalars(
                    select(TelegramEvent.id)
                    .where(
                        TelegramEvent.bot_key == self.key,
                        TelegramEvent.state == "ready",
                        TelegramEvent.run_after <= func.clock_timestamp(),
                    )
                    .order_by(TelegramEvent.created_at, TelegramEvent.id)
                    .limit(20)
                )
            ).all()
        for event_id in ids:
            delivery = await self.service.claim_delivery(event_id)
            if not delivery:
                continue
            remote_id, reply, markup = delivery
            try:
                await asyncio.to_thread(
                    self.api.call,
                    "sendMessage",
                    {
                        "chat_id": remote_id,
                        "text": reply,
                        "protect_content": True,
                        "link_preview_options": {"is_disabled": True},
                        **({"reply_markup": markup} if markup else {}),
                    },
                )
            except IntegrationError as error:
                state_name = "ready" if error.code == "telegram_rate_limited" else "uncertain"
                await self.service.delivered(event_id, state_name, error.retry_after)
                if error.code == "telegram_rate_limited":
                    raise
            else:
                await self.service.delivered(event_id, "sent")

    async def run(self, once: bool = False) -> None:
        if not self.settings.telegram.enabled:
            return
        # A dedicated DB-session lock fences all configured Telegram processes.
        async with self.db.engine.connect() as lock:
            if not await lock.scalar(text("SELECT pg_try_advisory_lock(822011)")):
                raise IntegrationError("telegram_worker_already_running")
            await lock.commit()
            try:
                await self.connect()
                while not self.stop.is_set():
                    delay = 1
                    try:
                        await self.cycle()
                    except IntegrationError as error:
                        logger.warning("telegram_poll_failed")
                        if once:
                            raise
                        delay = error.retry_after or 30
                    if once:
                        break
                    try:
                        await asyncio.wait_for(self.stop.wait(), delay)
                    except TimeoutError:
                        pass
            finally:
                await lock.execute(text("SELECT pg_advisory_unlock(822011)"))
                await lock.commit()


async def run_telegram(settings: Settings, once: bool = False) -> None:
    if not settings.telegram.enabled:
        return  # No DB, credential file, DNS or HTTP access when disabled.
    db = Database(settings)
    worker = TelegramWorker(db, settings)
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, worker.stop.set)
    try:
        if not await db.ready():
            raise IntegrationError("migrations_required")
        await worker.run(once)
    finally:
        await db.close()
