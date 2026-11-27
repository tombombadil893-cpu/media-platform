import os

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url

from media_platform.api import create_app
from media_platform.config import Settings
from media_platform.models import Base


@pytest.fixture
def settings(tmp_path):
    url = os.environ.get("MEDIA_TEST_DATABASE_URL")
    if not url or make_url(url).database != "media_platform_test":
        pytest.fail(
            "Run tools/test_foundation.py; tests require the isolated media_platform_test database."
        )
    configured = Settings(
        database_url=url,
        state_dir=tmp_path,
        worker_poll_seconds=0.05,
        worker_lease_seconds=3,
        worker_shutdown_seconds=0,
        worker_concurrency=2,
    )
    if make_url(configured.database_url.get_secret_value()) != make_url(url):
        pytest.fail("MEDIA_DATABASE_URL must match the isolated test database URL")
    return configured


@pytest.fixture
async def app(settings):
    application = create_app(settings)
    async with application.router.lifespan_context(application):
        async with application.state.db.engine.begin() as connection:
            await connection.execute(
                text("TRUNCATE " + ", ".join(Base.metadata.tables) + " CASCADE")
            )
        yield application


@pytest.fixture
def db(app):
    return app.state.db


@pytest.fixture
async def client(app):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://localhost",
    ) as client:
        yield client
