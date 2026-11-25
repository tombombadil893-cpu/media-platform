import asyncio
import hashlib
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from pydantic import SecretStr, ValidationError
from sqlalchemy import func, select, update
from test_api import account
from test_downloads import media as media
from test_downloads import server as server
from test_planning import REASON
from test_planning import setup as setup

from media_platform.batch_schemas import BatchCreate, BatchExecute
from media_platform.catalogue_schemas import EpisodeCreate, EpisodeMappingSet, PartCreate
from media_platform.download_schemas import ResourceCreate, TransferAction
from media_platform.errors import AppError
from media_platform.models import (
    DownloadBatch,
    DownloadPlan,
    HttpResource,
    LibraryAsset,
    ProfileMembership,
    Transfer,
)
from media_platform.planning_schemas import ConfirmPlan, PlanVersion, PolicyRules, PolicySet
from media_platform.storage import DownloadError
from media_platform.worker import Worker


@pytest.fixture
async def batch(setup, app, settings, tmp_path, server, media):
    s = setup
    settings.download_staging_dir, settings.download_library_dir = (
        tmp_path / "staging",
        tmp_path / "library",
    )
    settings.download_free_margin_bytes = 0
    settings.download_origins = [server.origin]
    settings.download_allow_loopback_http = True
    settings.worker_lease_seconds, settings.download_verify_timeout = 90, 30
    b = app.state.batches
    await b.downloads.init_storage()
    second = await s.cat.create_episode(
        s.part.id, EpisodeCreate(number=2, absolute_number=14), None
    )
    await s.cat.set_episode_mapping(
        s.record.id,
        "bonus-a",
        EpisodeMappingSet(
            episode_id=second.id,
            observation_revision=1,
            mapping_version=1,
            reason=REASON + "; explicit fixture numbering correction",
        ),
        None,
    )
    candidates, resources = {}, {}
    for episode, source in [(s.episode, "release-13"), (second, "bonus-a")]:
        data = s.data.model_copy(
            update={
                "version": 1 if episode == s.episode else 0,
                "source_episode_id": source,
                "observed_at": s.data.observed_at + timedelta(seconds=1),
                "content_sha256": hashlib.sha256(media).hexdigest(),
                "container": "mkv",
                "size_bytes": len(media),
                "audio": [s.data.audio[0].model_copy(update={"stream_index": 1})],
            }
        )
        candidate = await s.p.ingest_release(data, None)
        candidates[episode.id] = candidate.id
        resource = await b.downloads.add_resource(
            ResourceCreate(
                candidate_id=candidate.id,
                candidate_version=candidate.version,
                url=SecretStr(server.origin + "/fixture"),
                expires_at=datetime.now(UTC) + timedelta(hours=1),
            ),
            None,
        )
        resources[episode.id] = resource.id
    request = BatchCreate(profile_id=s.profile, title_id=s.title.id, scope="season", season=1)
    return SimpleNamespace(
        s=s,
        b=b,
        settings=settings,
        second=second,
        request=request,
        candidates=candidates,
        resources=resources,
        media=media,
        server=server,
    )


async def authorize(t, key="batch", request=None):
    row = await t.b.create(request or t.request, key, t.s.current)
    assert row["state"] == "proposed", row
    challenge = await t.b.challenge(row["id"], PlanVersion(version=row["version"]), t.s.current)
    confirmed = await t.b.confirm(
        row["id"], ConfirmPlan(version=challenge["version"], token=challenge["token"]), t.s.current
    )
    return confirmed, challenge


async def count(db, model):
    async with db.sessions() as session:
        return await session.scalar(select(func.count()).select_from(model))


async def test_batch_api_confirms_once_queues_atomically_and_shares_identical_media(
    batch, db, client
):
    t = batch
    response = await client.post(
        "/api/v1/batches",
        headers={**t.s.headers, "Idempotency-Key": "api-batch"},
        json=t.request.model_dump(mode="json"),
    )
    assert response.status_code == 201, response.text
    row = response.json()
    assert row["state"] == "proposed" and len(row["items"]) == 2
    assert await count(db, Transfer) == 0
    challenge = (
        await client.post(
            f"/api/v1/batches/{row['id']}/challenge",
            headers=t.s.headers,
            json={"version": row["version"]},
        )
    ).json()
    response = await client.post(
        f"/api/v1/batches/{row['id']}/confirm",
        headers=t.s.headers,
        json={"version": challenge["version"], "token": challenge["token"]},
    )
    assert response.status_code == 200, response.text
    confirmed = response.json()
    request = {"version": confirmed["version"]}
    response = await client.post(
        f"/api/v1/batches/{row['id']}/execute", headers=t.s.headers, json=request
    )
    assert response.status_code == 200, response.text
    assert all(item["disposition"] == "queued" for item in response.json()["items"])
    repeated = await client.post(
        f"/api/v1/batches/{row['id']}/execute", headers=t.s.headers, json=request
    )
    assert repeated.status_code == 200 and await count(db, Transfer) == 2
    for _ in range(2):
        await Worker(db, t.settings).run(once=True)
    async with db.sessions() as session:
        rows = (await session.scalars(select(Transfer))).all()
        assert all(r.state == "completed" for r in rows)
        assert len({r.asset_id for r in rows}) == 1
    assert await count(db, LibraryAsset) == 1 and len(t.server.requests) == 1


async def test_overlapping_batches_serialize_and_reuse_transfers(batch, db):
    t = batch
    first, _ = await authorize(t, "first")
    second, _ = await authorize(t, "second")
    results = await asyncio.gather(
        *[
            t.b.execute(row["id"], BatchExecute(version=row["version"]), t.s.current)
            for row in (first, second)
        ]
    )
    assert await count(db, Transfer) == 2
    assert {item["transfer"].id for item in results[0]["items"]} == {
        item["transfer"].id for item in results[1]["items"]
    }
    assert sorted(r["items"][0]["disposition"] for r in results) == ["already_requested", "queued"]
    with pytest.raises(AppError, match="refresh"):
        await t.b.cancel(results[0]["id"], PlanVersion(version=results[0]["version"]), t.s.current)


async def test_batch_missing_resource_rolls_back_all_queue_creation(batch, db):
    t = batch
    row, _ = await authorize(t)
    async with db.sessions.begin() as session:
        resource = await session.get(HttpResource, t.resources[t.second.id])
        resource.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    with pytest.raises(DownloadError, match="batch_resource_required"):
        await t.b.execute(row["id"], BatchExecute(version=row["version"]), t.s.current)
    assert await count(db, Transfer) == 0
    async with db.sessions() as session:
        assert (await session.get(DownloadBatch, row["id"])).state == "authorized"
        assert all(
            p.state == "authorized" for p in (await session.scalars(select(DownloadPlan))).all()
        )


@pytest.mark.parametrize("mode", ["assisted", "manual", "automatic"])
async def test_batch_modes_obey_selection_and_automatic_policy(batch, mode):
    t = batch
    request = t.request.model_copy(
        update={"mode": mode, "candidates": t.candidates if mode == "manual" else {}}
    )
    row = await t.b.create(request, mode, t.s.current)
    assert row["state"] == ("blocked" if mode == "automatic" else "proposed")
    if mode == "automatic":
        await t.s.p.set_policy(
            t.s.profile,
            "anime",
            PolicySet(rules=PolicyRules(audio_mode="any_voice", automatic_enabled=True)),
            t.s.current,
        )
        row = await t.b.create(request, "automatic-enabled", t.s.current)
        assert row["state"] == "authorized"
    if mode == "manual":
        with pytest.raises(AppError) as error:
            await t.b.create(
                request.model_copy(update={"candidates": {}}), "missing-candidates", t.s.current
            )
        assert error.value.code == "batch_exact_candidates_required"


async def test_batch_token_single_use_expiry_and_stale_policy(batch, db):
    t = batch
    row, challenge = await authorize(t)
    with pytest.raises(AppError):
        await t.b.confirm(
            row["id"],
            ConfirmPlan(version=challenge["version"], token=challenge["token"]),
            t.s.current,
        )
    await t.s.p.set_policy(
        t.s.profile,
        "anime",
        PolicySet(rules=PolicyRules(audio_mode="any_voice", max_size_bytes=100)),
        t.s.current,
    )
    with pytest.raises(AppError) as error:
        await t.b.execute(row["id"], BatchExecute(version=row["version"]), t.s.current)
    assert error.value.code == "batch_stale" and await count(db, Transfer) == 0
    async with db.sessions() as session:
        stored = await session.get(DownloadBatch, row["id"])
        assert stored.state == "stale" and stored.token_hash is None


async def test_expired_batch_confirmation_is_rejected(batch, db):
    t = batch
    row = await t.b.create(t.request, "expired", t.s.current)
    challenge = await t.b.challenge(row["id"], PlanVersion(version=row["version"]), t.s.current)
    async with db.sessions.begin() as session:
        await session.execute(
            update(DownloadBatch)
            .where(DownloadBatch.id == row["id"])
            .values(token_expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
    with pytest.raises(AppError) as error:
        await t.b.confirm(
            row["id"],
            ConfirmPlan(version=challenge["version"], token=challenge["token"]),
            t.s.current,
        )
    assert error.value.code == "invalid_confirmation"


async def test_season_snapshot_covers_both_cours_excludes_specials_and_stays_fixed(batch):
    t = batch
    first_cour = await t.s.cat.create_part(
        t.s.title.id, PartCreate(name="First cour", kind="cour", season=1, number=1), None
    )
    earlier = await t.s.cat.create_episode(first_cour.id, EpisodeCreate(number=1), None)
    special = await t.s.cat.create_part(
        t.s.title.id, PartCreate(name="Special", kind="special", season=0, number=1), None
    )
    special_ep = await t.s.cat.create_episode(special.id, EpisodeCreate(number=1), None)
    row = await t.b.create(t.request, "snapshot", t.s.current)
    ids = {i["episode_id"] for i in row["items"]}
    assert ids == {earlier.id, t.s.episode.id, t.second.id} and special_ep.id not in ids
    assert (
        next(i for i in row["items"] if i["episode_id"] == earlier.id)["disposition"] == "blocked"
    )
    await t.s.cat.create_episode(t.s.part.id, EpisodeCreate(number=3), None)
    repeated = await t.b.create(t.request, "snapshot", t.s.current)
    assert {i["episode_id"] for i in repeated["items"]} == ids
    with pytest.raises(AppError) as error:
        await t.b.create(
            t.request.model_copy(update={"scope": "title", "season": None}), "snapshot", t.s.current
        )
    assert error.value.code == "idempotency_conflict"


async def test_cancelled_download_is_not_recreated_by_later_batch(batch, db):
    t = batch
    row, _ = await authorize(t)
    executed = await t.b.execute(row["id"], BatchExecute(version=row["version"]), t.s.current)
    for item in executed["items"]:
        transfer = item["transfer"]
        await t.b.downloads.action(
            transfer.id, TransferAction(version=transfer.version, action="cancel"), t.s.current
        )
    later = await t.b.create(t.request, "later", t.s.current)
    assert all(i["disposition"] == "already_requested" for i in later["items"])
    assert await count(db, Transfer) == 2


async def test_batch_private_reads_and_owner_only_writes(batch, app, db, client):
    t = batch
    row = await t.b.create(t.request, "privacy", t.s.current)
    user, headers = await account(app, client, "batchreader", "admin")
    path = f"/api/v1/batches/{row['id']}"
    assert (await client.get(path, headers=headers)).status_code == 404
    async with db.sessions.begin() as session:
        session.add(ProfileMembership(profile_id=t.s.profile, user_id=user.id))
    assert (await client.get(path, headers=headers)).status_code == 200
    assert (
        await client.post(path + "/challenge", headers=headers, json={"version": row["version"]})
    ).status_code == 404


@pytest.mark.parametrize(
    "extra",
    [
        {"scope": "episodes", "episode_ids": []},
        {"season": None},
        {"scope": "title", "season": 1},
        {"scope": "episodes", "season": None, "episode_ids": [str(uuid.UUID(int=1))] * 2},
    ],
)
def test_batch_scope_validation(extra):
    with pytest.raises(ValidationError):
        BatchCreate.model_validate(
            {
                "profile_id": uuid.uuid4(),
                "title_id": uuid.uuid4(),
                "scope": "season",
                "season": 1,
                **extra,
            }
        )
