import asyncio
import json
import logging.config
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Annotated, Any

import typer
import uvicorn
from fastapi.encoders import jsonable_encoder
from pydantic import SecretStr, ValidationError
from sqlalchemy import select

from media_platform.catalogue import Catalogue
from media_platform.catalogue_schemas import ObservationInput, TitleCreate, TitleView
from media_platform.config import Settings, load_settings
from media_platform.db import Database
from media_platform.download_schemas import ResourceCreate, ResourceView
from media_platform.downloads import Downloads
from media_platform.errors import AppError
from media_platform.jobs import Queue
from media_platform.logging import log_config
from media_platform.migrate import upgrade
from media_platform.models import DownloadPlan, User
from media_platform.planning import Planning
from media_platform.planning_schemas import CandidateView, PlanView, ReleaseInput
from media_platform.schemas import JobCreate, PingPayload, UserCreate
from media_platform.security import Security
from media_platform.storage import DownloadError
from media_platform.worker import run_worker

app = typer.Typer(no_args_is_help=True, pretty_exceptions_enable=False)


@app.command()
def integration_status() -> None:
    """Show redacted connection configuration; make no network request."""
    from media_platform.gemini_settings import effective
    from media_platform.integration_config import connection_status

    settings = settings_or_exit()
    typer.echo(
        json.dumps(
            {
                "telegram": connection_status(settings.telegram, True),
                "gemini": connection_status(effective(settings), True),
            }
        )
    )


@app.command()
def telegram(once: bool = False) -> None:
    """Run the separately configured optional Telegram worker."""
    from media_platform.integration_config import IntegrationError
    from media_platform.telegram_worker import run_telegram

    settings = settings_or_exit()
    logging.config.dictConfig(log_config(settings.log_level))
    try:
        asyncio.run(run_telegram(settings, once))
    except IntegrationError as error:
        typer.echo("Telegram stopped: " + error.code, err=True)
        raise typer.Exit(1) from None
    except Exception:
        typer.echo(
            "Telegram stopped; check private configuration and database readiness.", err=True
        )
        raise typer.Exit(1) from None


def settings_or_exit() -> Settings:
    try:
        return load_settings()
    except Exception:
        typer.echo("Invalid configuration; check the TOML file and MEDIA_ settings.", err=True)
        raise typer.Exit(1) from None


def run_local[T](operation: Callable[[Database, Settings], Awaitable[T]]) -> T:
    settings = settings_or_exit()

    async def run() -> T:
        db = Database(settings)
        try:
            if not await db.ready():
                raise RuntimeError("Migrations required")
            return await operation(db, settings)
        finally:
            await db.close()

    try:
        return asyncio.run(run())
    except AppError as exc:
        typer.echo(exc.message, err=True)
        raise typer.Exit(1) from None
    except DownloadError as exc:
        typer.echo("Download operation stopped: " + exc.code, err=True)
        raise typer.Exit(1) from None
    except Exception:
        typer.echo(
            "Operation failed; check database availability, migrations and configuration.", err=True
        )
        raise typer.Exit(1) from None


@app.command()
def migrate() -> None:
    """Apply packaged database migrations. Run locally as the service account."""
    try:
        upgrade(settings_or_exit())
    except typer.Exit:
        raise
    except Exception:
        typer.echo("Migration failed; check database access and schema compatibility.", err=True)
        raise typer.Exit(1) from None
    typer.echo("Database migrations applied.")


@app.command()
def serve() -> None:
    """Start the loopback HTTP API; credentials must not cross unencrypted LAN HTTP."""
    settings = settings_or_exit()
    uvicorn.run(
        "media_platform.api:create_app",
        factory=True,
        host=settings.api_host,
        port=settings.api_port,
        log_config=log_config(settings.log_level),
        proxy_headers=False,
        access_log=False,
        server_header=False,
        limit_concurrency=64,
        timeout_keep_alive=5,
    )


@app.command()
def worker(once: bool = False) -> None:
    """Process durable jobs. --once handles at most one currently available job."""
    settings = settings_or_exit()
    logging.config.dictConfig(log_config(settings.log_level))
    try:
        asyncio.run(run_worker(settings, once))
    except Exception:
        logging.getLogger(__name__).error("worker_startup_failed")
        raise typer.Exit(1) from None


@app.command()
def bootstrap_admin(username: str) -> None:
    """Create the first administrator only; password is read with echo disabled."""
    password = typer.prompt("Password (12+ characters)", hide_input=True, confirmation_prompt=True)
    try:
        data = UserCreate(username=username, password=SecretStr(password), role="admin")
    except ValidationError:
        typer.echo(
            "Invalid username or password; use a 3–64 character username and 12–256 character password.",
            err=True,
        )
        raise typer.Exit(1) from None

    async def create(db: Database, settings: Settings) -> str:
        user = await Security(db, settings).create_user(data, bootstrap=True)
        return str(user.id)

    typer.echo(f"Administrator created: {run_local(create)}")


@app.command()
def reset_password(username: str) -> None:
    """Local account recovery; invalidates every existing session for this user."""
    password = typer.prompt(
        "New password (12+ characters)", hide_input=True, confirmation_prompt=True
    )
    try:
        data = UserCreate(username=username, password=SecretStr(password))
    except ValidationError:
        typer.echo("Invalid username or password.", err=True)
        raise typer.Exit(1) from None

    async def reset(db: Database, settings: Settings) -> None:
        async with db.sessions() as session:
            user_id = await session.scalar(select(User.id).where(User.username == data.username))
        if user_id is None:
            raise AppError(404, "not_found", "User not found.")
        await Security(db, settings).change_password(user_id, data.password.get_secret_value())

    run_local(reset)
    typer.echo("Password changed; existing sessions revoked.")


@app.command()
def status() -> None:
    """Check database schema readiness without displaying credentials."""

    async def check(db: Database, settings: Settings) -> dict[str, str]:
        return {"status": "ready"}

    typer.echo(json.dumps(run_local(check)))


@app.command()
def download_schedule() -> None:
    """Show configured windows and bandwidth shares without secrets."""
    from media_platform.schedule import status as schedule_status

    typer.echo(json.dumps(schedule_status(settings_or_exit().download_operations), default=str))


@app.command()
def scan_library() -> None:
    """Queue a non-destructive scan; inspect its durable receipt through the admin API."""
    from media_platform.operations import Operations

    async def request(db: Database, settings: Settings) -> dict[str, str]:
        scan = await Operations(db, settings).request_scan()
        return {"scan_id": str(scan.id), "state": scan.state}

    typer.echo(json.dumps(run_local(request)))


@app.command()
def storage_status() -> None:
    """Show enrolled-root health, free space and outstanding reservations."""
    from media_platform.operations import Operations

    async def inspect(db: Database, settings: Settings) -> list[dict[str, Any]]:
        return await Operations(db, settings).storage_status()

    typer.echo(json.dumps(run_local(inspect)))


@app.command()
def reattach_storage(kind: str, allow_missing: bool = False) -> None:
    """Explicit restore recovery: verify media and bind an existing private directory to its saved root ID."""
    from media_platform.operations import Operations

    async def attach(db: Database, settings: Settings) -> dict[str, Any]:
        return await Operations(db, settings).reattach_storage(kind, allow_missing)

    typer.echo(json.dumps(run_local(attach)))


@app.command()
def enqueue_ping(
    key: Annotated[str, typer.Option()] = "local-diagnostic",
    delay: Annotated[float, typer.Option(min=0, max=30)] = 0,
) -> None:
    """Enqueue an idempotent diagnostic. Use a fresh key for a new job."""
    if not 1 <= len(key) <= 128:
        raise typer.BadParameter("Key length must be 1–128 characters")

    async def enqueue(db: Database, settings: Settings) -> str:
        job = await Queue(db, settings).enqueue(
            JobCreate(kind="maintenance.ping", payload=PingPayload(delay_seconds=delay)),
            "local-cli",
            key,
            None,
        )
        return str(job.id)

    typer.echo(run_local(enqueue))


def read_catalogue_json(path: Path) -> bytes:
    try:
        with path.open("rb") as source:
            data = source.read(settings_or_exit().max_body_bytes + 1)
        if len(data) > settings_or_exit().max_body_bytes:
            raise ValueError("File too large")
        return data
    except OSError, ValueError:
        typer.echo(
            "Cannot read the metadata file or it exceeds the configured request limit.", err=True
        )
        raise typer.Exit(1) from None


@app.command()
def catalogue_create(path: Path) -> None:
    """Create a canonical title from a local TitleCreate JSON file. No network access."""
    try:
        data = TitleCreate.model_validate_json(read_catalogue_json(path))
    except ValidationError:
        typer.echo("Invalid canonical-title JSON; see the catalogue input contract.", err=True)
        raise typer.Exit(1) from None

    async def create(db: Database, settings: Settings) -> TitleView:
        return TitleView.model_validate(await Catalogue(db).create_title(data, None))

    typer.echo(run_local(create).model_dump_json())


@app.command()
def catalogue_import(path: Path) -> None:
    """Import one bounded source snapshot from a local JSON file. Does not confirm a match."""
    try:
        data = ObservationInput.model_validate_json(read_catalogue_json(path))
    except ValidationError:
        typer.echo("Invalid source-observation JSON; see the catalogue input contract.", err=True)
        raise typer.Exit(1) from None

    async def ingest(db: Database, settings: Settings) -> dict[str, str | int]:
        record = await Catalogue(db).ingest(data, None)
        return {"record_id": str(record.id), "revision": record.revision}

    typer.echo(json.dumps(run_local(ingest)))


@app.command()
def catalogue_search(query: str) -> None:
    """Search verified local aliases; similar names are suggestions, never confirmations."""
    if not 1 <= len(query.strip()) <= 300:
        raise typer.BadParameter("Query length must be 1–300 characters")

    async def search(db: Database, settings: Settings) -> dict:
        return await Catalogue(db).search(query)

    typer.echo(json.dumps(jsonable_encoder(run_local(search)), ensure_ascii=False))


@app.command()
def catalogue_resolve(record_id: uuid.UUID) -> None:
    """Explain the current decision for a locally observed source record."""
    from media_platform.catalogue_schemas import Resolution

    async def resolve(db: Database, settings: Settings) -> Resolution:
        return await Catalogue(db).resolve(record_id)

    typer.echo(run_local(resolve).model_dump_json())


@app.command()
def planning_import_release(path: Path) -> None:
    """Import bounded release metadata tied to confirmed mappings; never start a transfer."""
    try:
        data = ReleaseInput.model_validate_json(read_catalogue_json(path))
    except ValidationError:
        typer.echo("Invalid release JSON; see the planning input contract.", err=True)
        raise typer.Exit(1) from None

    async def ingest(db: Database, settings: Settings) -> CandidateView:
        return CandidateView.model_validate(await Planning(db).ingest_release(data, None))

    typer.echo(run_local(ingest).model_dump_json())


@app.command()
def planning_inspect(plan_id: uuid.UUID) -> None:
    """Inspect a plan locally without exposing confirmation secrets or authorizing it."""

    async def inspect(db: Database, settings: Settings) -> PlanView:
        async with db.sessions() as session:
            row = await session.get(DownloadPlan, plan_id)
            if row is None:
                raise AppError(404, "not_found", "Plan not found.")
            return PlanView.model_validate(row)

    typer.echo(run_local(inspect).model_dump_json())


@app.command()
def storage_init() -> None:
    """Explicitly enroll empty private staging/library directories as the service account."""

    async def initialize(db: Database, settings: Settings) -> list[dict[str, str]]:
        rows = await Downloads(db, settings).init_storage()
        return [{"id": str(row.id), "kind": row.kind, "path": row.path} for row in rows]

    typer.echo(json.dumps(run_local(initialize)))


@app.command()
def download_resource(path: Path) -> None:
    """Import a private HTTP resource document; prints no URL or secret."""
    try:
        data = ResourceCreate.model_validate_json(read_catalogue_json(path))
    except ValidationError:
        typer.echo("Invalid private resource document.", err=True)
        raise typer.Exit(1) from None

    async def create(db: Database, settings: Settings) -> ResourceView:
        return ResourceView.model_validate(await Downloads(db, settings).add_resource(data, None))

    typer.echo(run_local(create).model_dump_json())


@app.command()
def tracking_feed(path: Path) -> None:
    """Configure an explicitly permitted manifest feed from a private JSON file."""
    from media_platform.tracking import Tracking
    from media_platform.tracking_schemas import FeedSet, FeedView

    try:
        data = FeedSet.model_validate_json(read_catalogue_json(path))
    except ValidationError:
        typer.echo("Invalid private provider configuration.", err=True)
        raise typer.Exit(1) from None

    async def configure(db: Database, settings: Settings) -> FeedView:
        return FeedView.model_validate(await Tracking(db, settings).set_feed(data, None))

    typer.echo(run_local(configure).model_dump_json())


@app.command()
def tracking_schedule() -> None:
    """Enqueue due feed/watch work, respecting backoff and existing jobs."""
    from media_platform.tracking import Tracking

    async def schedule(db: Database, settings: Settings) -> dict:
        return {"queued": await Tracking(db, settings).schedule()}

    typer.echo(json.dumps(run_local(schedule)))


@app.command()
def torrent_resource(path: Path) -> None:
    """Import private v1 metainfo and peer settings bound to a reviewed candidate."""
    from media_platform.torrent_schemas import TorrentResourceCreate, TorrentResourceView
    from media_platform.torrents import Torrents

    try:
        data = TorrentResourceCreate.model_validate_json(read_catalogue_json(path))
    except ValidationError:
        typer.echo("Invalid private torrent resource document.", err=True)
        raise typer.Exit(1) from None

    async def create(db: Database, settings: Settings) -> TorrentResourceView:
        return TorrentResourceView.model_validate(
            await Torrents(db, settings).add_resource(data, None)
        )

    typer.echo(run_local(create).model_dump_json())


@app.command()
def torrent_inspect(path: Path) -> None:
    """List v1 torrent file indices without exposing trackers or starting a download."""
    import base64

    from media_platform.storage import DownloadError
    from media_platform.torrent_meta import MAX_META, inspect

    try:
        with path.open("rb") as source:
            raw = source.read(MAX_META + 1)
        result = inspect(base64.b64encode(raw).decode("ascii"))
    except OSError, DownloadError:
        typer.echo("Cannot inspect this v1 torrent file.", err=True)
        raise typer.Exit(1) from None
    typer.echo(json.dumps(result, ensure_ascii=True))
