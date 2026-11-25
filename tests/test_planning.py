import asyncio
import json
import subprocess
import sys
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select, update
from test_api import PASSWORD, account

from media_platform.catalogue_schemas import (
    EpisodeCreate,
    EpisodeMappingSet,
    MappingSet,
    ObservationInput,
    PartCreate,
    TitleCreate,
)
from media_platform.errors import AppError
from media_platform.models import AuthSession, DownloadPlan, Job, Profile, ProfileMembership
from media_platform.planning_schemas import (
    AudioTrack,
    ConfirmPlan,
    DubAliasSet,
    GroupCreate,
    GroupStatus,
    PlanCreate,
    PlanVersion,
    PlanView,
    PolicyRules,
    PolicySet,
    ReleaseInput,
    SourcePermissionSet,
    SubtitleTrack,
)
from media_platform.policy import evaluate

PREFIX = "/api/v1/planning"
REASON = "Original synthetic fixture; no external acquisition"


def release(record_id=None, **changes):
    now = datetime.now(UTC)
    values = dict(
        record_id=record_id or uuid.uuid4(),
        source_episode_id="release-13",
        release_id="fixture-1080",
        observation_revision=1,
        mapping_version=1,
        episode_mapping_version=1,
        observed_at=now,
        valid_until=now + timedelta(hours=1),
        availability="available",
        protocol="http",
        size_bytes=1000000,
        resolution=1080,
        video_codec="h264",
        hdr="sdr",
        quality_evidence="human_verified",
        audio=[
            AudioTrack(
                track_id="ru-audio",
                language="rus",
                language_evidence="human_verified",
                kind="multi_voice",
                kind_evidence="human_verified",
                group_label="Fixture Voices",
                group_evidence="human_verified",
                codec="aac",
                codec_evidence="file_probe",
            )
        ],
    )
    values.update(changes)
    return ReleaseInput(**values)


@pytest.fixture
async def setup(app, client, db):
    user, headers = await account(app, client, "planowner", "member")
    current = await app.state.security.authenticate(headers["Authorization"][7:])
    response = await client.post(
        "/api/v1/profiles", headers=headers, json={"name": "Planning fixture"}
    )
    assert response.status_code == 201, response.text
    profile_id = uuid.UUID(response.json()["id"])
    planning = app.state.planning
    cat = planning.catalogue
    title = await cat.create_title(
        TitleCreate(name="Original planning story", kind="anime", format="series"), None
    )
    part = await cat.create_part(
        title.id, PartCreate(name="Second cour", kind="cour", season=1, number=2), None
    )
    episode = await cat.create_episode(part.id, EpisodeCreate(number=1, absolute_number=13), None)
    observation = ObservationInput.model_validate_json(
        (Path(__file__).parent / "fixtures/catalogue/observation.json").read_text()
    )
    record = await cat.ingest(observation, None)
    await cat.set_mapping(
        record.id,
        MappingSet(
            state="confirmed",
            title_id=title.id,
            part_id=part.id,
            observation_revision=1,
            version=0,
            reason=REASON,
        ),
        None,
    )
    await cat.set_episode_mapping(
        record.id,
        "release-13",
        EpisodeMappingSet(
            episode_id=episode.id, observation_revision=1, mapping_version=1, reason=REASON
        ),
        None,
    )
    group = await planning.create_group(GroupCreate(name="Original Fixture Voices"), None)
    await planning.set_alias(
        DubAliasSet(
            provider=record.provider, label="Fixture Voices", group_id=group.id, reason=REASON
        ),
        None,
    )
    await planning.set_source(
        record.provider, SourcePermissionSet(allow_http=True, reason=REASON), None
    )
    data = release(record.id)
    candidate = await planning.ingest_release(data, None)
    return SimpleNamespace(
        p=planning,
        cat=cat,
        current=current,
        headers=headers,
        user=user,
        profile=profile_id,
        title=title,
        part=part,
        episode=episode,
        observation=observation,
        record=record,
        group=group,
        data=data,
        candidate=candidate,
    )


def request(s, mode="assisted", candidate=None):
    return PlanCreate(
        profile_id=s.profile, episode_id=s.episode.id, mode=mode, candidate_id=candidate
    )


async def proposed(s, key="plan"):
    return await s.p.create_plan(request(s), key, s.current)


async def challenged(s, key="plan"):
    plan = await proposed(s, key)
    challenge = await s.p.challenge(plan.id, PlanVersion(version=plan.version), s.current)
    return plan, challenge


@pytest.mark.parametrize("evidence", ["unknown", "release_label", "stream_tag", "file_probe"])
def test_language_and_voice_need_real_evidence(evidence):
    data = release()
    data.audio[0].language_evidence = evidence
    data.subtitles = [
        SubtitleTrack(track_id="ru-sub", language="ru", language_evidence="human_verified")
    ]
    result = evaluate(PolicyRules(audio_mode="any_voice"), data, "fixture", "ru", None, {}, [])
    assert not result.eligible and "audio_not_satisfied" in result.reasons
    data.audio[0].language_evidence = "human_verified"
    data.audio[0].kind_evidence = evidence
    assert not evaluate(
        PolicyRules(audio_mode="any_voice"), data, "fixture", "ru", None, {}, []
    ).eligible


def test_subtitles_and_multiple_tracks_cannot_be_combined_into_voice():
    data = release()
    data.audio[0].kind = "original"
    data.audio.append(
        data.audio[0].model_copy(update={"track_id": "ja-dub", "language": "ja", "kind": "dub"})
    )
    data.subtitles = [
        SubtitleTrack(track_id="ru-sub", language="ru", language_evidence="human_verified")
    ]
    result = evaluate(PolicyRules(audio_mode="any_voice"), data, "fixture", "ru", "ru", {}, [])
    assert not result.eligible
    assert evaluate(
        PolicyRules(audio_mode="original_audio"), data, "fixture", "ru", None, {}, []
    ).eligible
    data.audio = []
    assert not evaluate(
        PolicyRules(audio_mode="any_audio"), data, "fixture", "ru", None, {}, []
    ).eligible


@pytest.mark.parametrize(
    "changes,reason",
    [
        ({"availability": "announced"}, "release_not_available"),
        ({"availability": "withdrawn"}, "release_not_available"),
        ({"size_bytes": None}, "size_unknown"),
        ({"size_bytes": 20000000000}, "size_limit"),
        ({"quality_evidence": "stream_tag"}, "quality_unverified"),
        ({"resolution": 720}, "resolution_not_allowed"),
        ({"video_codec": None}, "video_codec_unknown"),
        ({"hdr": "hdr"}, "hdr_not_allowed"),
        ({"protocol": "torrent", "requires_seeding": True}, "seeding_required"),
    ],
)
def test_quality_and_availability_are_hard_requirements(changes, reason):
    result = evaluate(
        PolicyRules(audio_mode="any_voice"), release(**changes), "fixture", "ru", None, {}, []
    )
    assert not result.eligible and reason in result.reasons


def test_required_subtitles_and_original_english():
    data = release()
    data.audio[0].language, data.audio[0].kind = "eng", "original"
    rules = PolicyRules(audio_mode="original_audio", subtitle_requirement="required")
    assert not evaluate(rules, data, "fixture", "en", "ru", {}, []).eligible
    data.subtitles = [
        SubtitleTrack(track_id="ru-sub", language="ru", language_evidence="human_verified")
    ]
    assert evaluate(rules, data, "fixture", "en", "ru", {}, []).eligible


def test_preferred_group_requires_verified_track_alias_and_active_group():
    group = uuid.uuid4()
    rules = PolicyRules(audio_mode="preferred_only", preferred_group_id=group)
    data = release()
    groups = {"ru-audio": {"group_id": str(group), "active": True}}
    assert evaluate(rules, data, "fixture", "ru", None, groups, []).eligible
    data.audio[0].group_evidence = "file_probe"
    assert not evaluate(rules, data, "fixture", "ru", None, groups, []).eligible
    data.audio[0].group_evidence = "human_verified"
    assert not evaluate(rules, data, "fixture", "ru", None, {}, []).eligible
    groups["ru-audio"]["active"] = False
    assert not evaluate(rules, data, "fixture", "ru", None, groups, []).eligible


async def test_expired_candidate_and_other_episode_are_never_selected(setup):
    s = setup
    now = datetime.now(UTC)
    expired = await s.p.ingest_release(
        release(
            s.record.id,
            release_id="expired",
            observed_at=now - timedelta(hours=2),
            valid_until=now - timedelta(hours=1),
        ),
        None,
    )
    plan = await s.p.create_plan(request(s, "manual", expired.id), "expired", s.current)
    assert (
        plan.state == "blocked" and "candidate_expired" in plan.snapshot["candidates"][0]["reasons"]
    )
    other = await s.cat.create_episode(s.part.id, EpisodeCreate(number=2, absolute_number=14), None)
    data = request(s, "manual", s.candidate.id).model_copy(update={"episode_id": other.id})
    plan = await s.p.create_plan(data, "wrong-episode", s.current)
    assert (
        plan.state == "blocked" and "episode_mismatch" in plan.snapshot["candidates"][0]["reasons"]
    )


def test_contract_rejects_urls_duplicate_tracks_and_unbounded_validity():
    data = release().model_dump(mode="json")
    for change in (
        {"url": "https://example.invalid/secret"},
        {"release_id": "https://example.invalid/x"},
        {"valid_until": (datetime.now(UTC) + timedelta(days=2)).isoformat()},
        {"subtitles": [{"track_id": "ru-audio"}]},
    ):
        with pytest.raises(ValidationError):
            ReleaseInput.model_validate(data | change)
    with pytest.raises(ValidationError):
        PolicyRules(audio_mode="preferred_only")


async def test_modes_idempotency_ranking_and_no_transfer(setup, db):
    s = setup
    preview = await s.p.preview(s.profile, s.episode.id, s.current)
    assert preview["policy"]["audio_language"] == "ru"
    assert preview["candidates"][0]["eligible"]
    lower = await s.p.ingest_release(
        release(s.record.id, release_id="hevc", video_codec="hevc"), None
    )
    first, retry = await asyncio.gather(proposed(s), proposed(s))
    assert first.id == retry.id and first.candidate_id == s.candidate.id
    manual = await s.p.create_plan(request(s, "manual", lower.id), "manual", s.current)
    assert manual.state == "proposed" and manual.candidate_id == lower.id
    automatic = await s.p.create_plan(request(s, "automatic"), "auto-disabled", s.current)
    assert automatic.state == "blocked"
    await s.p.set_policy(
        s.profile,
        "anime",
        PolicySet(rules=PolicyRules(audio_mode="any_voice", automatic_enabled=True)),
        s.current,
    )
    automatic = await s.p.create_plan(request(s, "automatic"), "auto-enabled", s.current)
    assert automatic.state == "authorized" and automatic.authorized_at
    with pytest.raises(AppError):
        await s.p.create_plan(request(s, "manual", lower.id), "plan", s.current)
    async with db.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(Job)) == 0
    assert PlanView.model_validate(first).execution_status == "explicit_http_execution"


@pytest.mark.parametrize("mode", ["manual", "assisted", "automatic"])
async def test_preferred_dub_never_falls_back_in_any_mode(setup, mode):
    s = setup
    other = await s.p.create_group(GroupCreate(name="Different fixture studio"), None)
    await s.p.set_policy(
        s.profile,
        "anime",
        PolicySet(
            rules=PolicyRules(
                audio_mode="preferred_only", preferred_group_id=other.id, automatic_enabled=True
            )
        ),
        s.current,
    )
    plan = await s.p.create_plan(
        request(s, mode, s.candidate.id if mode == "manual" else None), mode, s.current
    )
    assert plan.state == "blocked" and plan.candidate_id is None
    assert "preferred_dub_unavailable" in plan.snapshot["candidates"][0]["reasons"]
    await s.p.set_alias(
        DubAliasSet(
            provider=s.record.provider,
            label="FIXTURE VOICES",
            group_id=other.id,
            version=1,
            reason=REASON,
        ),
        None,
    )
    plan = await s.p.create_plan(
        request(s, mode, s.candidate.id if mode == "manual" else None),
        mode + "-verified",
        s.current,
    )
    assert plan.state == ("authorized" if mode == "automatic" else "proposed")


async def test_confirmation_rotation_session_binding_and_concurrent_replay(setup, db, app, client):
    s = setup
    plan, old = await challenged(s)
    challenge = await s.p.challenge(plan.id, PlanVersion(version=old.version), s.current)
    async with db.sessions() as session:
        stored = await session.get(DownloadPlan, plan.id)
        assert stored.token_hash != challenge.token and len(stored.token_hash) == 64
    with pytest.raises(AppError):
        await s.p.confirm(
            plan.id, ConfirmPlan(version=challenge.version, token=old.token), s.current
        )
    login = await client.post(
        "/api/v1/auth/login", json={"username": "planowner", "password": PASSWORD}
    )
    second = await app.state.security.authenticate(login.json()["access_token"])
    data = ConfirmPlan(version=challenge.version, token=challenge.token)
    with pytest.raises(AppError):
        await s.p.confirm(plan.id, data, second)
    other, other_challenge = await challenged(s, "other")
    with pytest.raises(AppError):
        await s.p.confirm(
            other.id, ConfirmPlan(version=other_challenge.version, token=challenge.token), s.current
        )
    results = await asyncio.gather(
        s.p.confirm(plan.id, data, s.current),
        s.p.confirm(plan.id, data, s.current),
        return_exceptions=True,
    )
    assert sum(isinstance(r, DownloadPlan) for r in results) == 1
    assert sum(isinstance(r, AppError) for r in results) == 1
    async with db.sessions() as session:
        stored = await session.get(DownloadPlan, plan.id)
        assert (
            stored.state == "authorized"
            and stored.token_hash is None
            and stored.token_session_id is None
        )


@pytest.mark.parametrize(
    "change",
    ["policy", "profile", "source", "alias", "group", "candidate", "observation", "mapping"],
)
async def test_confirmation_rejects_changed_dependencies_and_commits_stale_state(setup, db, change):
    s = setup
    plan, challenge = await challenged(s)
    if change == "policy":
        await s.p.set_policy(
            s.profile,
            "anime",
            PolicySet(rules=PolicyRules(audio_mode="any_voice", resolutions=[720])),
            s.current,
        )
    elif change == "profile":
        async with db.sessions.begin() as session:
            await session.execute(
                update(Profile)
                .where(Profile.id == s.profile)
                .values(version=2, anime_audio_language="ja")
            )
    elif change == "source":
        await s.p.set_source(s.record.provider, SourcePermissionSet(version=1, reason=REASON), None)
    elif change == "alias":
        await s.p.set_alias(
            DubAliasSet(
                provider=s.record.provider,
                label="Fixture Voices",
                group_id=s.group.id,
                version=1,
                reason=REASON,
            ),
            None,
        )
    elif change == "group":
        await s.p.group_status(s.group.id, GroupStatus(active=False, version=1), None)
    elif change == "candidate":
        await s.p.ingest_release(
            s.data.model_copy(
                update={
                    "version": 1,
                    "availability": "withdrawn",
                    "observed_at": s.data.observed_at + timedelta(seconds=1),
                }
            ),
            None,
        )
    elif change == "observation":
        await s.cat.ingest(
            s.observation.model_copy(
                update={
                    "observed_at": s.observation.observed_at + timedelta(seconds=1),
                    "year": 2024,
                }
            ),
            None,
        )
    else:
        await s.cat.set_episode_mapping(
            s.record.id,
            "release-13",
            EpisodeMappingSet(
                episode_id=s.episode.id,
                observation_revision=1,
                mapping_version=1,
                version=1,
                reason=REASON,
            ),
            None,
        )
    with pytest.raises(AppError) as error:
        await s.p.confirm(
            plan.id, ConfirmPlan(version=challenge.version, token=challenge.token), s.current
        )
    assert error.value.code == "plan_stale"
    async with db.sessions() as session:
        stored = await session.get(DownloadPlan, plan.id)
        assert stored.state == "stale" and stored.token_hash is None


async def test_expiry_cancel_and_revoked_session(setup, db):
    s = setup
    plan, challenge = await challenged(s)
    async with db.sessions.begin() as session:
        await session.execute(
            update(DownloadPlan)
            .where(DownloadPlan.id == plan.id)
            .values(token_expires_at=func.clock_timestamp() - timedelta(seconds=1))
        )
    with pytest.raises(AppError) as error:
        await s.p.confirm(
            plan.id, ConfirmPlan(version=challenge.version, token=challenge.token), s.current
        )
    assert error.value.code == "invalid_confirmation"
    async with db.sessions.begin() as session:
        await session.execute(
            update(DownloadPlan)
            .where(DownloadPlan.id == plan.id)
            .values(expires_at=func.clock_timestamp() - timedelta(seconds=1))
        )
    with pytest.raises(AppError) as error:
        await s.p.challenge(plan.id, PlanVersion(version=challenge.version), s.current)
    assert error.value.code == "plan_expired"
    another, challenge = await challenged(s, "cancel")
    cancelled = await s.p.cancel(another.id, PlanVersion(version=challenge.version), s.current)
    assert cancelled.state == "cancelled" and cancelled.token_hash is None
    async with db.sessions.begin() as session:
        await session.execute(
            update(AuthSession)
            .where(AuthSession.id == s.current.session_id)
            .values(revoked_at=func.clock_timestamp())
        )
    with pytest.raises(AppError) as error:
        await proposed(s, "revoked")
    assert error.value.status == 401


async def test_candidate_mapping_versions_default_deny_and_seeding(setup):
    s = setup
    assert (await s.p.ingest_release(s.data, None)).id == s.candidate.id
    with pytest.raises(AppError):
        await s.p.ingest_release(s.data.model_copy(update={"mapping_version": 2}), None)
    with pytest.raises(AppError):
        await s.p.ingest_release(s.data.model_copy(update={"availability": "withdrawn"}), None)
    await s.p.set_source(s.record.provider, SourcePermissionSet(version=1, reason=REASON), None)
    assert (await proposed(s)).state == "blocked"
    await s.p.set_source(
        s.record.provider,
        SourcePermissionSet(version=2, allow_torrent=True, requires_seeding=True, reason=REASON),
        None,
    )
    await s.p.set_policy(
        s.profile,
        "anime",
        PolicySet(rules=PolicyRules(audio_mode="any_voice", protocols=["torrent"])),
        s.current,
    )
    torrent = await s.p.ingest_release(
        release(s.record.id, release_id="torrent", protocol="torrent"), None
    )
    plan = await s.p.create_plan(request(s, "manual", torrent.id), "torrent", s.current)
    assert (
        plan.state == "blocked" and "seeding_required" in plan.snapshot["candidates"][0]["reasons"]
    )


async def test_api_privacy_title_override_and_safe_confirmation_response(
    setup, app, client, db, tmp_path
):
    s = setup
    admin, admin_headers = await account(app, client, "planningadmin", "admin")
    profile_path = f"{PREFIX}/profiles/{s.profile}"
    preview_path = profile_path + f"/episodes/{s.episode.id}/preview"
    assert (await client.get(preview_path)).status_code == 401
    assert (await client.get(preview_path, headers=admin_headers)).status_code == 404
    assert (
        await client.put(
            PREFIX + "/sources/fixture-release", headers=s.headers, json={"reason": REASON}
        )
    ).status_code == 403
    async with db.sessions.begin() as session:
        session.add(ProfileMembership(profile_id=s.profile, user_id=admin.id))
    assert (await client.get(preview_path, headers=admin_headers)).status_code == 200
    policy = {"rules": {"audio_mode": "any_voice", "resolutions": [720]}}
    assert (
        await client.put(profile_path + "/policies/anime", headers=admin_headers, json=policy)
    ).status_code == 404
    assert (
        await client.put(profile_path + "/policies/anime", headers=s.headers, json=policy)
    ).status_code == 200
    assert (
        await client.put(profile_path + "/policies/anime", headers=s.headers, json=policy)
    ).status_code == 409
    title_path = profile_path + "/policies/title:" + str(s.title.id)
    assert (
        await client.put(title_path, headers=s.headers, json={"rules": {"audio_mode": "any_voice"}})
    ).status_code == 200
    assert (
        (await client.get(title_path, headers=s.headers))
        .json()["effective"]["scope"]
        .startswith("title:")
    )
    body = request(s).model_dump(mode="json")
    response = await client.post(
        PREFIX + "/plans", headers=s.headers | {"Idempotency-Key": "api"}, json=body
    )
    assert response.status_code == 201, response.text
    plan = response.json()
    path = PREFIX + "/plans/" + plan["id"]
    response = await client.post(
        path + "/challenge", headers=s.headers, json={"version": plan["version"]}
    )
    assert response.status_code == 200, response.text
    challenge = response.json()
    assert (
        await client.post(
            path + "/confirm",
            headers=admin_headers,
            json={"version": challenge["version"], "token": challenge["token"]},
        )
    ).status_code == 404
    response = await client.post(
        path + "/confirm",
        headers=s.headers,
        json={"version": challenge["version"], "token": challenge["token"]},
    )
    assert response.status_code == 200, response.text
    assert (
        response.json()["state"] == "authorized"
        and response.json()["execution_status"] == "explicit_http_execution"
    )
    for result in (response, await client.get(path, headers=s.headers)):
        assert challenge["token"] not in result.text and "token_hash" not in result.text
    # Exercise packaged CLI contracts without loading fixtures into the installed household DB.
    candidate_file = tmp_path / "release.json"
    candidate_file.write_text(s.data.model_dump_json())
    for args in (
        ("planning-import-release", str(candidate_file)),
        ("planning-inspect", plan["id"]),
    ):
        process = await asyncio.to_thread(
            subprocess.run,
            [str(Path(sys.executable).with_name("media-platform")), *args],
            capture_output=True,
            text=True,
        )
        assert process.returncode == 0, process.stderr
        assert "token_hash" not in process.stdout and challenge["token"] not in process.stdout
        json.loads(process.stdout)
