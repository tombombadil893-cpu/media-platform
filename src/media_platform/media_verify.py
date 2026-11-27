import asyncio
import json
import os
import sys
from typing import Any

from media_platform.config import Settings
from media_platform.planning_schemas import ReleaseInput, language_key
from media_platform.policy import VOICE_EVIDENCE
from media_platform.storage import DownloadError, hash_file


async def media_command(args: list[str], fd: int, timeout: int, limit: int = 262144) -> bytes:
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "media_platform.child_exec",
        str(os.getpid()),
        *args,
        pass_fds=(fd,),
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        assert process.stdout is not None
        async with asyncio.timeout(timeout):
            try:
                await process.stdout.readexactly(limit + 1)
            except asyncio.IncompleteReadError as read:
                result = read.partial
            else:
                raise DownloadError("media_probe_too_large")
            if await process.wait() != 0:
                raise DownloadError("media_decode_failed")
            return result
    except TimeoutError:
        raise DownloadError("media_verification_timeout") from None
    finally:
        if process.returncode is None:
            process.kill()
        await process.wait()


async def verify(
    fd: int,
    release: ReleaseInput,
    selected: dict[str, Any],
    effective: dict[str, Any],
    settings: Settings,
    *,
    torrent_sha256: str | None = None,
) -> dict[str, Any]:
    deferred = release.verification_mode == "torrent_probe"
    expected = torrent_sha256 if deferred else release.content_sha256
    if not expected or (deferred and not effective["rules"].get("allow_deferred_probe")):
        raise DownloadError("media_integrity_required")
    if os.fstat(fd).st_size != release.size_bytes or hash_file(fd) != expected:
        raise DownloadError("checksum_mismatch")
    os.lseek(fd, 0, os.SEEK_SET)
    source = f"/proc/self/fd/{fd}"
    common = [
        "-v",
        "error",
        "-max_alloc",
        "67108864",
        "-protocol_whitelist",
        "file,pipe",
        "-format_whitelist",
        "mov,matroska,webm",
    ]
    output = await media_command(
        [
            "/usr/bin/ffprobe",
            *common,
            "-show_entries",
            "stream=index,codec_name,codec_type,width,height,color_transfer:stream_tags=language:format=format_name,duration",
            "-of",
            "json",
            source,
        ],
        fd,
        min(settings.download_verify_timeout, 60),
    )
    try:
        probe = json.loads(output)
        streams = probe["streams"]
        if not 1 <= len(streams) <= 256:
            raise ValueError
        duration = float(probe["format"]["duration"])
        if not 0 < duration <= 86400:
            raise ValueError
        formats = probe["format"]["format_name"].split(",")
        required = "mov" if release.container == "mp4" else "matroska"
        if required not in formats:
            raise DownloadError("container_mismatch")
        video = [s for s in streams if s.get("codec_type") == "video"]
        if len(video) != 1:
            raise DownloadError("video_stream_ambiguous")
        v = video[0]
        if release.container == "webm" and (
            v.get("codec_name") != "av1"
            or any(
                s.get("codec_name") not in {"opus", "vorbis"}
                for s in streams
                if s.get("codec_type") == "audio"
            )
        ):
            raise DownloadError("container_mismatch")
        hdr = (
            "hdr"
            if v.get("color_transfer") in {"smpte2084", "arib-std-b67"}
            else "sdr"
            if v.get("color_transfer")
            in {
                "bt709",
                "smpte170m",
                "iec61966-2-1",
                "bt2020-10",
                "bt2020-12",
                "gamma22",
                "gamma28",
            }
            else None
        )
        if (
            (
                v.get("codec_name") != release.video_codec
                and not (deferred and release.video_codec is None)
            )
            or (
                v.get("height") != release.resolution
                and not (deferred and release.resolution is None)
            )
            or v.get("codec_name") not in effective["rules"]["video_codecs"]
            or v.get("height") not in effective["rules"]["resolutions"]
            or (
                hdr != release.hdr
                and not (deferred and release.hdr is None and effective["rules"]["hdr"] == "allow")
            )
        ):
            raise DownloadError("video_properties_mismatch")
        track = next(t for t in release.audio if t.track_id == selected["audio"]["track_id"])
        audio = next(
            (
                s
                for s in streams
                if s.get("index") == track.stream_index and s.get("codec_type") == "audio"
            ),
            None,
        )
        if deferred and track.stream_index is None:
            # Tags bind an already trusted publisher voice claim to a stream; they do
            # not independently establish speech language or dubbing identity.
            audios = [s for s in streams if s.get("codec_type") == "audio"]
            matching = [
                s
                for s in audios
                if language_key(s.get("tags", {}).get("language")) == language_key(track.language)
            ]
            if len(audios) == 1:
                audio = audios[0]
            elif len(matching) == 1 and track.language_evidence in VOICE_EVIDENCE:
                audio = matching[0]
            else:
                raise DownloadError("audio_stream_ambiguous")
        if not audio or (track.codec is not None and audio.get("codec_name") != track.codec):
            raise DownloadError("audio_properties_mismatch")
        if audio.get("codec_name") not in effective["rules"]["audio_codecs"]:
            raise DownloadError("audio_codec_not_allowed")
        tagged = language_key(audio.get("tags", {}).get("language"))
        if tagged is not None and tagged != language_key(track.language):
            raise DownloadError("audio_tag_conflicts")
        if effective["rules"]["subtitle_requirement"] == "required":
            found = any(
                t.stream_index == s.get("index")
                and s.get("codec_type") == "subtitle"
                and t.language_evidence in VOICE_EVIDENCE
                and language_key(t.language) == effective["subtitle_language"]
                and language_key(s.get("tags", {}).get("language"))
                in {None, effective["subtitle_language"]}
                for t in release.subtitles
                for s in streams
            )
            if not found:
                raise DownloadError("required_subtitle_stream_missing")
    except KeyError, ValueError, TypeError, StopIteration:
        raise DownloadError("invalid_media_probe") from None
    os.lseek(fd, 0, os.SEEK_SET)
    await media_command(
        [
            "/usr/bin/ffmpeg",
            "-nostdin",
            *common,
            "-xerror",
            "-err_detect",
            "explode",
            "-threads",
            "2",
            "-i",
            source,
            "-map",
            "0:v",
            "-map",
            "0:a",
            "-threads",
            "2",
            "-f",
            "null",
            "-",
        ],
        fd,
        settings.download_verify_timeout,
    )
    return {
        "sha256": expected,
        "size_bytes": release.size_bytes,
        "duration_seconds": duration,
        "container": release.container,
        "video_codec": v["codec_name"],
        "resolution": v["height"],
        "hdr": hdr,
        "audio_streams": [
            {
                "index": s["index"],
                "codec": s.get("codec_name"),
                "tagged_language": language_key(s.get("tags", {}).get("language")),
            }
            for s in streams
            if s.get("codec_type") == "audio"
        ],
        "decode_checked": True,
        "subtitle_streams": [
            {"index": s["index"], "codec": s.get("codec_name")}
            for s in streams
            if s.get("codec_type") == "subtitle"
        ],
        "selected_audio_index": audio["index"],
        "voice_evidence": "publisher_attestation_bound_to_torrent"
        if deferred
        else "candidate_attestation_bound_to_checksum",
        **(
            {
                "integrity_basis": "bittorrent_v1",
                "torrent_info_hash": release.torrent_info_hash,
                "torrent_file_index": release.torrent_file_index,
                "sha256_provenance": "computed_after_piece_verification",
                "selected_audio_index": audio["index"],
                "audio_binding": "publisher_attestation_and_unique_language_stream"
                if len([s for s in streams if s.get("codec_type") == "audio"]) > 1
                else "publisher_attestation_and_single_audio_stream",
            }
            if deferred
            else {}
        ),
    }
