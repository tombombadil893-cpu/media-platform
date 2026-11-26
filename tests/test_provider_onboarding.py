import asyncio
import json
import uuid

from sqlalchemy import select, update
from test_aniliberty import provider_fixture
from test_batches import batch as batch
from test_downloads import media as media
from test_downloads import server as server
from test_guided_chat import button, buttons, click_update
from test_guided_chat import guided as guided
from test_planning import setup as setup
from test_telegram import bot as bot

from media_platform.aniliberty import API, browse_preview, normalize_many, poll
from media_platform.catalogue_schemas import EpisodeMappingSet, MappingSet, ObservationInput
from media_platform.config import Settings
from media_platform.guided_chat import GuidedChat
from media_platform.models import ProviderFeed, StorageRoot, TelegramBinding, TelegramEvent, User
from media_platform.provider_http import Fetch


def two_episodes():
    details, raw, first = provider_fixture()
    second = first.model_copy(
        update={
            "episode_id": uuid.uuid4(),
            "ordinal": 2,
            "file_index": 0,
            "file_name": "episode-02.mkv",
            "size_bytes": 6,
        }
    )
    details["episodes"].append({"id": str(second.episode_id), "ordinal": 2})
    return details, raw, first, second


def test_multi_episode_provider_keeps_exact_file_mapping_and_revalidates_manifest():
    details, raw, first, second = two_episodes()
    manifest = normalize_many(details, {456: raw}, [second, first])
    assert [e.number for e in manifest.observation.episodes] == ["1", "2"]
    assert {r.source_episode_id: r.torrent_file_index for r in manifest.releases} == {
        str(first.episode_id): 1,
        str(second.episode_id): 0,
    }
    preview = browse_preview(details, raw, 456)
    assert preview["files"][0]["name"] == "episode-02.mkv" and "hls" not in json.dumps(preview)
    assert "torrent_metainfo" not in json.dumps(preview)


async def test_multi_episode_poll_fetches_shared_pack_once_and_reuses_current_evidence(monkeypatch):
    details, raw, first, second = two_episodes()
    calls = []

    def fetch(url, settings, etag, modified, **kwargs):
        calls.append(url)
        return Fetch(raw if url.endswith("/file") else json.dumps(details).encode(), None, None)

    monkeypatch.setattr("media_platform.aniliberty.fetch", fetch)
    private = json.dumps(
        {
            "endpoint": f"{API}/anime/releases/123",
            "selections": [s.model_dump(mode="json") for s in [first, second]],
        }
    )
    initial = await poll(private, Settings())
    again = await poll(private, Settings(), initial)
    assert len(initial.releases) == 2 and len(calls) == 4
    assert calls.count(f"{API}/anime/torrents/456/file") == 2
    assert [r.valid_until for r in again.releases] == [r.valid_until for r in initial.releases]


async def test_guided_provider_enrollment_is_explicit_disabled_and_idempotent(
    guided, db, monkeypatch
):
    g = guided
    details, raw, first, second = two_episodes()
    calls = []

    async def fake_discover(settings, query, *, browse=None):
        calls.append(browse)
        if browse["operation"] == "search":
            return {
                "results": [{"release_id": 123, "titles": [details["name"]["main"]], "year": 2026}]
            }
        return browse_preview(
            details, raw if browse.get("torrent_id") else None, browse.get("torrent_id")
        )

    monkeypatch.setattr("media_platform.provider_onboarding.discover", fake_discover)
    g.t.settings.provider_origins = ["https://api.anilibria.app"]
    async with db.sessions.begin() as session:
        await session.execute(
            update(User).where(User.id == g.t.s.current.user.id).values(role="admin")
        )
    observed = ObservationInput.model_validate(browse_preview(details)["observation"])
    record = await g.t.s.cat.ingest(observed, None)
    await g.t.s.cat.set_mapping(
        record.id,
        MappingSet(
            state="confirmed",
            title_id=g.t.s.title.id,
            part_id=g.t.s.part.id,
            observation_revision=record.revision,
            reason="Explicit synthetic mapping",
        ),
        None,
    )
    for selection, target in [(first, g.t.s.episode.id), (second, g.t.second.id)]:
        await g.t.s.cat.set_episode_mapping(
            record.id,
            str(selection.episode_id),
            EpisodeMappingSet(
                episode_id=target,
                observation_revision=1,
                mapping_version=1,
                reason="Explicit synthetic episode mapping",
            ),
            None,
        )
    found = await g.send("/anime Original generated")
    release = await g.send(buttons(found)[0]["callback_data"], True)
    files = await g.send(button(release, "Torrent 456"), True)
    for number, index in [(1, 1), (2, 0)]:
        chosen_episode = await g.send(button(files, f"Choose file for episode {number}"), True)
        review = await g.send(button(chosen_episode, f"File {index}:"), True)
        assert f"episode {number}" in review["text"]
        files = await g.send(button(review, "Add reviewed episode/file"), True)
    reviewed = await g.send(button(files, "Review complete provider"), True)
    async with db.sessions() as session:
        assert await session.scalar(select(ProviderFeed)) is None
    save = button(reviewed, "I own this media")
    for _ in range(2):
        g.number += 1
        await g.worker.service.accept(g.worker.key, click_update(g.number, save))
    async with db.sessions() as session:
        events = list(
            (
                await session.scalars(select(TelegramEvent).where(TelegramEvent.state == "pending"))
            ).all()
        )
        binding = await session.get(TelegramBinding, events[0].binding_id)
        principal = await g.worker.service.grant(session, binding)
    await asyncio.gather(
        *(GuidedChat(db, g.t.settings).handle(e.id, binding.id, principal) for e in events)
    )
    async with db.sessions() as session:
        feed = await session.scalar(select(ProviderFeed))
        assert feed.version == 1 and not feed.enabled and feed.permission_basis == "owned"
        root = await session.get(StorageRoot, feed.staging_root_id)
        stored = json.loads(
            g.t.b.downloads.storage.secret_read(root, feed.endpoint_name, feed.endpoint_hash)
        )
        assert len(stored["selections"]) == 2
        replies = list(
            (
                await session.scalars(select(TelegramEvent).where(TelegramEvent.state == "ready"))
            ).all()
        )
        created = next(e for e in replies if e.reply.startswith("Saved 2"))
        enable = button({"reply_markup": created.markup}, "Review enabling")
    await g.worker.cycle()
    enabled_review = await g.send(enable, True)
    await g.send(button(enabled_review, "Enable reviewed provider"), True)
    async with db.sessions() as session:
        feed = await session.scalar(select(ProviderFeed))
        assert feed.version == 2 and feed.enabled
    assert len(calls) == 3
