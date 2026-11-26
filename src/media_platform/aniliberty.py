"""Official AniLiberty v1 adapter: explicitly reviewed episode/file selections.

No website scraping, implicit mirrors, authentication bypass or filename guessing.
Network calls belong to provider_runner's isolated child process.
"""

import asyncio
import base64
import json
import math
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from media_platform.catalogue_schemas import ObservationInput
from media_platform.config import Settings
from media_platform.provider_http import ProviderError, fetch
from media_platform.torrent_meta import parse
from media_platform.tracking_schemas import AnimeSelection, Manifest

API = "https://api.anilibria.app/api/v1"


def browse_preview(
    details: dict[str, Any], raw: bytes | None = None, torrent_id: int | None = None
) -> dict[str, Any]:
    """Expose identifiers and display evidence only; never HLS URLs or raw metainfo."""
    if type(details.get("id")) is not int or not 0 < details["id"] <= 2147483647:
        raise ProviderError("provider_invalid_search")
    if any(
        details.get(key) is not False for key in ("is_blocked_by_geo", "is_blocked_by_copyrights")
    ):
        raise ProviderError("provider_release_blocked")
    names = details["name"]
    if any(
        type(e.get("ordinal")) not in {int, float}
        or not math.isfinite(e["ordinal"])
        or not 1 <= e["ordinal"] <= 100000
        for e in details["episodes"][:200]
    ):
        raise ProviderError("provider_invalid_search")
    observation = ObservationInput.model_validate(
        {
            "provider": "aniliberty",
            "source_id": str(details["id"]),
            "observed_at": datetime.now(UTC),
            "titles": [
                {"text": names[key], "language": language}
                for key, language in [("main", "ru"), ("english", "und")]
                if names.get(key)
            ],
            "kind": "anime",
            "format": "series" if details.get("type", {}).get("value") == "TV" else None,
            "year": details.get("year"),
            "episodes": [
                {
                    "source_episode_id": str(uuid.UUID(str(e["id"]))),
                    "number": str(int(e["ordinal"]))
                    if type(e["ordinal"]) in {int, float} and float(e["ordinal"]).is_integer()
                    else str(e["ordinal"]),
                    "numbering": "local",
                    "kind": "regular",
                }
                for e in details["episodes"][:200]
            ],
        }
    )
    torrents = []
    for torrent in details.get("torrents", [])[:100]:
        if type(torrent["id"]) is not int or torrent["id"] <= 0:
            raise ProviderError("provider_invalid_search")
        torrents.append(
            {
                "id": torrent["id"],
                "quality": str(torrent.get("quality", {}).get("value", "unknown"))[:30],
                "codec": str(torrent.get("codec", {}).get("value", "unknown"))[:30],
                "size_bytes": torrent["size"],
            }
        )
    result: dict[str, Any] = {
        "release_id": details["id"],
        "observation": observation.model_dump(mode="json"),
        "torrents": torrents,
        "truncated": len(details["episodes"]) > 200 or len(details.get("torrents", [])) > 100,
        "voice_attested": any(
            m.get("role", {}).get("value") == "voicing" for m in details.get("members", [])
        ),
        "files": [],
    }
    if raw is not None:
        torrent = next((t for t in details.get("torrents", []) if t["id"] == torrent_id), None)
        meta = parse(base64.b64encode(raw).decode())
        if (
            not torrent
            or torrent["hash"].lower() != meta.info_hash
            or torrent["size"] != sum(meta.sizes)
        ):
            raise ProviderError("provider_torrent_changed")
        result.update(
            torrent_id=torrent_id,
            info_hash=meta.info_hash,
            files=[
                {"index": i, "name": name, "size_bytes": size}
                for i, (name, size) in enumerate(zip(meta.names, meta.sizes, strict=True))
            ],
        )
    return result


def validate_selection_endpoint(endpoint: str, selection: AnimeSelection) -> None:
    if endpoint != f"{API}/anime/releases/{selection.release_id}":
        raise ProviderError("aniliberty_endpoint_invalid")


def normalize(details: dict[str, Any], raw: bytes, selection: AnimeSelection) -> Manifest:
    now = datetime.now(UTC)
    if details.get("id") != selection.release_id:
        raise ProviderError("provider_identity_changed")
    if any(
        details.get(key) is not False for key in ("is_blocked_by_geo", "is_blocked_by_copyrights")
    ):
        raise ProviderError("provider_release_blocked")
    episode = next((e for e in details["episodes"] if e["id"] == str(selection.episode_id)), None)
    if not episode or episode["ordinal"] != selection.ordinal:
        raise ProviderError("provider_episode_changed")
    torrent = next((t for t in details["torrents"] if t["id"] == selection.torrent_id), None)
    if not torrent or torrent["hash"].lower() != selection.info_hash:
        raise ProviderError("provider_torrent_changed")
    encoded = base64.b64encode(raw).decode("ascii")
    meta = parse(encoded)
    index = selection.file_index
    if (
        meta.info_hash != selection.info_hash
        or index >= len(meta.sizes)
        or meta.names[index] != selection.file_name
        or meta.sizes[index] != selection.size_bytes
        or sum(meta.sizes) != torrent["size"]
    ):
        raise ProviderError("provider_file_selection_changed")
    if not any(m.get("role", {}).get("value") == "voicing" for m in details.get("members", [])):
        raise ProviderError("provider_voice_attestation_missing")
    codec = {"x264/AVC": "h264", "x265/HEVC": "hevc", "AV1": "av1"}.get(torrent["codec"]["value"])
    resolution = {"720p": 720, "1080p": 1080, "2160p": 2160}.get(torrent["quality"]["value"])
    if not codec or not resolution or not selection.file_name.lower().endswith(".mkv"):
        raise ProviderError("provider_media_format_unsupported")
    names = details["name"]
    titles = [
        {"text": names[k], "language": lang}
        for k, lang in (("main", "ru"), ("english", "und"))
        if names.get(k)
    ]
    return Manifest.model_validate(
        {
            "schema_version": 1,
            "observation": {
                "provider": "aniliberty",
                "source_id": str(selection.release_id),
                "observed_at": now,
                "titles": titles,
                "kind": "anime",
                "format": "series" if details.get("type", {}).get("value") == "TV" else None,
                "year": details.get("year"),
                "episodes": [
                    {
                        "source_episode_id": str(selection.episode_id),
                        "number": str(selection.ordinal),
                        "kind": "regular",
                        "numbering": "local",
                    }
                ],
            },
            "releases": [
                {
                    "source_episode_id": str(selection.episode_id),
                    "release_id": f"torrent-{selection.torrent_id}-file-{index}",
                    "observed_at": now,
                    "valid_until": now + timedelta(hours=24),
                    "availability": "available",
                    "protocol": "torrent",
                    "verification_mode": "torrent_probe",
                    "torrent_info_hash": meta.info_hash,
                    "torrent_file_index": index,
                    "container": "mkv",
                    "size_bytes": selection.size_bytes,
                    "resolution": resolution,
                    "video_codec": codec,
                    "quality_evidence": "trusted_metadata",
                    "audio": [
                        {
                            "track_id": "publisher-voice",
                            "language": "ru",
                            "language_evidence": "trusted_metadata",
                            "kind": "dub",
                            "kind_evidence": "trusted_metadata",
                            "group_label": "AniLiberty",
                            "group_evidence": "trusted_metadata",
                        }
                    ],
                    "torrent_metainfo_base64": encoded,
                    "torrent_use_trackers": True,
                    "torrent_expires_at": now + timedelta(hours=24),
                }
            ],
        }
    )


async def poll(private: str, settings: Settings, cached: Manifest | None = None) -> Manifest:
    config = json.loads(private)
    selections = [
        AnimeSelection.model_validate(value)
        for value in config.get("selections", [config.get("selection")])
    ]
    if not 1 <= len(selections) <= 200 or len({s.torrent_id for s in selections}) > 8:
        raise ProviderError("provider_selection_limit")
    for selection in selections:
        validate_selection_endpoint(config["endpoint"], selection)
    response = fetch(config["endpoint"], settings, None, None, allow_chunked=True)
    assert response.body
    details = json.loads(response.body)
    if any(
        details.get(key) is not False for key in ("is_blocked_by_geo", "is_blocked_by_copyrights")
    ):
        raise ProviderError("provider_release_blocked")
    torrents: dict[int, bytes] = {}
    for torrent_id in sorted({s.torrent_id for s in selections}):
        # Fetch shared metainfo once per pack; never infer file-to-episode links.
        await asyncio.sleep(1)
        torrent = fetch(
            f"{API}/anime/torrents/{torrent_id}/file",
            settings.model_copy(update={"provider_max_bytes": 262144}),
            None,
            None,
            binary=True,
            allow_chunked=True,
        )
        assert torrent.body
        torrents[torrent_id] = torrent.body
    result = normalize_many(details, torrents, selections)
    previous = {(r.source_episode_id, r.release_id): r for r in cached.releases} if cached else {}
    for index, new in enumerate(result.releases):
        old = previous.get((new.source_episode_id, new.release_id))
        excluded = {"observed_at", "valid_until", "torrent_expires_at"}
        if (
            old
            and old.valid_until > datetime.now(UTC) + timedelta(minutes=10)
            and old.model_dump(exclude=excluded) == new.model_dump(exclude=excluded)
        ):
            result.releases[index] = old
    return result


def normalize_many(
    details: dict[str, Any], torrents: dict[int, bytes], selections: list[AnimeSelection]
) -> Manifest:
    manifests = [normalize(details, torrents[s.torrent_id], s) for s in selections]
    if not manifests:
        raise ProviderError("provider_selection_required")
    result = manifests[0]
    episodes = {e.source_episode_id: e for m in manifests for e in m.observation.episodes}
    result.observation.episodes = sorted(
        episodes.values(), key=lambda e: (int(e.number), e.source_episode_id)
    )
    result.releases = [r for m in manifests for r in m.releases]
    # Revalidate the merged observation/release identity contract.
    return Manifest.model_validate(result.model_dump())
