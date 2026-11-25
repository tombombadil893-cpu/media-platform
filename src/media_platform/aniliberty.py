"""Official AniLiberty v1 adapter: one explicitly reviewed torrent file per feed.

No website scraping, implicit mirrors, authentication bypass or filename guessing.
Network calls belong to provider_runner's isolated child process.
"""

import asyncio
import base64
import json
from datetime import UTC, datetime, timedelta
from typing import Any

from media_platform.config import Settings
from media_platform.provider_http import ProviderError, fetch
from media_platform.torrent_meta import parse
from media_platform.tracking_schemas import AnimeSelection, Manifest

API = "https://api.anilibria.app/api/v1"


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
    selection = AnimeSelection.model_validate(config["selection"])
    validate_selection_endpoint(config["endpoint"], selection)
    response = fetch(config["endpoint"], settings, None, None, allow_chunked=True)
    assert response.body
    details = json.loads(response.body)
    if any(
        details.get(key) is not False for key in ("is_blocked_by_geo", "is_blocked_by_copyrights")
    ):
        raise ProviderError("provider_release_blocked")
    # Conservative pacing within a poll; shared provider budget also spaces polls.
    await asyncio.sleep(1)
    torrent = fetch(
        f"{API}/anime/torrents/{selection.torrent_id}/file",
        settings.model_copy(update={"provider_max_bytes": 262144}),
        None,
        None,
        binary=True,
        allow_chunked=True,
    )
    assert torrent.body
    result = normalize(details, torrent.body, selection)
    if (
        cached
        and cached.releases
        and cached.releases[0].valid_until > datetime.now(UTC) + timedelta(minutes=10)
    ):
        old, new = cached.releases[0], result.releases[0]
        excluded = {"observed_at", "valid_until", "torrent_expires_at"}
        if old.model_dump(exclude=excluded) == new.model_dump(exclude=excluded):
            result.releases = cached.releases
    return result
