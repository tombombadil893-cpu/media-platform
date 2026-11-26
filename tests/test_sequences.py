import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic import command
from pydantic import SecretStr
from sqlalchemy import func, select, update
from sqlalchemy.engine import make_url
from test_batches import authorize, count
from test_batches import batch as batch
from test_downloads import media as media
from test_downloads import server as server
from test_planning import REASON
from test_planning import setup as setup
from test_telegram import bot as bot
from test_telegram import configure, message, pair
from test_torrents import seed as seed
from test_torrents import torrent as torrent

from media_platform.backup import create, pg, restore_database, sql
from media_platform.batch_schemas import BatchCreate, BatchExecute, BatchSkip
from media_platform.batches import Batches
from media_platform.catalogue import fingerprint
from media_platform.catalogue_schemas import (
    EpisodeCreate,
    EpisodeMappingSet,
    MappingSet,
    PartCreate,
    TitleCreate,
)
from media_platform.download_schemas import ResourceCreate, TransferAction
from media_platform.errors import AppError
from media_platform.jobs import Queue
from media_platform.migrate import migration_config
from media_platform.models import (
    BatchItem,
    CataloguePart,
    DownloadBatch,
    DownloadPlan,
    Job,
    JobAttempt,
    ReleaseCandidate,
    Transfer,
)
from media_platform.planning_schemas import PlanVersion, PolicyRules, PolicySet, ReleaseInput
from media_platform.schemas import JobCreate
from media_platform.storage import DownloadError
from media_platform.telegram_worker import TelegramWorker
from media_platform.worker import Worker


async def queued(t, key="sequence", request=None):
    row, _ = await authorize(t, key, request)
    return await t.b.execute(row["id"], BatchExecute(version=row["version"]), t.s.current)


def transfers(row):
    return [i["transfer"] for i in row["items"] if not i["skipped"]]


async def test_chat_waiting_summary_keeps_long_part_names_bounded(batch, db, client, tmp_path, bot):
    t = batch
    long_name = "🎬" * 200
    async with db.sessions.begin() as session:
        await session.execute(update(CataloguePart).values(name=long_name))
    row = await queued(t)
    second = transfers(row)[1]
    configure(t.settings, tmp_path, bot)
    worker = TelegramWorker(db, t.settings)
    await worker.connect()
    await pair(client, t.s.headers, t.s.profile, worker, bot)
    for number, chat_command in enumerate(("/downloads", f"/status {second.id}"), 2):
        before = len(bot.sends)
        bot.updates = [message(number, chat_command)]
        await worker.cycle()
        reply = [
            s["text"] for s in bot.sends[before:] if not s["text"].startswith("Media update:")
        ][-1]
        assert len(reply.encode("utf-16-le")) // 2 < 4096
        if chat_command == "/downloads":
            assert "Waiting for episode 1." in reply and long_name not in reply
        else:
            assert f"Waiting for Season 1 / {long_name} / episode 1." in reply


async def test_multi_worker_order_beats_job_priority_and_progress_is_durable(batch, db):
    t = batch
    row = await queued(t)
    first, second = transfers(row)
    assert row["sequence"]["next_episode_id"] == t.s.episode.id
    assert second.waiting_for_episode_id == t.s.episode.id
    async with db.sessions.begin() as session:
        await session.execute(update(Job).where(Job.id == second.job_id).values(priority=100))
    queue = Queue(db, t.settings)
    claims = await asyncio.gather(*(queue.claim(uuid.uuid4()) for _ in range(6)))
    assert [c.id for c in claims if c] == [first.job_id]
    assert await Queue(db, t.settings).claim(uuid.uuid4()) is None
    async with db.sessions() as session:
        assert (await session.get(Job, second.job_id)).attempts == 0
        assert await session.scalar(select(func.count()).select_from(JobAttempt)) == 1
    await queue.enqueue(JobCreate(), "sequence-maintenance", "ping", None)
    maintenance = await queue.claim(uuid.uuid4())
    assert maintenance.kind == "maintenance.ping"
    await Worker(db, t.settings).execute(maintenance)
    await Worker(db, t.settings).execute(next(c for c in claims if c))
    next_claim = await Queue(db, t.settings).claim(uuid.uuid4())
    assert next_claim.id == second.job_id
    await Worker(db, t.settings).execute(next_claim)
    async with db.sessions() as session:
        value = await t.b.view(session, await session.get(DownloadBatch, row["id"]))
        assert value["sequence"]["completed"] == 2 and value["sequence"]["next_episode_id"] is None


@pytest.mark.parametrize("stop", ["pause", "cancel", "failure", "retry", "schedule"])
async def test_predecessor_blocks_later_episodes_without_attempts(batch, db, stop):
    t = batch
    row = await queued(t)
    first, second = transfers(row)
    queue = Queue(db, t.settings)
    claim = await queue.claim(uuid.uuid4())
    if stop in {"pause", "cancel"}:
        await t.b.downloads.action(first.id, TransferAction(version=1, action=stop), t.s.current)
    elif stop == "schedule":
        await queue.finish(claim, result={"state": "deferred"})
    else:
        await t.b.downloads.failed(
            first.id, claim, DownloadError("original_fixture_failure", stop == "retry")
        )
        await queue.finish(claim, error="original_fixture_failure", retryable=stop == "retry")
    assert await Queue(db, t.settings).claim(uuid.uuid4()) is None
    async with db.sessions() as session:
        assert (await session.get(Job, second.job_id)).attempts == 0
        assert (
            await t.b.downloads.view(session, await session.get(Transfer, second.id))
        ).waiting_for_episode_id == t.s.episode.id


async def test_skip_is_explicit_versioned_and_never_cancels_shared_work(batch, db, client):
    t = batch
    row = await queued(t)
    first, second = transfers(row)
    path = f"/api/v1/batches/{row['id']}/skip"
    body = {"episode_id": str(t.s.episode.id), "version": row["version"], "confirm": True}
    assert (
        await client.post(path, headers=t.s.headers, json={**body, "confirm": False})
    ).status_code == 422
    assert (await client.post(path, headers=t.s.headers, json=body)).json()["error"][
        "code"
    ] == "stop_download_before_skipping"
    await t.b.downloads.action(first.id, TransferAction(version=1, action="pause"), t.s.current)
    response = await client.post(path, headers=t.s.headers, json=body)
    assert response.status_code == 200, response.text
    assert response.json()["sequence"]["skipped"] == 1
    assert (await client.post(path, headers=t.s.headers, json=body)).status_code == 409
    claim = await Queue(db, t.settings).claim(uuid.uuid4())
    assert claim.id == second.job_id
    async with db.sessions() as session:
        assert (await session.get(Transfer, first.id)).state == "paused"


async def test_physical_series_lock_outlives_cancelled_job_receipt(batch, db):
    t = batch
    row = await queued(t)
    first, second = transfers(row)
    queue = Queue(db, t.settings)
    claim = await queue.claim(uuid.uuid4())
    entered = asyncio.Event()

    async def next_slot(next_claim):
        async with t.b.downloads.transfer_slot(second.id, next_claim):
            entered.set()

    async with t.b.downloads.transfer_slot(first.id, claim):
        await t.b.downloads.action(
            first.id, TransferAction(version=1, action="cancel"), t.s.current
        )
        await t.b.skip(
            row["id"],
            BatchSkip(version=row["version"], episode_id=t.s.episode.id, confirm=True),
            t.s.current,
        )
        next_claim = await queue.claim(uuid.uuid4())
        task = asyncio.create_task(next_slot(next_claim))
        try:
            with pytest.raises(TimeoutError):
                await asyncio.wait_for(entered.wait(), 0.4)
        except BaseException:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            raise
    await asyncio.wait_for(task, 3)
    assert entered.is_set()


async def test_overlap_and_disjoint_requests_share_order_not_duplicate_transfers(batch, db):
    t = batch
    later = t.request.model_copy(
        update={"scope": "episodes", "season": None, "episode_ids": [t.second.id]}
    )
    early = t.request.model_copy(
        update={"scope": "episodes", "season": None, "episode_ids": [t.s.episode.id]}
    )
    await queued(t, "later-first", later)
    await queued(t, "earlier-second", early)
    combined = await queued(t, "combined")
    assert await count(db, Transfer) == 2
    assert all(i["disposition"] == "already_requested" for i in combined["items"])
    claims = await asyncio.gather(*(Queue(db, t.settings).claim(uuid.uuid4()) for _ in range(4)))
    assert [c.id for c in claims if c] == [transfers(combined)[0].job_id]


async def test_skip_in_one_receipt_does_not_override_another(batch, db):
    t = batch
    first = await queued(t, "first")
    second = await queued(t, "second")
    transfer = transfers(first)[0]
    await t.b.downloads.action(transfer.id, TransferAction(version=1, action="pause"), t.s.current)
    await t.b.skip(
        first["id"],
        BatchSkip(version=first["version"], episode_id=t.s.episode.id, confirm=True),
        t.s.current,
    )
    assert await Queue(db, t.settings).claim(uuid.uuid4()) is None
    await t.b.skip(
        second["id"],
        BatchSkip(version=second["version"], episode_id=t.s.episode.id, confirm=True),
        t.s.current,
    )
    assert (await Queue(db, t.settings).claim(uuid.uuid4())).id == transfers(first)[1].job_id


async def test_new_earlier_batch_cannot_reorder_running_later_episode(batch, db):
    t = batch
    later = t.request.model_copy(
        update={"scope": "episodes", "season": None, "episode_ids": [t.second.id]}
    )
    await queued(t, "later", later)
    running = await Queue(db, t.settings).claim(uuid.uuid4())
    row, _ = await authorize(t, "earlier")
    with pytest.raises(AppError) as error:
        await t.b.execute(row["id"], BatchExecute(version=row["version"]), t.s.current)
    assert error.value.code == "batch_running_order_conflict"
    assert await count(db, Transfer) == 1
    await Worker(db, t.settings).execute(running)
    result = await t.b.execute(row["id"], BatchExecute(version=row["version"]), t.s.current)
    assert result["sequence"]["completed"] == 1 and await count(db, Transfer) == 2


async def test_numeric_order_cours_gaps_and_explicit_preapproval_skip(batch, db):
    t = batch
    part = await t.s.cat.create_part(
        t.s.title.id, PartCreate(name="First cour", kind="cour", season=1, number=1), None
    )
    ten = await t.s.cat.create_episode(part.id, EpisodeCreate(number=10), None)
    two = await t.s.cat.create_episode(part.id, EpisodeCreate(number=2), None)
    row = await t.b.create(t.request, "with-gaps", t.s.current)
    assert [i["episode_id"] for i in row["items"]] == [two.id, ten.id, t.s.episode.id, t.second.id]
    assert row["sequence"]["gaps"] == [two.id, ten.id]
    with pytest.raises(AppError) as error:
        await t.b.challenge(row["id"], PlanVersion(version=row["version"]), t.s.current)
    assert error.value.code == "batch_gaps_require_review"
    assert await count(db, Transfer) == 0
    accepted = await queued(
        t, "explicit-skips", t.request.model_copy(update={"skip_episode_ids": [two.id, ten.id]})
    )
    assert accepted["sequence"]["skipped"] == 2 and await count(db, Transfer) == 2
    assert accepted["sequence"]["next_episode_id"] == t.s.episode.id


async def test_changed_canonical_order_invalidates_unexecuted_review(batch, db):
    t = batch
    row, _ = await authorize(t)
    async with db.sessions.begin() as session:
        part = await session.get(CataloguePart, t.s.part.id)
        part.number += 1
    with pytest.raises(AppError) as error:
        await t.b.execute(row["id"], BatchExecute(version=row["version"]), t.s.current)
    assert error.value.code == "batch_stale" and await count(db, Transfer) == 0


async def test_accepted_order_survives_metadata_edits_and_conflicting_review_is_refused(batch, db):
    t = batch
    first = await queued(t)
    async with db.sessions.begin() as session:
        part = await session.get(CataloguePart, t.s.part.id)
        part.number += 1
    row, _ = await authorize(t, "conflict")
    with pytest.raises(AppError) as error:
        await t.b.execute(row["id"], BatchExecute(version=row["version"]), t.s.current)
    assert error.value.code == "batch_order_conflict"
    assert (await Queue(db, t.settings).claim(uuid.uuid4())).id == transfers(first)[0].job_id


async def test_job_success_alone_cannot_advance_sequence(batch, db):
    t = batch
    row = await queued(t)
    queue = Queue(db, t.settings)
    claim = await queue.claim(uuid.uuid4())
    await queue.finish(claim, result={"state": "not_an_import"})
    assert await queue.claim(uuid.uuid4()) is None
    async with db.sessions() as session:
        assert (await session.get(Transfer, transfers(row)[0].id)).state == "queued"


async def test_native_torrent_batch_uses_same_order_and_verified_import_barrier(torrent, app, db):
    t = torrent
    episode = await t.s.cat.create_episode(
        t.s.part.id, EpisodeCreate(number=2, absolute_number=14), None
    )
    await t.s.cat.set_episode_mapping(
        t.s.record.id,
        "bonus-a",
        EpisodeMappingSet(
            episode_id=episode.id, observation_revision=1, mapping_version=1, reason=REASON
        ),
        None,
    )
    candidate = await t.s.p.ingest_release(
        t.s.data.model_copy(update={"version": 0, "source_episode_id": "bonus-a"}), None
    )
    await t.service.add_resource(
        t.request.model_copy(
            update={"candidate_id": candidate.id, "candidate_version": candidate.version}
        ),
        None,
    )
    b = Batches(db, t.settings)
    request = BatchCreate(profile_id=t.s.profile, title_id=t.s.title.id, scope="season", season=1)
    row = await b.create(request, "native-sequence", t.s.current)
    challenge = await b.challenge(row["id"], PlanVersion(version=row["version"]), t.s.current)
    from media_platform.planning_schemas import ConfirmPlan

    row = await b.confirm(
        row["id"], ConfirmPlan(version=challenge["version"], token=challenge["token"]), t.s.current
    )
    row = await b.execute(row["id"], BatchExecute(version=row["version"]), t.s.current)
    first = await Queue(db, t.settings).claim(uuid.uuid4())
    assert first.id == t.transfer.job_id and await Queue(db, t.settings).claim(uuid.uuid4()) is None
    await Worker(db, t.settings).execute(first)
    second = await Queue(db, t.settings).claim(uuid.uuid4())
    assert second and second.id == transfers(row)[1].job_id
    await Worker(db, t.settings).execute(second)
    async with db.sessions() as session:
        final = await b.view(session, await session.get(DownloadBatch, row["id"]))
        assert final["sequence"]["completed"] == 2


async def test_restore_suspends_sequence_and_populated_downgrade_refused(batch, tmp_path):
    t = batch
    await queued(t)
    with pytest.raises(RuntimeError, match="Sequential download history"):
        await asyncio.to_thread(
            command.downgrade, migration_config(t.settings), "0012_chat_actions"
        )
    config = tmp_path / "config.toml"
    config.write_text("database_url = " + json.dumps(t.settings.database_url.get_secret_value()))
    config.chmod(0o600)
    parent = tmp_path / "backups"
    parent.mkdir(mode=0o700)
    bundle = create(t.settings, config, parent)["backup"]
    name = "sequence_restore_" + uuid.uuid4().hex
    pg(t.settings, "createdb", [name])
    target = t.settings.model_copy(
        update={
            "database_url": SecretStr(
                make_url(t.settings.database_url.get_secret_value())
                .set(database=name)
                .render_as_string(hide_password=False)
            )
        }
    )
    try:
        restore_database(Path(bundle), target)
        assert (
            sql(
                target,
                "SELECT count(*) FROM download_batches WHERE sequential AND sequence_suspended",
            )
            == "1"
        )
        assert sql(target, "SELECT count(*) FROM jobs WHERE state IN ('queued','running')") == "0"
        assert sql(target, "SELECT count(*) FROM batch_items WHERE position IS NOT NULL") == "2"
    finally:
        pg(t.settings, "dropdb", [name])


@pytest.mark.parametrize("separation", ["profile", "title"])
async def test_independent_series_use_other_download_slot(batch, db, client, separation):
    t = batch
    first = await queued(t)
    if separation == "profile":
        profile = uuid.UUID(
            (
                await client.post(
                    "/api/v1/profiles", headers=t.s.headers, json={"name": "Independent profile"}
                )
            ).json()["id"]
        )
        await t.s.p.set_policy(
            profile, "anime", PolicySet(rules=PolicyRules(audio_mode="any_voice")), t.s.current
        )
        request = t.request.model_copy(update={"profile_id": profile})
    else:
        title = await t.s.cat.create_title(
            TitleCreate(name="Another original series", kind="anime", format="series"), None
        )
        part = await t.s.cat.create_part(
            title.id, PartCreate(name="Season one", kind="season", season=1), None
        )
        episode = await t.s.cat.create_episode(part.id, EpisodeCreate(number=1), None)
        record = await t.s.cat.ingest(
            t.s.observation.model_copy(update={"source_id": "another-original-series"}), None
        )
        await t.s.cat.set_mapping(
            record.id,
            MappingSet(
                state="confirmed",
                title_id=title.id,
                part_id=part.id,
                observation_revision=1,
                reason=REASON,
            ),
            None,
        )
        await t.s.cat.set_episode_mapping(
            record.id,
            "release-13",
            EpisodeMappingSet(
                episode_id=episode.id, observation_revision=1, mapping_version=1, reason=REASON
            ),
            None,
        )
        async with db.sessions() as session:
            original = await session.get(ReleaseCandidate, t.candidates[t.s.episode.id])
        candidate = await t.s.p.ingest_release(
            ReleaseInput.model_validate(original.payload).model_copy(
                update={"record_id": record.id, "version": 0}
            ),
            None,
        )
        await t.b.downloads.add_resource(
            ResourceCreate(
                candidate_id=candidate.id,
                candidate_version=candidate.version,
                url=SecretStr(t.server.origin + "/fixture"),
                expires_at=datetime.now(UTC) + timedelta(hours=1),
            ),
            None,
        )
        request = t.request.model_copy(update={"title_id": title.id})
    independent = await queued(t, "independent", request)
    claims = await asyncio.gather(*(Queue(db, t.settings).claim(uuid.uuid4()) for _ in range(5)))
    assert {c.id for c in claims if c} == {
        transfers(first)[0].job_id,
        transfers(independent)[0].job_id,
    }


async def test_accepted_sequence_outlives_review_ttl(batch, db):
    t = batch
    row = await queued(t)
    async with db.sessions.begin() as session:
        await session.execute(
            update(DownloadPlan).values(expires_at=datetime.now(UTC) - timedelta(minutes=1))
        )
        await session.execute(
            update(DownloadBatch).values(expires_at=datetime.now(UTC) - timedelta(minutes=1))
        )
    for _ in range(2):
        await Worker(db, t.settings).run(once=True)
    async with db.sessions() as session:
        result = await t.b.view(session, await session.get(DownloadBatch, row["id"]))
        assert result["sequence"]["completed"] == 2


async def test_schema_twelve_receipt_upgrade_preserves_work_and_idempotency(batch, db):
    t = batch
    row = await queued(t)
    expected = {transfer.id for transfer in transfers(row)}
    # Construct the actual prior-schema receipt before downgrading the disposable DB.
    async with db.sessions.begin() as session:
        batch_row = await session.get(DownloadBatch, row["id"])
        batch_row.sequential = False
        request = dict(batch_row.request)
        request.pop("skip_episode_ids")
        batch_row.request, batch_row.request_fingerprint = request, fingerprint(request)
        await session.execute(
            update(BatchItem).values(position=None, order_key=None, order_label=None)
        )
    await asyncio.to_thread(command.downgrade, migration_config(t.settings), "0012_chat_actions")
    await asyncio.to_thread(command.upgrade, migration_config(t.settings), "head")
    await asyncio.to_thread(command.check, migration_config(t.settings))
    replay = await t.b.create(t.request, "sequence", t.s.current)
    assert replay["sequence"]["mode"] == "legacy"
    assert {transfer.id for transfer in transfers(replay)} == expected
    assert all(item["position"] is None for item in replay["items"])
