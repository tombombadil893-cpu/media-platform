"""Generated publisher documents, grouping constraints and read-only model receipts."""

import base64
import json

import pytest
from sqlalchemy import select
from test_assistant import gemini as gemini
from test_planning import setup as setup
from test_torrents import metainfo

from media_platform import anime_grouping as grouping
from media_platform.anime_sites import (
    article_path,
    literal_series,
    media_format,
    names,
    search_page,
    torrent_files,
    torrent_links,
    vost_seed,
)
from media_platform.integration_config import GeminiSettings
from media_platform.models import AssistantControl, AssistantTurn
from media_platform.provider_http import ProviderError
from media_platform.search_grouping import group_results


def entry(title, **extra):
    return {"titles": [title], "format": "series", "year": None, **extra}


def test_grouping_seasons_cours_aliases_without_mutating_identity():
    values = [
        entry("Original Story Season 1", year=2020),
        entry("Original Story 2 сезон", year=2022),
        entry("Original Story Season 2 Part 2", year=2023),
        entry("Original Story Season 1", year=2020, provider="different"),
    ]
    assert grouping.fallback(values) == [[0, 1, 2, 3]]
    assert grouping.signature(values[2])["cour"] == 2
    assert all("canonical_id" not in row for row in values)


@pytest.mark.parametrize(
    "other",
    [
        entry("Original Story", format="movie"),
        entry("Original Story", format="special"),
        entry("Original Story", format="ova"),
        entry("Original Story", format="ona"),
        entry("Original Story", format=None),
        entry("Original Story Other Adventure"),
        entry("Original Story 2"),
        entry("Original Story", year=2024),
        entry("Original Story", blocked=True),
    ],
)
def test_distinct_works_and_remakes_remain_separate(other):
    assert grouping.fallback([entry("Original Story", year=2020), other]) == [[0], [1]]


def test_ordinary_title_numbers_and_nontransitive_aliases():
    assert grouping.signature(entry("86"))["name"] == "86"
    assert grouping.signature(entry("7 Seeds Season 2"))["name"] == "7 Seeds"
    values = [entry("Alpha"), entry("Alpha", titles=["Alpha", "Beta"]), entry("Beta")]
    assert grouping.fallback(values) == [[0, 1], [2]]


@pytest.mark.parametrize(
    "groups", [[{"members": ["r0", "unknown"]}], [{"members": ["r0", "r0"]}], [{"members": ["r0"]}]]
)
def test_model_cannot_invent_omit_or_repeat_refs(groups):
    with pytest.raises(ValueError):
        grouping.validate(grouping.ModelGroups(groups=groups), [entry("A"), entry("B")])


def test_model_cannot_merge_unrelated_or_movie_and_series():
    output = grouping.ModelGroups.model_validate({"groups": [{"members": ["r0", "r1"]}]})
    for other in [entry("Unrelated"), entry("Original", format="movie")]:
        with pytest.raises(ValueError):
            grouping.validate(output, [entry("Original"), other])


def test_bounded_html_parser_only_reads_same_origin_heading_articles():
    html = '<h2><a href="https://tr.anidub.com/anime_tv/12-original.html">Оригинал / Original [1 из 12]</a></h2><a href="/anime_tv/13-other.html">Navigation</a><h2><a href="https://attacker.invalid/14-fake.html">Fake</a></h2>'
    rows = search_page("anidub", html)
    assert len(rows) == 1 and rows[0]["titles"] == ["Оригинал", "Original"]
    assert rows[0]["format"] == "series"
    assert article_path("anidub", "//attacker.invalid/12-bad.html") is None
    assert article_path("anidub", "/../12-bad.html") is None


def test_publisher_episode_grammar_never_executes_scripts():
    assert literal_series("{'1 серия':'123', '2 серия':'456',}") == [
        {"source_episode_id": "123", "number": 1},
        {"source_episode_id": "456", "number": 2},
    ]
    assert literal_series('{"Трейлер":"123"}') == []
    for invalid in [
        "__import__('os').system('false')",
        "{'1 серия':str(123)}",
        "{'1 серия':'123','1 серия':'456'}",
    ]:
        with pytest.raises(ProviderError):
            literal_series(invalid)


def test_torrent_file_hints_are_exact_and_voice_is_separate():
    raw = base64.b64decode(
        metainfo([("Story.s01e02.1080p.mp4", b"generated"), ("trailer.mp4", b"other")])
    )
    files = torrent_files(raw)["files"]
    assert files[0]["episode_hint"] == 2 and files[1]["episode_hint"] is None
    links, voiced = torrent_links(
        "anidub", '<p>Озвучивание: Команда AniDUB</p><a href="/engine/download.php?id=12">1080p</a>'
    )
    assert voiced and links[0]["id"] == "12"
    assert torrent_links("anistar", "<p>Русские субтитры</p>")[1] is False


def test_numeric_episode_labels_do_not_erase_bracketed_title_words():
    assert names("История [Жизнь изнутри] / Story [1-12 из 12]") == [
        "История [Жизнь изнутри]",
        "Story",
    ]
    assert names("Story [12 серий]") == ["Story"]
    assert names("Story TV-2 [10 из 10 + OVA]") == ["Story TV-2"]
    assert media_format("TV (10 эпизодов + OVA)") == "series"
    rows = search_page(
        "anidub", '<h2><a href="/anime_tv/12-story.html">Story TV-2 [10 из 10 + OVA]</a></h2>'
    )
    assert rows[0]["format"] == "series"


def test_word_seasons_preserve_parentheses_and_consensus_title():
    values = [
        entry(
            "Incorrect headline TV-3", titles=["Incorrect headline TV-3", "Original Third Season"]
        ),
        entry("История (третий сезон)", titles=["История (третий сезон)", "Original 3rd Season"]),
        entry("История", titles=["История", "Original"]),
    ]
    assert grouping.fallback(values) == [[0, 1, 2]]
    assert grouping.signature(values[1])["season"] == 3
    assert grouping.display_name(values) == "История"
    assert grouping.signature(entry("Story (movie)", format="movie"))["name"] == "Story (movie)"
    assert grouping.signature(entry("Original Second Season"))["season"] == 2


def test_publisher_pack_filename_hints_and_performer_attestation():
    raw = base64.b64decode(
        metainfo(
            [
                ("Story_246 [1080p].mkv", b"generated"),
                ("Story - 293 MVO [720p].mp4", b"generated"),
                ("Story 86.mp4", b"generated"),
                ("[Publisher]_Story_[04]_[h264_480x272]_[Voices].mp4", b"generated"),
                ("Story_[2020]_[h264_1920x1080].mp4", b"generated"),
            ]
        )
    )
    assert [f["episode_hint"] for f in torrent_files(raw)["files"]] == [246, 293, None, 4, None]
    assert torrent_links("anidub", "<p>Озвучивание: Первый, Второй</p>")[1]
    assert not torrent_links("anidub", "<p>Озвучивание: отсутствует</p>")[1]


def test_animevost_requires_published_seed_and_matching_infohash():
    document = 'var HASH="' + "a" * 40 + '"; var WEBSEEDS=["https://res.trn.su/720/123.mp4"];'
    assert vost_seed(document, "123", "a" * 40).endswith("/123.mp4")
    with pytest.raises(ProviderError):
        vost_seed(document, "124", "a" * 40)
    with pytest.raises(ProviderError):
        vost_seed(document, "123", "b" * 40)


@pytest.mark.parametrize("mode", ["normal", "rate", "disconnect", "invalid"])
async def test_optional_model_receipts_fallback_and_minimal_context(
    setup, settings, db, gemini, tmp_path, mode
):
    s = setup
    path = tmp_path / "grouping-key"
    path.write_text("generated_fixture_key_1234567890")
    path.chmod(0o600)
    settings.gemini = GeminiSettings(
        enabled=True,
        search_grouping=True,
        free_project_confirmed=True,
        base_url=gemini.origin,
        credential_file=path,
        model="fixture-model",
        allow_loopback_http=True,
        min_interval_seconds=1,
    )
    values = [
        entry("Original Season 1", canonical_id="private-local-id", downloaded=10),
        entry("Original Season 2"),
    ]
    gemini.mode = "normal" if mode == "invalid" else mode
    gemini.proposal = {"groups": [{"members": ["r0", "bad" if mode == "invalid" else "r1"]}]}
    result, method = await group_results(s.p, settings, s.profile, s.current, values)
    assert result == [[0, 1]]
    assert method == ("gemini" if mode == "normal" else "title_matching")
    assert len(gemini.requests) == 1
    context = json.loads(gemini.requests[0]["body"]["contents"][0]["parts"][0]["text"])
    assert "private-local-id" not in json.dumps(context) and "downloaded" not in json.dumps(context)
    await group_results(s.p, settings, s.profile, s.current, values)
    assert len(gemini.requests) == 1
    async with db.sessions.begin() as session:
        receipt = await session.scalar(select(AssistantTurn))
        assert receipt.purpose == "search_grouping"
        control = await session.get(AssistantControl, 1)
        control.suspended = True
    assert (await group_results(s.p, settings, s.profile, s.current, values))[1] == "title_matching"


async def test_missing_key_or_free_project_ack_never_calls_model(setup, settings, monkeypatch):
    async def forbidden(*args):
        raise AssertionError("unexpected model call")

    monkeypatch.setattr("media_platform.search_grouping.generate_groups", forbidden)
    values = [entry("Original Season 1"), entry("Original Season 2")]
    assert (await group_results(setup.p, settings, setup.profile, setup.current, values))[0] == [
        [0, 1]
    ]
