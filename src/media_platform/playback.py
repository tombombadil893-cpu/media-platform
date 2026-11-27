"""Durable, bounded browser copies. Original library bytes are always read-only."""

import asyncio
import hashlib
import json
import os
import re
import resource
import sys
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from sqlalchemy import func, select, text

from media_platform.catalogue import lock_key
from media_platform.child_exec import parent_death
from media_platform.config import Settings, load_settings
from media_platform.db import Database
from media_platform.errors import AppError
from media_platform.jobs import Claim
from media_platform.media_verify import media_command
from media_platform.models import (
    AuthSession,
    ImportJournal,
    Job,
    LibraryAsset,
    PlaybackSession,
    Profile,
    ProfileMembership,
    StorageRoot,
    Transfer,
    User,
)
from media_platform.storage import (
    DownloadError,
    Storage,
    file_lock,
    hash_file,
    open_directory,
    open_file,
    write_all,
)

TEXT_SUBTITLES = {"subrip", "srt", "ass", "ssa", "webvtt", "mov_text", "text"}
SUBTITLE_LIMIT = 4 * 1024 * 1024
OWNED = re.compile(r"([0-9a-f]{32})\.(?:mp4|webm|json|tmp|s[0-9]+\.vtt)$")


def selected_audio(report: dict[str, Any]) -> dict[str, Any] | None:
    streams = report.get("audio_streams", [])
    index = report.get("selected_audio_index")
    if index is None and len(streams) == 1:
        index = streams[0].get("index")
    return next(
        (s for s in streams if isinstance(s.get("index"), int) and s["index"] == index), None
    )


def direct_play(report: dict[str, Any]) -> bool:
    audio = selected_audio(report)
    if not audio or len(report.get("audio_streams", [])) != 1:
        return False
    return bool(
        report.get("container") == "mp4"
        and report.get("video_codec") in {"h264", "av1"}
        and audio.get("codec") in {"aac", "mp3", "opus"}
        or report.get("container") == "webm"
        and report.get("video_codec") in {"av1", "vp9", "vp8"}
        and audio.get("codec") in {"opus", "vorbis"}
    )


def compatibility(report: dict[str, Any]) -> str | None:
    audio = selected_audio(report)
    if not audio:
        return "The verified audio track is missing or ambiguous."
    if direct_play(report):
        return None
    if report.get("container") not in {"mkv", "mp4", "webm"}:
        return "This container is not supported by browser preparation."
    if report.get("video_codec") not in {"h264", "av1"}:
        return (
            "This video codec needs a compatible native player; video transcoding is not enabled."
        )
    if audio.get("codec") not in {
        "aac",
        "mp3",
        "opus",
        "vorbis",
        "flac",
        "ac3",
        "eac3",
        "dts",
        "pcm_s16le",
        "pcm_s24le",
    }:
        return "This audio codec is not supported by browser preparation."
    return None


def fingerprint(asset: LibraryAsset, report: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(["playback-v1", asset.sha256, report], sort_keys=True).encode()
    ).hexdigest()


@contextmanager
def cache(settings: Settings) -> Iterator[int]:
    # Rebuildable derived data has its own directory; never create enrolled roots.
    parent = open_directory(settings.state_dir)
    try:
        info = os.fstat(parent)
        if info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise DownloadError("unsafe_playback_cache")
        try:
            os.mkdir("playback-cache", 0o700, dir_fd=parent)
            os.fsync(parent)
        except FileExistsError:
            pass
        fd = os.open("playback-cache", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
        try:
            info = os.fstat(fd)
            if info.st_uid != os.geteuid() or info.st_mode & 0o077:
                raise DownloadError("unsafe_playback_cache")
            yield fd
        finally:
            os.close(fd)
    finally:
        os.close(parent)


def output_name(job_id: uuid.UUID, item: dict[str, Any]) -> str:
    suffix = item["suffix"]
    name = f"{job_id.hex}.{suffix}"
    if not OWNED.fullmatch(name):
        raise DownloadError("invalid_playback_receipt")
    return name


def open_output(fd: int, job: Job, item: dict[str, Any]) -> int:
    result = open_file(fd, output_name(job.id, item))
    info = os.fstat(result)
    if info.st_nlink != 1 or info.st_size != item["size"]:
        os.close(result)
        raise DownloadError("playback_cache_changed")
    return result


def cached(settings: Settings, job: Job) -> bool:
    if not job.result:
        return False
    try:
        with cache(settings) as fd:
            for item in [job.result["media"], *job.result["subtitles"]]:
                os.close(open_output(fd, job, item))
        return True
    except OSError, DownloadError, KeyError:
        return False


async def prepare(
    session: Any,
    settings: Settings,
    transfer: Transfer,
    asset: LibraryAsset,
    report: dict[str, Any],
    actor: uuid.UUID,
) -> Job:
    await session.execute(text("SELECT pg_advisory_xact_lock(719003)"))
    digest = fingerprint(asset, report)
    previous = await session.scalar(
        select(Job)
        .where(
            Job.scope == f"playback:{transfer.id}",
            Job.fingerprint == digest,
            Job.state.in_(["queued", "running", "succeeded"]),
        )
        .order_by(Job.created_at.desc())
        .limit(1)
    )
    if previous and (previous.state != "succeeded" or cached(settings, previous)):
        return previous
    count = await session.scalar(
        select(func.count())
        .select_from(Job)
        .where(
            Job.kind == "playback.prepare",
            Job.state.in_(["queued", "running"]),
        )
    )
    if (count or 0) >= 32:
        raise AppError(
            409, "playback_queue_full", "Playback preparation is busy. Try again shortly."
        )
    row = Job(
        id=uuid.uuid4(),
        kind="playback.prepare",
        payload={"transfer_id": str(transfer.id)},
        scope=f"playback:{transfer.id}",
        fingerprint=digest,
        idempotency_key=str(uuid.uuid4()),
        created_by=actor,
        priority=5,
        max_attempts=3,
    )
    session.add(row)
    await session.flush()
    return row


async def authorized(session: Any, job_id: uuid.UUID) -> bool:
    # A worker needs a current, unrevoked player, including current profile membership.
    return bool(
        await session.scalar(
            select(PlaybackSession.id)
            .join(AuthSession, AuthSession.id == PlaybackSession.auth_session_id)
            .join(User, User.id == PlaybackSession.user_id)
            .join(Profile, Profile.id == PlaybackSession.profile_id)
            .where(
                PlaybackSession.preparation_job_id == job_id,
                PlaybackSession.closed_at.is_(None),
                PlaybackSession.expires_at > func.clock_timestamp(),
                AuthSession.revoked_at.is_(None),
                AuthSession.expires_at > func.clock_timestamp(),
                User.active,
                select(ProfileMembership.profile_id)
                .where(
                    ProfileMembership.profile_id == Profile.id,
                    ProfileMembership.user_id == User.id,
                )
                .correlate(Profile, User)
                .exists(),
            )
            .limit(1)
        )
    )


async def checked(
    db: Database, claim: Claim
) -> tuple[Job, LibraryAsset, StorageRoot, dict[str, Any]]:
    async with db.sessions() as session:
        job = await session.get(Job, claim.id)
        now = await session.scalar(select(func.clock_timestamp()))
        if (
            not job
            or job.state != "running"
            or job.lease_token != claim.token
            or job.lease_until is None
            or now is None
            or job.lease_until <= now
        ):
            raise DownloadError("playback_lease_lost")
        if not await authorized(session, job.id):
            raise DownloadError("playback_closed")
        transfer = await session.get(Transfer, uuid.UUID(job.payload["transfer_id"]))
        asset = await session.get(LibraryAsset, transfer.asset_id) if transfer else None
        journal = await session.get(ImportJournal, transfer.id) if transfer else None
        root = await session.get(StorageRoot, asset.root_id) if asset else None
        if (
            not transfer
            or transfer.state != "completed"
            or not asset
            or asset.integrity_state != "healthy"
            or not journal
            or not root
        ):
            raise DownloadError("media_unavailable")
        if (
            compatibility(journal.media_report)
            or fingerprint(asset, journal.media_report) != job.fingerprint
        ):
            raise DownloadError("playback_source_changed")
        return job, asset, root, journal.media_report


async def clean_cache(
    db: Database, fd: int, claim: Claim, required: int, settings: Settings
) -> None:
    # Caller holds the process lock through child shutdown. Only generated names and
    # private single-link regular files can be removed; originals are elsewhere.
    async with db.sessions.begin() as session:
        await session.execute(text("SELECT pg_advisory_xact_lock(719003)"))
        await lock_key(session, "download-storage")
        active = set(
            (
                await session.scalars(
                    select(PlaybackSession.preparation_job_id).where(
                        PlaybackSession.preparation_job_id.is_not(None),
                        PlaybackSession.closed_at.is_(None),
                        PlaybackSession.expires_at > func.clock_timestamp(),
                    )
                )
            ).all()
        )
        # Keep the admission lock through unlinking so a concurrently opening player
        # cannot acquire a cached job between the active snapshot and deletion.
        reserved = (
            int(
                await session.scalar(select(func.coalesce(func.sum(Transfer.reservation_bytes), 0)))
                or 0
            )
            * 2
        )
        job = await session.get(Job, claim.id, with_for_update=True)
        now = await session.scalar(select(func.clock_timestamp()))
        if (
            not job
            or job.state != "running"
            or job.lease_token != claim.token
            or not job.lease_until
            or not now
            or job.lease_until <= now
        ):
            raise DownloadError("playback_lease_lost")
        await prune_cache(fd, claim.id, required, settings, active, reserved)
        job.payload = {
            **job.payload,
            "reservation_bytes": required,
            "filesystem_id": str(os.fstatvfs(fd).f_fsid),
        }


async def prune_cache(
    fd: int,
    own: uuid.UUID,
    required: int,
    settings: Settings,
    active: set[uuid.UUID | None],
    reserved: int = 0,
) -> None:
    entries = []
    for name in os.listdir(fd):
        if name == ".prepare.lock":
            continue
        match = OWNED.fullmatch(name)
        if not match:
            raise DownloadError("unsafe_playback_cache")
        opened = open_file(fd, name)
        try:
            info = os.fstat(opened)
            if info.st_nlink != 1:
                raise DownloadError("unsafe_playback_cache")
            entries.append((info.st_mtime, name, uuid.UUID(hex=match[1]), info.st_size))
        finally:
            os.close(opened)
    total = sum(entry[3] for entry in entries)
    import time

    for modified, name, owner, size in sorted(entries):
        if (
            owner == own
            or owner not in active
            and (modified < time.time() - 86400 or total + required > settings.playback_cache_bytes)
        ):
            os.unlink(name, dir_fd=fd)
            total -= size
    os.fsync(fd)
    space = os.fstatvfs(fd)
    if (
        total + required > settings.playback_cache_bytes
        or space.f_bavail * space.f_frsize
        < required + reserved + settings.download_free_margin_bytes
    ):
        raise DownloadError("playback_cache_full")


async def probe(fd: int) -> dict[str, Any]:
    os.lseek(fd, 0, os.SEEK_SET)
    return dict(
        json.loads(
            await media_command(
                [
                    "/usr/bin/ffprobe",
                    "-v",
                    "error",
                    "-max_alloc",
                    "67108864",
                    "-protocol_whitelist",
                    "file,pipe",
                    "-format_whitelist",
                    "mov,matroska,webm",
                    "-show_entries",
                    "stream=index,codec_name,codec_type:stream_tags=language,title:format=duration",
                    "-of",
                    "json",
                    f"/proc/self/fd/{fd}",
                ],
                fd,
                30,
            )
        )
    )


async def file_digest(fd: int) -> str:
    hashing = asyncio.create_task(asyncio.to_thread(hash_file, fd))
    try:
        return await asyncio.shield(hashing)
    except asyncio.CancelledError:
        # Do not close/reuse a descriptor while its hashing thread still owns it.
        await hashing
        raise


async def convert(source: int, destination: int, args: list[str], seconds: int, limit: int) -> None:
    os.lseek(source, 0, os.SEEK_SET)
    # This module's private exec mode sets resource limits before exec; no shell or paths from metadata.
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "media_platform.playback",
        "exec",
        str(os.getpid()),
        str(limit),
        "-v",
        "error",
        "-nostdin",
        "-y",
        "-max_alloc",
        "67108864",
        "-threads",
        "2",
        "-protocol_whitelist",
        "file,pipe",
        "-format_whitelist",
        "mov,matroska,webm",
        "-i",
        f"/proc/self/fd/{source}",
        *args,
        f"/proc/self/fd/{destination}",
        pass_fds=(source, destination),
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        async with asyncio.timeout(seconds):
            if await process.wait() != 0:
                raise DownloadError("playback_conversion_failed")
        os.fsync(destination)
        if os.fstat(destination).st_size <= 0 or os.fstat(destination).st_size > limit:
            raise DownloadError("playback_output_limit")
    except TimeoutError:
        raise DownloadError("playback_preparation_timeout") from None
    finally:
        if process.returncode is None:
            process.kill()
        await process.wait()


async def render(db: Database, settings: Settings, claim: Claim) -> dict[str, Any]:
    job, asset, root, report = await checked(db, claim)
    with cache(settings) as cache_fd, file_lock(cache_fd, ".prepare.lock"):
        # A flushed receipt permits retry after worker death, without converting again.
        try:
            receipt = open_file(cache_fd, f"{job.id.hex}.json")
        except FileNotFoundError:
            receipt = None
        if receipt is not None:
            try:
                if os.fstat(receipt).st_nlink != 1:
                    raise DownloadError("unsafe_playback_cache")
                result = json.loads(os.read(receipt, 32769))
                if result["fingerprint"] != job.fingerprint:
                    raise DownloadError("playback_source_changed")
                for item in [result["media"], *result["subtitles"]]:
                    output = open_output(cache_fd, job, item)
                    try:
                        if await file_digest(output) != item["sha256"]:
                            raise DownloadError("playback_cache_changed")
                    finally:
                        os.close(output)
                await checked(db, claim)
                return dict(result)
            finally:
                os.close(receipt)
        duration = float(report["duration_seconds"])
        audio = selected_audio(report)
        assert audio is not None
        copy_audio = audio["codec"] in {"aac", "mp3", "opus"}
        # A conservative bound for container overhead and optional AAC conversion.
        bound = min(
            settings.playback_cache_bytes, int(asset.size_bytes * 1.15 + duration * 40000 + 1048576)
        )
        await clean_cache(db, cache_fd, claim, bound + 8 * SUBTITLE_LIMIT, settings)
        with Storage(settings).root(root) as root_fd:
            source = open_file(root_fd, asset.relative_name)
        try:
            info = os.fstat(source)
            if (
                info.st_nlink != 1
                or info.st_size != asset.size_bytes
                or await file_digest(source) != asset.sha256
            ):
                raise DownloadError("playback_source_changed")
            streams = (await probe(source))["streams"]
            videos = [s for s in streams if s["codec_type"] == "video"]
            if (
                len(videos) != 1
                or videos[0]["codec_name"] != report["video_codec"]
                or not any(
                    s["codec_type"] == "audio"
                    and s["index"] == audio["index"]
                    and s["codec_name"] == audio["codec"]
                    for s in streams
                )
            ):
                raise DownloadError("playback_source_changed")
            webm = direct_play(report) and report["container"] == "webm"
            suffix = "webm" if webm else "mp4"
            output = open_file(
                cache_fd, f"{job.id.hex}.{suffix}", os.O_RDWR | os.O_CREAT | os.O_EXCL
            )
            try:
                args = [
                    "-map",
                    f"0:{videos[0]['index']}",
                    "-map",
                    f"0:{audio['index']}",
                    "-map_metadata",
                    "-1",
                    "-map_chapters",
                    "-1",
                    "-c:v",
                    "copy",
                    "-c:a",
                    "copy" if copy_audio or webm else "aac",
                    "-threads",
                    "2",
                ]
                if not copy_audio and not webm:
                    args += ["-b:a", "192k"]
                args += ["-f", suffix] + ([] if webm else ["-movflags", "+faststart"])
                await convert(source, output, args, settings.playback_prepare_seconds, bound)
                check = await probe(output)
                if (
                    len(check["streams"]) != 2
                    or [s["codec_type"] for s in check["streams"]] != ["video", "audio"]
                    or check["streams"][0]["codec_name"] != report["video_codec"]
                    or check["streams"][1]["codec_name"]
                    != (audio["codec"] if copy_audio or webm else "aac")
                    or abs(float(check["format"]["duration"]) - duration) > max(2, duration * 0.01)
                ):
                    raise DownloadError("playback_output_mismatch")
                media = {
                    "suffix": suffix,
                    "size": os.fstat(output).st_size,
                    "sha256": await file_digest(output),
                }
            finally:
                os.close(output)
            subtitles: list[dict[str, Any]] = []
            unsupported = 0
            attempted = 0
            for stream in [s for s in streams if s["codec_type"] == "subtitle"]:
                if stream["codec_name"] not in TEXT_SUBTITLES or attempted >= 8:
                    unsupported += 1
                    continue
                attempted += 1
                suffix = f"s{stream['index']}.vtt"
                output = open_file(
                    cache_fd, f"{job.id.hex}.{suffix}", os.O_RDWR | os.O_CREAT | os.O_EXCL
                )
                try:
                    await convert(
                        source,
                        output,
                        [
                            "-map",
                            f"0:{stream['index']}",
                            "-map_metadata",
                            "-1",
                            "-c:s",
                            "webvtt",
                            "-f",
                            "webvtt",
                        ],
                        min(60, settings.playback_prepare_seconds),
                        SUBTITLE_LIMIT,
                    )
                    subtitles.append(
                        {
                            "suffix": suffix,
                            "index": stream["index"],
                            "size": os.fstat(output).st_size,
                            "sha256": await file_digest(output),
                            "language": str(stream.get("tags", {}).get("language", "und"))[:16],
                            "label": str(stream.get("tags", {}).get("title", "Subtitles"))[:100],
                        }
                    )
                except DownloadError:
                    # An unusable subtitle must not replace the selected audio or
                    # prevent otherwise valid video playback.
                    unsupported += 1
                    os.unlink(f"{job.id.hex}.{suffix}", dir_fd=cache_fd)
                finally:
                    os.close(output)
            result = {
                "fingerprint": job.fingerprint,
                "media": media,
                "subtitles": subtitles,
                "unsupported_subtitles": unsupported,
                "audio_index": audio["index"],
                "audio_copied": copy_audio or webm,
            }
            await checked(db, claim)
            receipt = open_file(cache_fd, f"{job.id.hex}.tmp", os.O_WRONLY | os.O_CREAT | os.O_EXCL)
            try:
                write_all(receipt, json.dumps(result).encode())
                os.fsync(receipt)
            finally:
                os.close(receipt)
            os.rename(
                f"{job.id.hex}.tmp", f"{job.id.hex}.json", src_dir_fd=cache_fd, dst_dir_fd=cache_fd
            )
            os.fsync(cache_fd)
            return result
        finally:
            os.close(source)


async def run(db: Database, settings: Settings, claim: Claim) -> dict[str, Any]:
    task = asyncio.create_task(render(db, settings, claim))

    async def guard() -> None:
        while True:
            await asyncio.sleep(2)
            await checked(db, claim)

    watching = asyncio.create_task(guard())
    try:
        async with asyncio.timeout(settings.playback_prepare_seconds):
            done, _ = await asyncio.wait({task, watching}, return_when=asyncio.FIRST_COMPLETED)
            if watching in done:
                await watching
            return await task
    except TimeoutError:
        raise DownloadError("playback_preparation_timeout") from None
    finally:
        for pending in (task, watching):
            pending.cancel()
        await asyncio.gather(task, watching, return_exceptions=True)


async def main(job_id: uuid.UUID, token: uuid.UUID) -> int:
    settings = load_settings()
    db = Database(settings)
    try:
        result = await run(db, settings, Claim(job_id, token, "playback.prepare", {}))
        print(json.dumps({"result": result}))
        return 0
    except Exception as error:
        failure = (
            error
            if isinstance(error, DownloadError)
            else DownloadError("playback_preparation_failed")
        )
        print(json.dumps({"error": failure.code, "retryable": failure.retryable}))
        return 1
    finally:
        await db.close()


if __name__ == "__main__":
    if sys.argv[1] == "exec":
        parent_death(int(sys.argv[2]))
        resource.setrlimit(resource.RLIMIT_FSIZE, (int(sys.argv[3]), int(sys.argv[3])))
        resource.setrlimit(resource.RLIMIT_AS, (2147483648, 2147483648))
        os.execv("/usr/bin/ffmpeg", ["/usr/bin/ffmpeg", *sys.argv[4:]])
    parent_death(int(sys.argv[1]))
    # Same worker runner calling convention; the object ID is the job ID here.
    raise SystemExit(asyncio.run(main(uuid.UUID(sys.argv[3]), uuid.UUID(sys.argv[4]))))
