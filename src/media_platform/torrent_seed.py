"""Explicit single-file HTTPS seed transport, checked against every v1 piece.

No WebTorrent/WSS, native URL seeds, implicit mirrors, uploads or redirects.
The existing paused completion receipt and verified import journal remain in charge.
"""

import hashlib
import http.client
import os
import time
from typing import Any

from media_platform.http_transfer import connect, network_deadline, response_offset
from media_platform.schedule import Deferred, RateLimiter, allowed, limits
from media_platform.storage import DownloadError, hash_file, open_file, write_all
from media_platform.torrent_meta import Metainfo, decode
from media_platform.torrent_storage import atomic_write, check_files, data_name


async def check_pieces(runner: Any, row: Any, claim: Any, fd: int, meta: Metainfo) -> int:
    hashes = decode(meta.raw)[b"info"][b"pieces"]
    size = os.fstat(fd).st_size
    if size > meta.sizes[0]:
        raise DownloadError("torrent_file_size_mismatch")
    valid = 0
    os.lseek(fd, 0, os.SEEK_SET)
    tick = time.monotonic()
    for index in range(len(hashes) // 20):
        length = min(meta.piece_length, meta.sizes[0] - valid)
        if size - valid < length:
            break
        body = bytearray()
        while len(body) < length:
            data = os.read(fd, length - len(body))
            if not data:
                raise DownloadError("torrent_file_size_mismatch")
            body.extend(data)
        if hashlib.sha1(body).digest() != hashes[index * 20 : (index + 1) * 20]:
            break
        valid += length
        if time.monotonic() - tick > 0.5:
            await runner.downloads.checkpoint(row.id, claim)
            tick = time.monotonic()
    return valid


async def acquire_seed(
    runner: Any,
    row: Any,
    task: Any,
    claim: Any,
    directory: int,
    stage: Any,
    library: Any,
    meta: Metainfo,
    seed: str,
    expires_at: Any,
) -> None:
    if len(meta.sizes) != 1 or task.file_index != 0 or meta.sizes[0] != row.size_bytes:
        raise DownloadError("torrent_https_seed_not_allowed")
    fd = open_file(directory, data_name(0), os.O_RDWR | os.O_CREAT)
    try:
        valid = await check_pieces(runner, row, claim, fd, meta)
        os.ftruncate(fd, valid)
        os.fsync(fd)
        # A complete file is verified entirely offline, including recovery after a
        # crash immediately before the durable completion receipt.
        if valid != row.size_bytes:
            if expires_at.timestamp() <= time.time():
                raise DownloadError("resource_expired")
            if not allowed(runner.settings.download_operations):
                raise Deferred()
            offset = valid if row.etag else 0
            headers = {"Range": f"bytes={offset}-", "If-Range": row.etag} if offset else {}
            connection, response = connect(seed, runner.settings, headers)
            try:
                start, etag = response_offset(
                    response, offset, row.size_bytes, row.etag if offset else None
                )
                os.ftruncate(fd, start)
                os.lseek(fd, start, os.SEEK_SET)
                await runner.downloads.checkpoint(
                    row.id,
                    claim,
                    state="downloading",
                    bytes_downloaded=start,
                    etag=etag,
                    error_code=None,
                )
                hashes = decode(meta.raw)[b"info"][b"pieces"]
                downloaded, tick, checkpoint_bytes = start, time.monotonic(), start
                deadline = time.monotonic() + runner.settings.torrent_attempt_timeout
                limiter = RateLimiter()
                authority_tick = time.monotonic()
                while downloaded < row.size_bytes:
                    piece = bytearray()
                    length = min(meta.piece_length, row.size_bytes - downloaded)
                    while len(piece) < length:
                        if not allowed(runner.settings.download_operations):
                            raise Deferred()
                        if time.monotonic() > deadline:
                            raise DownloadError("torrent_attempt_timeout", True)
                        rate, _ = limits(runner.settings.download_operations)
                        count = min(
                            262144, length - len(piece), max(1, rate // 4) if rate else 262144
                        )
                        await limiter.reserve(count, rate)
                        try:
                            with network_deadline(runner.settings.download_socket_timeout):
                                data = response.read1(count)
                        except OSError, http.client.HTTPException:
                            raise DownloadError("download_interrupted", True) from None
                        if not data:
                            raise DownloadError("download_interrupted", True)
                        piece.extend(data)
                        if time.monotonic() - authority_tick >= 0.5:
                            with (
                                runner.downloads.storage.root(stage),
                                runner.downloads.storage.root(library),
                            ):
                                pass
                            check_files(directory, task)
                            await runner.downloads.checkpoint(row.id, claim)
                            authority_tick = time.monotonic()
                    index = downloaded // meta.piece_length
                    if hashlib.sha1(piece).digest() != hashes[index * 20 : (index + 1) * 20]:
                        raise DownloadError("torrent_piece_mismatch")
                    write_all(fd, bytes(piece))
                    downloaded += length
                    now = time.monotonic()
                    if (
                        downloaded == row.size_bytes
                        or now - tick >= 0.5
                        or downloaded - checkpoint_bytes >= 4194304
                    ):
                        with (
                            runner.downloads.storage.root(stage),
                            runner.downloads.storage.root(library),
                        ):
                            pass
                        os.fsync(fd)
                        await runner.downloads.checkpoint(
                            row.id,
                            claim,
                            bytes_downloaded=downloaded,
                            bytes_per_second=int(
                                (downloaded - checkpoint_bytes) / max(now - tick, 0.001)
                            ),
                        )
                        await runner.event("torrent_checkpoint")
                        tick, checkpoint_bytes = now, downloaded
            finally:
                response.close()
                connection.close()
        os.fsync(fd)
        check_files(directory, task)
        actual = hash_file(fd)
        if row.sha256 is not None and row.sha256 != actual:
            raise DownloadError("checksum_mismatch")
        row.sha256 = actual
        atomic_write(directory, "finished", actual.encode("ascii"))
        await runner.stopped(row, claim, valid, 0)
    finally:
        os.close(fd)
