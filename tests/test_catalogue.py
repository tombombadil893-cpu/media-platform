import asyncio
from datetime import timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select

from media_platform.catalogue import Catalogue, normalize_title
from media_platform.catalogue_schemas import (
    AliasInput,
    EpisodeCreate,
    EpisodeMappingSet,
    ExternalRef,
    IdentitySet,
    MappingSet,
    ObservationInput,
    PartCreate,
    SourceEpisode,
    SynopsisInput,
    SynopsisReview,
    TitleCreate,
)
from media_platform.db import Database
from media_platform.errors import AppError
from media_platform.models import CatalogueTitle, SourceObservation, SynopsisCandidate

FIXTURES = Path(__file__).parent / "fixtures/catalogue"


@pytest.fixture
def catalogue(db):
    return Catalogue(db)


@pytest.fixture
def observation():
    return ObservationInput.model_validate_json((FIXTURES / "observation.json").read_text())


@pytest.fixture
async def title(catalogue):
    return await catalogue.create_title(
        TitleCreate.model_validate_json((FIXTURES / "title.json").read_text()), None
    )


async def confirm(catalogue, record, title, part=None, version=0):
    return await catalogue.set_mapping(
        record.id,
        MappingSet(
            state="confirmed",
            title_id=title.id,
            part_id=part.id if part else None,
            version=version,
            observation_revision=record.revision,
            reason="Manually checked original fixture identity",
        ),
        None,
    )


async def candidates(db, record_id):
    async with db.sessions() as session:
        return (
            await session.scalars(
                select(SynopsisCandidate)
                .where(SynopsisCandidate.record_id == record_id)
                .order_by(SynopsisCandidate.id)
            )
        ).all()


@pytest.mark.parametrize(
    "query",
    [
        "Lanterns of the Quiet Sea",
        "静かな海の灯",
        "Shizuka na Umi no Akari",
        "ОГНИ ТИХОГО МОРЯ",
        "Ｌａｎｔｅｒｎｓ of the Quiet Sea",
    ],
)
async def test_multilingual_aliases_are_one_canonical_title(catalogue, title, query):
    result = await catalogue.search(query)
    assert result["automatic_match"] is False
    assert result["candidates"][0].title.id == title.id
    assert "exact_alias" in result["candidates"][0].reasons


def test_normalization_preserves_identity_tokens():
    assert normalize_title("Sea: Season 2") != normalize_title("Sea Season 1")
    assert normalize_title("が") != normalize_title("か")
    assert normalize_title("Café") != normalize_title("Cafe")
    assert normalize_title("Ｓｅａ—Lights") == "sea lights"
    with pytest.raises(AppError):
        normalize_title("ﷺ" * 300)


@pytest.mark.parametrize(
    "kind,format,part_kind",
    [
        ("anime", "ova", "ova"),
        ("anime", "ona", "ona"),
        ("anime", "movie", "movie"),
        ("movie", "movie", "movie"),
        ("anime", "special", "special"),
    ],
)
async def test_non_regular_formats_are_not_regular_episodes(
    catalogue, observation, kind, format, part_kind
):
    title = await catalogue.create_title(
        TitleCreate(name="Independent format fixture", kind=kind, format=format), None
    )
    part = await catalogue.create_part(
        title.id, PartCreate(name="Original part", kind=part_kind), None
    )
    episode = await catalogue.create_episode(part.id, EpisodeCreate(number=1), None)
    with pytest.raises(AppError):
        await catalogue.create_part(
            title.id, PartCreate(name="Incorrect regular season", kind="season", season=1), None
        )
    data = observation.model_copy(
        update={
            "identities": [],
            "kind": kind,
            "format": format,
            "part": None,
            "episodes": [
                SourceEpisode(
                    source_episode_id="item", number="1", kind="regular", numbering="local"
                )
            ],
        }
    )
    record = await catalogue.ingest(data, None)
    await confirm(catalogue, record, title)
    assert (await catalogue.resolve_episode(record.id, "item"))["status"] == "unmatched"
    data = data.model_copy(
        update={
            "observed_at": data.observed_at + timedelta(seconds=1),
            "episodes": [
                SourceEpisode(
                    source_episode_id="item", number="1", kind=part_kind, numbering="local"
                )
            ],
        }
    )
    await catalogue.ingest(data, None)
    result = await catalogue.resolve_episode(record.id, "item")
    assert result["status"] == "suggested" and result["candidates"][0]["episode_id"] == episode.id


async def test_external_part_conflict_and_cross_title_targets(catalogue, title, observation, db):
    first = await catalogue.create_part(
        title.id, PartCreate(name="First cour", kind="cour", season=1, number=1), None
    )
    identity = await catalogue.set_identity(
        observation.identities[0],
        IdentitySet(
            title_id=title.id,
            part_id=first.id,
            version=1,
            reason="Correct verified provider scope to first cour",
        ),
        None,
    )
    assert identity.reason == "Correct verified provider scope to first cour"
    record = await catalogue.ingest(observation, None)
    assert "part_conflict" in (await catalogue.resolve(record.id)).reasons
    other = await catalogue.create_title(
        TitleCreate(name="Other canonical fixture", kind="anime", format="series"), None
    )
    other_part = await catalogue.create_part(
        other.id, PartCreate(name="Other season", kind="season", season=1), None
    )
    other_episode = await catalogue.create_episode(other_part.id, EpisodeCreate(number=1), None)
    with pytest.raises(AppError) as exc:
        await catalogue.set_mapping(
            record.id,
            MappingSet(
                state="confirmed",
                title_id=title.id,
                part_id=other_part.id,
                observation_revision=1,
                reason="Invalid cross-title part",
            ),
            None,
        )
    assert exc.value.code == "invalid_part"
    await confirm(catalogue, record, title)
    with pytest.raises(AppError) as exc:
        await catalogue.set_episode_mapping(
            record.id,
            "release-13",
            EpisodeMappingSet(
                episode_id=other_episode.id,
                mapping_version=1,
                observation_revision=1,
                reason="Invalid cross-title episode",
            ),
            None,
        )
    assert exc.value.code == "invalid_episode"


async def test_duplicate_ids_are_atomic_and_names_flag_duplicates(catalogue, title, db):
    with pytest.raises(AppError) as exc:
        await catalogue.create_title(
            TitleCreate(
                name="Another spelling",
                kind="anime",
                format="series",
                identities=[ExternalRef(namespace="fixture-anime", external_id="quiet-sea")],
            ),
            None,
        )
    assert exc.value.status == 409
    async with db.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(CatalogueTitle)) == 1
    with pytest.raises(AppError) as exc:
        await catalogue.create_title(
            TitleCreate(name=title.name, kind="anime", format="series", year=2025), None
        )
    assert exc.value.code == "possible_duplicate"


async def test_concurrent_duplicate_title_creation(catalogue):
    data = TitleCreate(name="The Separate Test Island", kind="anime", format="series")
    results = await asyncio.gather(
        *(catalogue.create_title(data, None) for _ in range(5)), return_exceptions=True
    )
    assert sum(isinstance(r, CatalogueTitle) for r in results) == 1
    assert sum(isinstance(r, AppError) and r.code == "possible_duplicate" for r in results) == 4


async def test_ambiguity_and_format_hints_do_not_force_matches(catalogue, title, observation):
    other = await catalogue.create_title(
        TitleCreate(
            name=title.name, kind="anime", format="series", year=2025, allow_duplicate=True
        ),
        None,
    )
    data = observation.model_copy(
        update={"identities": [], "titles": [AliasInput(text=title.name)]}
    )
    record = await catalogue.ingest(data, None)
    result = await catalogue.resolve(record.id)
    assert result.status == "ambiguous" and {c.title.id for c in result.candidates} == {
        title.id,
        other.id,
    }
    typo = await catalogue.search("Lanterns of the Quite Sea")
    assert typo["candidates"] and typo["automatic_match"] is False
    wrong_format = data.model_copy(update={"source_id": "movie-lookalike", "format": "movie"})
    record = await catalogue.ingest(wrong_format, None)
    result = await catalogue.resolve(record.id)
    assert result.status != "confirmed" and all(
        "format_conflict" in c.reasons for c in result.candidates
    )


async def test_external_ids_and_conflicting_claims(catalogue, title, observation):
    record = await catalogue.ingest(observation, None)
    assert (await catalogue.resolve(record.id)).status == "external_id"
    other = await catalogue.create_title(
        TitleCreate(
            name="Unrelated Film",
            kind="movie",
            format="movie",
            identities=[ExternalRef(namespace="fixture-film", external_id="film-1")],
        ),
        None,
    )
    data = observation.model_copy(
        update={
            "source_id": "conflicting-ids",
            "identities": [
                *observation.identities,
                ExternalRef(namespace="fixture-film", external_id="film-1"),
            ],
        }
    )
    record = await catalogue.ingest(data, None)
    assert (await catalogue.resolve(record.id)).status == "conflict"
    data = observation.model_copy(update={"source_id": "conflicting-year", "year": 1990})
    record = await catalogue.ingest(data, None)
    assert "year_conflict" in (await catalogue.resolve(record.id)).reasons
    with pytest.raises(AppError):
        await catalogue.set_identity(
            observation.identities[0],
            IdentitySet(title_id=other.id, reason="Accidental duplicate association"),
            None,
        )


async def test_observation_replay_ordering_and_history(catalogue, title, observation, db):
    records = await asyncio.gather(*(catalogue.ingest(observation, None) for _ in range(4)))
    assert len({r.id for r in records}) == 1 and {r.revision for r in records} == {1}
    changed = observation.model_copy(
        update={"observed_at": observation.observed_at + timedelta(seconds=1), "year": 2024}
    )
    latest = await catalogue.ingest(changed, None)
    assert latest.revision == 2
    with pytest.raises(AppError) as exc:
        await catalogue.ingest(observation, None)
    assert exc.value.code == "stale_observation"
    async with db.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(SourceObservation)) == 2


async def test_manual_correction_survives_refresh_and_new_database_connection(
    catalogue, title, observation, settings
):
    record = await catalogue.ingest(observation, None)
    wrong = await catalogue.create_title(
        TitleCreate(name="Mistaken Fixture", kind="anime", format="series"), None
    )
    await confirm(catalogue, record, wrong)
    await confirm(catalogue, record, title, version=1)
    update = observation.model_copy(
        update={"observed_at": observation.observed_at + timedelta(seconds=1), "synopses": []}
    )
    record = await catalogue.ingest(update, None)
    fresh_db = Database(settings)
    try:
        result = await Catalogue(fresh_db).resolve(record.id)
        assert (
            result.status == "confirmed"
            and result.title_id == title.id
            and result.mapping_version == 2
        )
    finally:
        await fresh_db.close()
    drift = update.model_copy(
        update={"observed_at": update.observed_at + timedelta(seconds=1), "year": 2024}
    )
    await catalogue.ingest(drift, None)
    result = await catalogue.resolve(record.id)
    assert result.status == "stale_mapping" and result.title_id == title.id
    with pytest.raises(AppError):
        await confirm(catalogue, record, wrong, version=2)  # old observation revision


async def test_rejected_mapping_is_persistent(catalogue, title, observation):
    record = await catalogue.ingest(observation, None)
    await catalogue.set_mapping(
        record.id,
        MappingSet(state="rejected", observation_revision=1, reason="Source is an unrelated item"),
        None,
    )
    assert (await catalogue.resolve(record.id)).status == "rejected"
    with pytest.raises(AppError):
        await confirm(catalogue, record, title)  # stale version
    await confirm(catalogue, record, title, version=1)
    assert (await catalogue.resolve(record.id)).status == "confirmed"


async def test_split_cours_absolute_numbering_and_specials(catalogue, title, observation):
    first = await catalogue.create_part(
        title.id, PartCreate(kind="cour", season=1, number=1, name="First cour"), None
    )
    second = await catalogue.create_part(
        title.id, PartCreate(kind="cour", season=1, number=2, name="Second cour"), None
    )
    special = await catalogue.create_part(
        title.id, PartCreate(kind="special", name="Specials"), None
    )
    e1 = await catalogue.create_episode(first.id, EpisodeCreate(number=1, absolute_number=1), None)
    e13 = await catalogue.create_episode(
        second.id, EpisodeCreate(number=1, absolute_number=13), None
    )
    sp = await catalogue.create_episode(special.id, EpisodeCreate(number=1), None)
    with pytest.raises(AppError):
        await catalogue.create_part(
            title.id, PartCreate(kind="season", season=1, name="Duplicate whole season"), None
        )
    with pytest.raises(AppError):
        await catalogue.create_episode(special.id, EpisodeCreate(number=2, absolute_number=2), None)
    record = await catalogue.ingest(observation, None)
    await confirm(catalogue, record, title)
    result = await catalogue.resolve_episode(record.id, "release-13")
    assert result["status"] == "suggested" and result["candidates"][0]["episode_id"] == e13.id
    assert (await catalogue.resolve_episode(record.id, "bonus-a"))["status"] == "unmatched"
    await catalogue.set_episode_mapping(
        record.id,
        "bonus-a",
        EpisodeMappingSet(
            episode_id=sp.id,
            mapping_version=1,
            observation_revision=1,
            reason="Provider 12.5 denotes the verified special",
        ),
        None,
    )
    assert (await catalogue.resolve_episode(record.id, "bonus-a"))["episode_id"] == sp.id
    data = observation.model_copy(
        update={
            "source_id": "local-numbering",
            "episodes": [
                SourceEpisode(
                    source_episode_id="first", number="1", kind="regular", numbering="local"
                )
            ],
        }
    )
    record = await catalogue.ingest(data, None)
    await confirm(catalogue, record, title)
    result = await catalogue.resolve_episode(record.id, "first")
    assert result["status"] == "ambiguous" and {c["episode_id"] for c in result["candidates"]} == {
        e1.id,
        e13.id,
    }
    await confirm(catalogue, record, title, second, version=1)
    result = await catalogue.resolve_episode(record.id, "first")
    assert result["status"] == "suggested" and result["candidates"][0]["episode_id"] == e13.id


async def test_episode_corrections_are_fenced_by_source_and_title_versions(
    catalogue, title, observation
):
    part = await catalogue.create_part(
        title.id, PartCreate(kind="cour", season=1, number=2, name="Second cour"), None
    )
    episode = await catalogue.create_episode(
        part.id, EpisodeCreate(number=1, absolute_number=13), None
    )
    record = await catalogue.ingest(observation, None)
    await confirm(catalogue, record, title, part)
    request = EpisodeMappingSet(
        episode_id=episode.id,
        mapping_version=1,
        observation_revision=1,
        reason="Verified episode thirteen",
    )
    await catalogue.set_episode_mapping(record.id, "release-13", request, None)
    update = observation.model_copy(
        update={
            "observed_at": observation.observed_at + timedelta(seconds=1),
            "episodes": [observation.episodes[0].model_copy(update={"number": "14"})],
        }
    )
    record = await catalogue.ingest(update, None)
    assert (await catalogue.resolve_episode(record.id, "release-13"))["status"] == "stale_mapping"
    with pytest.raises(AppError):
        await catalogue.set_episode_mapping(record.id, "release-13", request, None)
    await catalogue.set_episode_mapping(
        record.id,
        "release-13",
        request.model_copy(update={"version": 1, "observation_revision": 2}),
        None,
    )
    await confirm(catalogue, record, title, part, version=1)
    assert (await catalogue.resolve_episode(record.id, "release-13"))["status"] == "stale_mapping"


async def test_synopsis_requires_review_preserves_full_text_and_attribution(
    catalogue, title, observation, db
):
    record = await catalogue.ingest(observation, None)
    await confirm(catalogue, record, title)
    assert (await catalogue.synopsis(title.id, True))["status"] == "missing_verified_english"
    rows = await candidates(db, record.id)
    english = next(r for r in rows if r.language == "en")
    russian = next(r for r in rows if r.language == "ru")
    with pytest.raises(AppError):
        await catalogue.review_synopsis(
            russian.id, SynopsisReview(review="verified_english", version=1), None
        )
    await catalogue.review_synopsis(
        english.id, SynopsisReview(review="verified_english", version=1), None
    )
    hidden = await catalogue.synopsis(title.id)
    assert hidden["hidden"] is True and hidden["text"] is None
    shown = await catalogue.synopsis(title.id, True)
    assert shown["text"] == english.text and shown["attribution"] == english.attribution
    assert shown["provider"] == observation.provider
    with pytest.raises(AppError):
        await catalogue.review_synopsis(
            english.id, SynopsisReview(review="rejected", version=1), None
        )


async def test_longest_reviewed_english_fallback_and_refresh_invalidation(
    catalogue, title, observation, db
):
    first = await catalogue.ingest(observation, None)
    await confirm(catalogue, first, title)
    long_text = (
        observation.synopses[0].text
        + "\n\nThe islanders keep their own records, and the travellers learn to compare these records before choosing a route."
    )
    other_data = observation.model_copy(
        update={
            "provider": "fixture-other",
            "synopses": [
                SynopsisInput(
                    text=long_text, language="en", attribution="Original extended fictional fixture"
                )
            ],
        }
    )
    other = await catalogue.ingest(other_data, None)
    await confirm(catalogue, other, title)
    for record in [first, other]:
        row = next(r for r in await candidates(db, record.id) if r.language == "en")
        await catalogue.review_synopsis(
            row.id, SynopsisReview(review="verified_english", version=1), None
        )
    assert (await catalogue.synopsis(title.id, True))["text"] == long_text
    update = other_data.model_copy(
        update={
            "observed_at": other_data.observed_at + timedelta(seconds=1),
            "synopses": [
                SynopsisInput(
                    text="This is a different English description that has not yet been reviewed.",
                    language="en",
                    attribution="Changed fictional fixture",
                )
            ],
        }
    )
    await catalogue.ingest(update, None)
    assert (await catalogue.synopsis(title.id, True))["text"] == observation.synopses[0].text
    await catalogue.ingest(
        observation.model_copy(
            update={"observed_at": observation.observed_at + timedelta(seconds=2), "year": 1999}
        ),
        None,
    )
    assert (await catalogue.synopsis(title.id, True))["status"] == "missing_verified_english"


async def test_mislabeled_russian_cannot_be_reviewed_as_english(catalogue, title, observation, db):
    data = observation.model_copy(
        update={"synopses": [observation.synopses[1].model_copy(update={"language": "en"})]}
    )
    record = await catalogue.ingest(data, None)
    await confirm(catalogue, record, title)
    row = (await candidates(db, record.id))[0]
    with pytest.raises(AppError) as exc:
        await catalogue.review_synopsis(
            row.id, SynopsisReview(review="verified_english", version=1), None
        )
    assert exc.value.code == "english_review_required"
    assert (await catalogue.synopsis(title.id, True))["text"] is None


def test_observations_reject_urls_html_unknown_fields_and_duplicate_episode_ids(observation):
    original = observation.model_dump(mode="json")
    invalids = [
        {**original, "source_id": "https://example.invalid/item?secret=token"},
        {**original, "download_url": "https://example.invalid"},
        {**original, "titles": [{"text": "<script>alert(1)</script>"}]},
        {**original, "episodes": [original["episodes"][0], original["episodes"][0]]},
        {**original, "synopses": [{**original["synopses"][0], "verified": True}]},
    ]
    for data in invalids:
        with pytest.raises(ValidationError):
            ObservationInput.model_validate(data)
