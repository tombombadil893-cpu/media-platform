import asyncio
import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import timedelta

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from sqlalchemy import case, func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError

from media_platform.audit import audit
from media_platform.config import Settings
from media_platform.db import Database
from media_platform.errors import AppError
from media_platform.models import AuthSession, RateBucket, User
from media_platform.schemas import UserCreate


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Principal:
    user: User
    session_id: uuid.UUID


class Security:
    def __init__(self, db: Database, settings: Settings):
        self.db = db
        self.settings = settings
        self.hasher = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=1)
        self.limit = asyncio.Semaphore(2)
        self.dummy = self.hasher.hash(secrets.token_urlsafe(32))

    async def hash_password(self, password: str) -> str:
        async with self.limit:
            return await asyncio.to_thread(self.hasher.hash, password)

    async def verify(self, encoded: str, password: str) -> bool:
        def check() -> bool:
            try:
                return self.hasher.verify(encoded, password)
            except VerificationError, InvalidHashError:
                return False

        async with self.limit:
            return await asyncio.to_thread(check)

    async def rate_limit(self, key: str, limit: int) -> None:
        # Separate transaction so failed requests cannot roll back their rate counter.
        async with self.db.sessions.begin() as session:
            now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
            expired = RateBucket.window_start <= now - timedelta(seconds=60)
            statement = insert(RateBucket).values(key=digest(key), window_start=now, hits=1)
            upsert = statement.on_conflict_do_update(
                index_elements=[RateBucket.key],
                set_={
                    "window_start": case((expired, now), else_=RateBucket.window_start),
                    "hits": case((expired, 1), else_=func.least(RateBucket.hits + 1, limit + 1)),
                },
            ).returning(RateBucket.hits)
            hits = await session.scalar(upsert)
        if hits is not None and hits > limit:
            raise AppError(429, "rate_limited", "Too many requests; try again in a minute.")

    async def create_user(
        self, data: UserCreate, actor: uuid.UUID | None = None, bootstrap: bool = False
    ) -> User:
        hashed = await self.hash_password(data.password.get_secret_value())
        try:
            async with self.db.sessions.begin() as session:
                if bootstrap:
                    await session.execute(text("SELECT pg_advisory_xact_lock(6423382101)"))
                    if await session.scalar(select(User.id).where(User.role == "admin").limit(1)):
                        raise AppError(
                            409, "already_initialized", "An administrator already exists."
                        )
                user = User(
                    username=data.username,
                    password_hash=hashed,
                    role="admin" if bootstrap else data.role,
                )
                session.add(user)
                await session.flush()
                audit(session, "user.created", actor, user.id, role=user.role, bootstrap=bootstrap)
            return user
        except IntegrityError:
            raise AppError(409, "username_exists", "That username is already in use.") from None

    async def login(self, username: str, password: str, peer: str) -> tuple[str, AuthSession, User]:
        await self.rate_limit(f"login:ip:{peer}", self.settings.login_ip_limit)
        await self.rate_limit(f"login:user:{username}", self.settings.login_account_limit)
        async with self.db.sessions() as session:
            existing = await session.scalar(select(User).where(User.username == username))
            snapshot = existing.password_hash if existing else self.dummy
        valid = await self.verify(snapshot, password)
        rehashed = (
            await self.hash_password(password)
            if valid and self.hasher.check_needs_rehash(snapshot)
            else None
        )
        issued = None
        async with self.db.sessions.begin() as session:
            user = await session.scalar(
                select(User).where(User.username == username).with_for_update()
            )
            if (
                valid
                and user
                and user.active
                and secrets.compare_digest(user.password_hash, snapshot)
            ):
                if rehashed:
                    user.password_hash = rehashed
                token = secrets.token_urlsafe(32)
                now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
                auth_session = AuthSession(
                    user_id=user.id,
                    token_hash=digest(token),
                    expires_at=now + timedelta(hours=self.settings.session_hours),
                )
                session.add(auth_session)
                await session.flush()
                audit(session, "session.created", user.id, auth_session.id)
                issued = token, auth_session, user
            else:
                audit(session, "login.failed", account_digest=digest(username))
        if issued is None:
            raise AppError(401, "invalid_credentials", "Invalid username or password.")
        return issued

    async def authenticate(self, token: str) -> Principal:
        if len(token) != 43:
            raise AppError(401, "unauthorized", "A valid login session is required.")
        async with self.db.sessions() as session:
            row = (
                await session.execute(
                    select(User, AuthSession.id)
                    .join(AuthSession, AuthSession.user_id == User.id)
                    .where(
                        AuthSession.token_hash == digest(token),
                        AuthSession.revoked_at.is_(None),
                        AuthSession.expires_at > func.clock_timestamp(),
                        User.active.is_(True),
                    )
                )
            ).first()
        if row is None:
            raise AppError(401, "unauthorized", "A valid login session is required.")
        return Principal(row[0], row[1])

    async def revoke(self, principal: Principal, session_id: uuid.UUID) -> None:
        async with self.db.sessions.begin() as session:
            target = await session.scalar(
                select(AuthSession)
                .where(AuthSession.id == session_id, AuthSession.user_id == principal.user.id)
                .with_for_update()
            )
            if target is None:
                raise AppError(404, "not_found", "Session not found.")
            if target.revoked_at is None:
                target.revoked_at = await session.scalar(select(func.clock_timestamp()))
                audit(session, "session.revoked", principal.user.id, target.id)

    async def change_password(
        self, user_id: uuid.UUID, password: str, current: str | None = None
    ) -> None:
        async with self.db.sessions() as session:
            snapshot = await session.get(User, user_id)
            if snapshot is None:
                raise AppError(404, "not_found", "User not found.")
            old_hash = snapshot.password_hash
        if current is not None and not await self.verify(old_hash, current):
            raise AppError(400, "invalid_password", "Current password is incorrect.")
        new_hash = await self.hash_password(password)
        async with self.db.sessions.begin() as session:
            user = await session.get(User, user_id, with_for_update=True)
            if user is None or not secrets.compare_digest(user.password_hash, old_hash):
                raise AppError(409, "user_changed", "Account changed; try again.")
            user.password_hash = new_hash
            await session.execute(
                update(AuthSession)
                .where(AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None))
                .values(revoked_at=func.clock_timestamp())
            )
            audit(session, "password.changed", user_id, user_id)
