import logging
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from starlette.exceptions import HTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from media_platform import __version__
from media_platform.acquisition import Acquisition
from media_platform.acquisition_api import add_acquisition_routes
from media_platform.assistant import Assistant
from media_platform.assistant_api import add_assistant_routes
from media_platform.audit import audit
from media_platform.batch_api import add_batch_routes
from media_platform.batches import Batches
from media_platform.catalogue import Catalogue
from media_platform.catalogue_api import add_catalogue_routes
from media_platform.config import Settings, load_settings
from media_platform.db import Database
from media_platform.download_api import add_download_routes
from media_platform.downloads import Downloads
from media_platform.errors import AppError
from media_platform.integrations_api import add_integration_routes
from media_platform.jobs import Queue
from media_platform.metadata import Metadata
from media_platform.metadata_api import add_metadata_routes
from media_platform.models import (
    AuditEvent,
    AuthSession,
    Job,
    JobAttempt,
    Profile,
    ProfileMembership,
    User,
    WorkerHeartbeat,
)
from media_platform.operations import Operations
from media_platform.operations_api import add_operations_routes
from media_platform.planning import Planning
from media_platform.planning_api import add_planning_routes
from media_platform.schemas import (
    JobCreate,
    JobView,
    Login,
    LoginResult,
    PasswordChange,
    ProfileCreate,
    ProfileMemberAdd,
    ProfileUpdate,
    ProfileView,
    SessionView,
    UserCreate,
    UserStatus,
    UserView,
)
from media_platform.security import Principal, Security
from media_platform.storage import DownloadError
from media_platform.telegram_service import Telegram
from media_platform.tracking import Tracking
from media_platform.tracking_api import add_tracking_routes
from media_platform.web_api import COOKIE, UNSAFE, add_web_routes, add_website, browser_origin
from media_platform.web_provider import add_web_provider_routes

logger = logging.getLogger(__name__)
bearer = HTTPBearer(auto_error=False)


def error_response(
    status: int, code: str, message: str, request_id: str, **extra: Any
) -> JSONResponse:
    headers = {"X-Request-ID": request_id, "Cache-Control": "no-store"}
    if status == 401:
        headers["WWW-Authenticate"] = "Bearer"
    if status == 429:
        headers["Retry-After"] = "60"
    return JSONResponse(
        status_code=status,
        content={"error": {"code": code, "message": message, "request_id": request_id, **extra}},
        headers=headers,
    )


class RequestMiddleware:
    def __init__(self, app: ASGIApp, max_body: int):
        self.app = app
        self.max_body = max_body

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = str(uuid.uuid4())
        scope.setdefault("state", {})["request_id"] = request_id
        started = time.monotonic()
        status = 500
        payload = bytearray()
        replay = False
        if scope["method"] in {"POST", "PUT", "PATCH"}:
            while True:
                message = await receive()
                if message["type"] == "http.disconnect":
                    return
                payload.extend(message.get("body", b""))
                if len(payload) > self.max_body:
                    await error_response(
                        413, "body_too_large", "Request body is too large.", request_id
                    )(scope, receive, send)
                    return
                if not message.get("more_body", False):
                    break
            replay = True

        async def bounded_receive() -> Message:
            nonlocal replay
            if replay:
                replay = False
                return {"type": "http.request", "body": bytes(payload), "more_body": False}
            return await receive()

        async def response_send(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = [
                    (k, v)
                    for k, v in message.get("headers", [])
                    if k.lower() not in {b"x-request-id", b"cache-control"}
                ]
                headers.extend(
                    [
                        (b"x-request-id", request_id.encode()),
                        (b"cache-control", b"no-store"),
                        (b"x-content-type-options", b"nosniff"),
                    ]
                )
                message["headers"] = headers
            await send(message)

        try:
            await self.app(scope, bounded_receive, response_send)
        finally:
            route = scope.get("route")
            logger.info(
                "request_completed",
                extra={
                    "request_id": request_id,
                    "method": scope["method"],
                    "route": getattr(route, "path", "unmatched"),
                    "status": status,
                    "duration_ms": round((time.monotonic() - started) * 1000),
                },
            )


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    db = Database(settings)
    security = Security(db, settings)
    queue = Queue(db, settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        try:
            if not await db.ready():
                raise RuntimeError("Database migrations are required")
            yield
        finally:
            if discovery := getattr(app.state, "anime_discovery", None):
                await discovery.close()
            if grouped := getattr(app.state, "grouped_search", None):
                await grouped.artwork.close()
            await db.close()

    app = FastAPI(
        title="Media Platform API",
        version=__version__,
        lifespan=lifespan,
        docs_url="/docs" if settings.docs_enabled else None,
        redoc_url=None,
        openapi_url="/openapi.json" if settings.docs_enabled else None,
    )
    app.state.db = db
    app.state.settings = settings
    app.state.security = security
    app.state.queue = queue
    app.state.catalogue = Catalogue(db)
    app.state.planning = Planning(db)
    app.state.downloads = Downloads(db, settings)
    app.state.tracking = Tracking(db, settings)
    app.state.batches = Batches(db, settings)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts)
    app.add_middleware(RequestMiddleware, max_body=settings.max_body_bytes)

    @app.exception_handler(AppError)
    async def application_error(request: Request, exc: AppError) -> JSONResponse:
        return error_response(exc.status, exc.code, exc.message, request.state.request_id)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        # Never include Pydantic's input or context: they may contain a password/token.
        fields = [{"location": list(e["loc"]), "type": e["type"]} for e in exc.errors()]
        return error_response(
            422,
            "validation_error",
            "Invalid request fields.",
            request.state.request_id,
            fields=fields,
        )

    @app.exception_handler(DownloadError)
    async def download_error(request: Request, exc: DownloadError) -> JSONResponse:
        return error_response(
            409,
            exc.code,
            "Download could not proceed; review the error code and current state.",
            request.state.request_id,
        )

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
        return error_response(
            exc.status_code, "http_error", "Request could not be handled.", request.state.request_id
        )

    @app.exception_handler(Exception)
    async def internal_error(request: Request, exc: Exception) -> JSONResponse:
        request_id = getattr(request.state, "request_id", str(uuid.uuid4()))
        logger.error(
            "request_failed", extra={"request_id": request_id, "error_type": type(exc).__name__}
        )
        return error_response(500, "internal_error", "An internal error occurred.", request_id)

    async def principal(
        request: Request,
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    ) -> Principal:
        token = credentials.credentials if credentials else request.cookies.get(COOKIE)
        if token is None:
            raise AppError(401, "unauthorized", "A valid login session is required.")
        if credentials is None and request.method in UNSAFE:
            browser_origin(request)
        result = await security.authenticate(token)
        await security.rate_limit(f"api:user:{result.user.id}", settings.api_user_limit)
        return result

    async def admin(current: Annotated[Principal, Depends(principal)]) -> Principal:
        if current.user.role != "admin":
            raise AppError(403, "forbidden", "Administrator access is required.")
        return current

    Current = Annotated[Principal, Depends(principal)]
    Admin = Annotated[Principal, Depends(admin)]

    @app.get("/health/live")
    async def live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/ready")
    async def ready() -> dict[str, str]:
        try:
            healthy = await db.ready()
        except Exception:
            healthy = False
        if not healthy:
            raise AppError(503, "not_ready", "Database or schema is not ready.")
        return {"status": "ready", "version": __version__}

    @app.post("/api/v1/auth/login", response_model=LoginResult)
    async def login(data: Login, request: Request) -> LoginResult:
        token, auth_session, user = await security.login(
            data.username,
            data.password.get_secret_value(),
            request.client.host if request.client else "unknown",
        )
        return LoginResult(
            access_token=token,
            expires_at=auth_session.expires_at,
            user=UserView.model_validate(user),
        )

    @app.get("/api/v1/auth/me", response_model=UserView)
    async def me(current: Current) -> User:
        return current.user

    @app.post("/api/v1/auth/logout", status_code=204)
    async def logout(current: Current) -> Response:
        await security.revoke(current, current.session_id)
        return Response(status_code=204)

    @app.get("/api/v1/auth/sessions", response_model=list[SessionView])
    async def sessions(current: Current) -> Any:
        async with db.sessions() as session:
            return (
                await session.scalars(
                    select(AuthSession)
                    .where(AuthSession.user_id == current.user.id)
                    .order_by(AuthSession.created_at.desc())
                    .limit(100)
                )
            ).all()

    @app.delete("/api/v1/auth/sessions/{session_id}", status_code=204)
    async def revoke_session(session_id: uuid.UUID, current: Current) -> Response:
        await security.revoke(current, session_id)
        return Response(status_code=204)

    @app.post("/api/v1/auth/password", status_code=204)
    async def change_password(data: PasswordChange, current: Current) -> Response:
        await security.change_password(
            current.user.id,
            data.new_password.get_secret_value(),
            data.current_password.get_secret_value(),
        )
        return Response(status_code=204)

    @app.post("/api/v1/users", response_model=UserView, status_code=201)
    async def create_user(data: UserCreate, current: Admin) -> User:
        return await security.create_user(data, current.user.id)

    @app.get("/api/v1/users", response_model=list[UserView])
    async def users(
        current: Admin,
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
        offset: Annotated[int, Query(ge=0, le=100000)] = 0,
    ) -> Any:
        async with db.sessions() as session:
            return (
                await session.scalars(
                    select(User).order_by(User.created_at, User.id).offset(offset).limit(limit)
                )
            ).all()

    @app.patch("/api/v1/users/{user_id}", response_model=UserView)
    async def set_user_status(user_id: uuid.UUID, data: UserStatus, current: Admin) -> User:
        if user_id == current.user.id and not data.active:
            raise AppError(
                409, "self_disable", "You cannot disable your own administrator account."
            )
        async with db.sessions.begin() as session:
            # Serialize administrator state changes so concurrently disabling each other
            # cannot remove every active administrator.
            await session.execute(
                select(User.id).where(User.role == "admin").order_by(User.id).with_for_update()
            )
            user = await session.get(User, user_id, with_for_update=True)
            acting = await session.get(User, current.user.id)
            if acting is None or not acting.active:
                raise AppError(403, "forbidden", "Administrator access is required.")
            if user is None:
                raise AppError(404, "not_found", "User not found.")
            user.active = data.active
            if not data.active:
                await session.execute(
                    update(AuthSession)
                    .where(AuthSession.user_id == user.id, AuthSession.revoked_at.is_(None))
                    .values(revoked_at=func.clock_timestamp())
                )
            audit(session, "user.status_changed", current.user.id, user.id, active=data.active)
            return user

    @app.post("/api/v1/profiles", response_model=ProfileView, status_code=201)
    async def create_profile(data: ProfileCreate, current: Current) -> Profile:
        async with db.sessions.begin() as session:
            profile = Profile(owner_id=current.user.id, **data.model_dump())
            session.add(profile)
            await session.flush()
            session.add(ProfileMembership(profile_id=profile.id, user_id=current.user.id))
            audit(session, "profile.created", current.user.id, profile.id)
            return profile

    @app.get("/api/v1/profiles", response_model=list[ProfileView])
    async def profiles(
        current: Current,
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
        offset: Annotated[int, Query(ge=0, le=100000)] = 0,
    ) -> Any:
        async with db.sessions() as session:
            return (
                await session.scalars(
                    select(Profile)
                    .join(ProfileMembership)
                    .where(ProfileMembership.user_id == current.user.id)
                    .order_by(Profile.created_at, Profile.id)
                    .offset(offset)
                    .limit(limit)
                )
            ).all()

    @app.get("/api/v1/profiles/{profile_id}", response_model=ProfileView)
    async def get_profile(profile_id: uuid.UUID, current: Current) -> Profile:
        async with db.sessions() as session:
            profile = await session.scalar(
                select(Profile)
                .join(ProfileMembership)
                .where(Profile.id == profile_id, ProfileMembership.user_id == current.user.id)
            )
            if profile is None:
                raise AppError(404, "not_found", "Profile not found.")
            return profile

    @app.put("/api/v1/profiles/{profile_id}", response_model=ProfileView)
    async def update_profile(
        profile_id: uuid.UUID, data: ProfileUpdate, current: Current
    ) -> Profile:
        async with db.sessions.begin() as session:
            profile = await session.scalar(
                select(Profile)
                .where(Profile.id == profile_id, Profile.owner_id == current.user.id)
                .with_for_update()
            )
            if profile is None:
                raise AppError(404, "not_found", "Owned profile not found.")
            if profile.version != data.version:
                raise AppError(409, "version_conflict", "Profile changed; refresh before saving.")
            for key, value in data.model_dump(exclude={"version"}).items():
                setattr(profile, key, value)
            profile.version += 1
            audit(session, "profile.updated", current.user.id, profile.id, version=profile.version)
            return profile

    async def membership(
        profile_id: uuid.UUID, user_id: uuid.UUID, current: Principal, remove: bool
    ) -> None:
        async with db.sessions.begin() as session:
            profile = await session.scalar(
                select(Profile)
                .where(Profile.id == profile_id, Profile.owner_id == current.user.id)
                .with_for_update()
            )
            if profile is None:
                raise AppError(404, "not_found", "Owned profile not found.")
            if profile.owner_id == user_id:
                raise AppError(409, "owner_membership", "The owner's membership cannot be changed.")
            member = await session.get(User, user_id)
            if member is None or (not remove and not member.active):
                raise AppError(404, "not_found", "Active user not found.")
            if remove:
                existing = await session.get(ProfileMembership, (profile_id, user_id))
                if existing:
                    await session.delete(existing)
            else:
                await session.execute(
                    insert(ProfileMembership)
                    .values(profile_id=profile_id, user_id=user_id)
                    .on_conflict_do_nothing()
                )
            audit(
                session,
                "profile.access_revoked" if remove else "profile.access_granted",
                current.user.id,
                profile_id,
                member_id=str(user_id),
            )

    @app.get("/api/v1/profiles/{profile_id}/members")
    async def profile_members(profile_id: uuid.UUID, current: Current) -> Any:
        async with db.sessions() as session:
            await app.state.planning.profile(session, profile_id, current, owner=True)
            users = (
                await session.scalars(
                    select(User)
                    .join(ProfileMembership)
                    .where(ProfileMembership.profile_id == profile_id)
                    .order_by(User.username)
                )
            ).all()
            return [
                {"id": user.id, "username": user.username, "active": user.active} for user in users
            ]

    @app.post("/api/v1/profiles/{profile_id}/members", status_code=204)
    async def invite_member(
        profile_id: uuid.UUID, data: ProfileMemberAdd, current: Current
    ) -> Response:
        async with db.sessions() as session:
            await app.state.planning.profile(session, profile_id, current, owner=True)
            user_id = await session.scalar(
                select(User.id).where(User.username == data.username, User.active.is_(True))
            )
            if user_id is None:
                raise AppError(404, "not_found", "Active household account not found.")
        await membership(profile_id, user_id, current, False)
        return Response(status_code=204)

    @app.put("/api/v1/profiles/{profile_id}/members/{user_id}", status_code=204)
    async def grant(profile_id: uuid.UUID, user_id: uuid.UUID, current: Current) -> Response:
        await membership(profile_id, user_id, current, False)
        return Response(status_code=204)

    @app.delete("/api/v1/profiles/{profile_id}/members/{user_id}", status_code=204)
    async def ungrant(profile_id: uuid.UUID, user_id: uuid.UUID, current: Current) -> Response:
        await membership(profile_id, user_id, current, True)
        return Response(status_code=204)

    @app.post("/api/v1/jobs", response_model=JobView, status_code=202)
    async def enqueue(
        data: JobCreate,
        current: Admin,
        idempotency_key: Annotated[
            str, Header(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.:-]+$")
        ],
    ) -> Job:
        return await queue.enqueue(
            data, f"user:{current.user.id}", idempotency_key, current.user.id
        )

    @app.get("/api/v1/jobs", response_model=list[JobView])
    async def jobs(
        current: Admin,
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
        offset: Annotated[int, Query(ge=0, le=100000)] = 0,
    ) -> Any:
        async with db.sessions() as session:
            return (
                await session.scalars(
                    select(Job).order_by(Job.created_at.desc(), Job.id).offset(offset).limit(limit)
                )
            ).all()

    @app.get("/api/v1/jobs/{job_id}", response_model=JobView)
    async def job(job_id: uuid.UUID, current: Admin) -> Job:
        async with db.sessions() as session:
            result = await session.get(Job, job_id)
            if result is None:
                raise AppError(404, "not_found", "Job not found.")
            return result

    @app.get("/api/v1/jobs/{job_id}/attempts")
    async def attempts(job_id: uuid.UUID, current: Admin) -> list[dict[str, Any]]:
        async with db.sessions() as session:
            rows = (
                await session.scalars(
                    select(JobAttempt)
                    .where(JobAttempt.job_id == job_id)
                    .order_by(JobAttempt.number)
                )
            ).all()
            return [
                {
                    "number": row.number,
                    "outcome": row.outcome,
                    "started_at": row.started_at,
                    "finished_at": row.finished_at,
                    "error_code": row.error_code,
                }
                for row in rows
            ]

    @app.post("/api/v1/jobs/{job_id}/cancel", response_model=JobView)
    async def cancel(job_id: uuid.UUID, current: Admin) -> Job:
        return await queue.cancel(job_id, current.user.id)

    @app.get("/api/v1/workers")
    async def workers(current: Admin) -> list[dict[str, Any]]:
        async with db.sessions() as session:
            rows = (
                await session.execute(
                    select(
                        WorkerHeartbeat,
                        (func.clock_timestamp() - WorkerHeartbeat.seen_at).label("age"),
                    )
                    .order_by(WorkerHeartbeat.seen_at.desc())
                    .limit(100)
                )
            ).all()
            return [
                {
                    "id": row[0].id,
                    "seen_at": row[0].seen_at,
                    "stopped_at": row[0].stopped_at,
                    "healthy": row[0].stopped_at is None and row[1].total_seconds() < 20,
                }
                for row in rows
            ]

    @app.get("/api/v1/audit-events")
    async def audit_events(
        current: Admin,
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
        offset: Annotated[int, Query(ge=0, le=100000)] = 0,
    ) -> list[dict[str, Any]]:
        async with db.sessions() as session:
            rows = (
                await session.scalars(
                    select(AuditEvent)
                    .order_by(AuditEvent.created_at.desc(), AuditEvent.id)
                    .offset(offset)
                    .limit(limit)
                )
            ).all()
            return [
                {
                    "id": row.id,
                    "actor_id": row.actor_id,
                    "action": row.action,
                    "target_id": row.target_id,
                    "created_at": row.created_at,
                    "details": row.details,
                }
                for row in rows
            ]

    add_catalogue_routes(app, app.state.catalogue, principal, admin)
    add_planning_routes(app, app.state.planning, principal, admin)
    add_download_routes(app, app.state.downloads, principal, admin)
    add_tracking_routes(app, app.state.tracking, principal, admin)
    add_batch_routes(app, app.state.batches, principal)
    add_operations_routes(app, Operations(db, settings), admin)
    add_integration_routes(app, Telegram(db, settings), principal, admin)
    add_acquisition_routes(app, Acquisition(db, settings), principal)
    add_assistant_routes(app, Assistant(db, settings), principal)
    add_metadata_routes(app, Metadata(db, settings), principal)
    add_web_routes(app, principal, admin)
    add_web_provider_routes(app, admin)
    add_website(app)
    return app
