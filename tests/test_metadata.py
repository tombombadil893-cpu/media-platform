import json
import threading
import uuid
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest
from sqlalchemy import delete, func, select, update
from test_batches import batch as batch
from test_downloads import media as media
from test_downloads import server as server
from test_guided_chat import button, buttons
from test_guided_chat import guided as guided
from test_planning import setup as setup
from test_telegram import bot as bot

from media_platform.metadata_schemas import MetadataSettings
from media_platform.metadata_transport import normalize, plain_html
from media_platform.models import (
    CatalogueEpisode,
    CatalogueTitle,
    MetadataDocument,
    MetadataSnapshot,
    ProviderBudget,
    SourceRecord,
    SynopsisCandidate,
    Transfer,
    User,
)


@pytest.fixture
def metadata_server():
    state = SimpleNamespace(
        requests=[],
        status=200,
        show={
            "id": 11,
            "name": "Original Portal Expedition",
            "premiered": "2025-01-01",
            "type": "Animation",
            "genres": ["Fantasy", "Adventure"],
            "summary": "<p>An explorer is transported into another world and discovers extraordinary powers while protecting a village.</p>",
        },
        episodes=[
            {
                "id": i,
                "name": f"Original episode {i}",
                "season": 1,
                "number": i,
                "airstamp": (datetime.now(UTC) + timedelta(days=i)).isoformat(),
            }
            for i in range(1, 8)
        ],
    )

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            state.requests.append(self.path)
            payload = (
                [{"score": 1, "show": state.show}]
                if self.path.startswith("/search/")
                else state.episodes
                if "/episodes" in self.path
                else state.show
            )
            body = json.dumps(payload).encode()
            self.send_response(state.status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            if state.status == 429:
                self.send_header("Retry-After", "30")
            self.end_headers()
            self.wfile.write(body)

    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=http.serve_forever, daemon=True)
    thread.start()
    state.origin = f"http://127.0.0.1:{http.server_port}"
    yield state
    http.shutdown()
    http.server_close()
    thread.join()


async def prepare(g, db, metadata_server):
    g.t.settings.metadata = MetadataSettings(
        enabled=True, base_url=metadata_server.origin, allow_loopback_http=True
    )
    async with db.sessions.begin() as session:
        await session.execute(
            update(User).where(User.id == g.t.s.current.user.id).values(role="admin")
        )


async def release_budget(db):
    async with db.sessions.begin() as session:
        await session.execute(
            delete(ProviderBudget).where(ProviderBudget.provider == "metadata.tvmaze")
        )


async def import_and_map(g, db):
    results = await g.send("/metadata Original Portal")
    await release_budget(db)
    preview = await g.send(buttons(results)[0]["callback_data"], True)
    assert "No download" in preview["text"]
    imported = await g.send(button(preview, "Import reviewed"), True)
    source = await g.send(button(imported, "Review source identity"), True)
    create = await g.send(button(source, "Create distinct anime"), True)
    created = await g.send(button(create, "Confirm identity"), True)
    return await g.send(button(created, "Continue onboarding"), True)


async def test_metadata_to_reviewed_catalogue_outline_plot_and_calendar(
    guided, db, metadata_server, client
):
    g = guided
    await prepare(g, db, metadata_server)
    source = await import_and_map(g, db)
    outline = await g.send(button(source, "Review numbered season"), True)
    assert "Save reviewed" not in json.dumps(buttons(outline))
    outline = await g.send(button(outline, "Continue outline"), True)
    saved = await g.send(button(outline, "Save reviewed season"), True)
    assert "7 reviewed" in saved["text"]
    source = await g.send(button(saved, "Source"), True)
    summaries = await g.send(button(source, "Review English"), True)
    summary = await g.send(buttons(summaries)[0]["callback_data"], True)
    assert "extraordinary powers" in summary["text"] and "CC BY-SA" in summary["text"]
    before = await g.send("/plot transported extraordinary powers")
    assert "No reviewed matches" in before["text"]
    saved = await g.send(button(summary, "Confirm this is English"), True)
    matches = await g.send("/plot transported extraordinary powers")
    assert "Original Portal Expedition" in matches["text"]
    title = await g.send(button(matches, "Original Portal Expedition"), True)
    calendar = await g.send(button(title, "Airing schedule"), True)
    assert "episode 1:" in calendar["text"] and "do not establish availability" in calendar["text"]
    async with db.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(Transfer)) == 0
        assert await session.scalar(select(func.count()).select_from(MetadataDocument)) == 1
        title = await session.scalar(
            select(CatalogueTitle).where(CatalogueTitle.name == "Original Portal Expedition")
        )
        assert (
            await session.scalar(
                select(func.count())
                .select_from(CatalogueEpisode)
                .where(CatalogueEpisode.title_id == title.id)
            )
            == 7
        )
        row = await session.scalar(
            select(SynopsisCandidate).join(SourceRecord).where(SourceRecord.provider == "tvmaze")
        )
        assert row.review == "verified_english"
    assert all("generateContent" not in path for path in metadata_server.requests)


async def test_metadata_api_permission_expiry_replay_and_backoff(
    guided, db, metadata_server, client
):
    g = guided
    g.t.settings.metadata = MetadataSettings(
        enabled=True, base_url=metadata_server.origin, allow_loopback_http=True
    )
    prefix = f"/api/v1/metadata/profiles/{g.t.s.profile}"
    result = await client.post(prefix + "/preview", headers=g.t.s.headers, json={"show_id": 11})
    assert result.status_code == 200, result.text
    snapshot_id = result.json()["id"]
    request = {"snapshot_id": snapshot_id, "confirm": True}
    denied = await client.post(prefix + "/import", headers=g.t.s.headers, json=request)
    assert denied.status_code == 403
    await prepare(g, db, metadata_server)
    imported = await client.post(prefix + "/import", headers=g.t.s.headers, json=request)
    assert imported.status_code == 200
    repeated = await client.post(prefix + "/import", headers=g.t.s.headers, json=request)
    assert repeated.json()["already_imported"]
    assert repeated.json()["record_id"] == imported.json()["record_id"]
    await release_budget(db)
    result = await client.post(prefix + "/preview", headers=g.t.s.headers, json={"show_id": 11})
    async with db.sessions.begin() as session:
        row = await session.get(MetadataSnapshot, uuid.UUID(result.json()["id"]))
        row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    expired = await client.post(
        prefix + "/import",
        headers=g.t.s.headers,
        json={"snapshot_id": result.json()["id"], "confirm": True},
    )
    assert expired.status_code == 409
    await release_budget(db)
    metadata_server.status = 429
    failed = await client.post(prefix + "/search", headers=g.t.s.headers, json={"query": "Portal"})
    assert failed.status_code == 503 and "provider_backoff" in failed.text
    n = len(metadata_server.requests)
    await client.post(prefix + "/search", headers=g.t.s.headers, json={"query": "Portal"})
    assert len(metadata_server.requests) == n


def test_html_normalization_and_bounded_unknown_specials(metadata_server):
    assert plain_html("<p>Safe &amp; plain</p><script>evil()</script>") == "Safe & plain"
    metadata_server.episodes.append(
        {"id": 200, "season": 0, "number": None, "name": "Original special", "airstamp": None}
    )
    value = normalize(metadata_server.show, metadata_server.episodes)
    assert value["observation"]["episodes"][-1]["kind"] == "special"
    assert value["schedule"][-1]["number"] is None
    assert "<p>" not in value["observation"]["synopses"][0]["text"]
