"""Strict bounded v1 metainfo parsing, independent of the native torrent binding."""

import base64
import hashlib
import ipaddress
import re
from dataclasses import dataclass
from typing import Any

from media_platform.config import Settings
from media_platform.http_transfer import parse_url
from media_platform.storage import DownloadError

MAX_META = 262144


def encode(value: Any) -> bytes:
    if isinstance(value, bytes):
        return str(len(value)).encode() + b":" + value
    if isinstance(value, int):
        return b"i" + str(value).encode() + b"e"
    if isinstance(value, list):
        return b"l" + b"".join(encode(v) for v in value) + b"e"
    if isinstance(value, dict):
        return b"d" + b"".join(encode(k) + encode(value[k]) for k in sorted(value)) + b"e"
    raise DownloadError("invalid_torrent_metadata")


def decode(raw: bytes, maximum: int = MAX_META) -> Any:
    if not 1 <= len(raw) <= maximum:
        raise DownloadError("torrent_metadata_size")
    cursor, nodes = 0, 0

    def read(depth: int = 0) -> Any:
        nonlocal cursor, nodes
        nodes += 1
        if depth > 20 or nodes > 30000 or cursor >= len(raw):
            raise ValueError
        start = raw[cursor : cursor + 1]
        cursor += 1
        if start == b"i":
            end = raw.index(b"e", cursor)
            value = raw[cursor:end]
            if not re.fullmatch(rb"0|-?[1-9][0-9]{0,18}", value):
                raise ValueError
            cursor = end + 1
            return int(value)
        if start in {b"d", b"l"}:
            result: Any = {} if start == b"d" else []
            previous = None
            while raw[cursor : cursor + 1] != b"e":
                key = read(depth + 1)
                if start == b"d":
                    if not isinstance(key, bytes) or (previous is not None and key <= previous):
                        raise ValueError
                    result[key] = read(depth + 1)
                    previous = key
                else:
                    result.append(key)
            cursor += 1
            return result
        cursor -= 1
        end = raw.index(b":", cursor)
        length = raw[cursor:end]
        if not re.fullmatch(rb"0|[1-9][0-9]{0,8}", length):
            raise ValueError
        size = int(length)
        cursor = end + 1 + size
        if cursor > len(raw):
            raise ValueError
        return raw[end + 1 : cursor]

    try:
        result = read()
        if cursor != len(raw):
            raise ValueError
        return result
    except ValueError, IndexError, RecursionError:
        raise DownloadError("invalid_torrent_metadata") from None


@dataclass(frozen=True)
class Metainfo:
    raw: bytes
    info_hash: str
    sizes: list[int]
    piece_length: int
    trackers: list[str]
    names: list[str]


def component(value: Any) -> None:
    if not isinstance(value, bytes) or not value or len(value) > 255:
        raise DownloadError("unsafe_torrent_path")
    try:
        text = value.decode("utf-8")
    except UnicodeError:
        raise DownloadError("unsafe_torrent_path") from None
    if text in {".", ".."} or any(ord(c) < 32 or c in "/\\:" for c in text):
        raise DownloadError("unsafe_torrent_path")


def parse(encoded: str) -> Metainfo:
    try:
        raw = base64.b64decode(encoded, validate=True)
    except ValueError:
        raise DownloadError("invalid_torrent_metadata") from None
    root = decode(raw)
    if not isinstance(root, dict) or not isinstance(root.get(b"info"), dict):
        raise DownloadError("invalid_torrent_metadata")
    info = root[b"info"]
    if b"meta version" in info or b"file tree" in info or b"pieces" not in info:
        raise DownloadError("torrent_v1_required")
    component(info.get(b"name"))
    if b"name.utf-8" in info:
        component(info[b"name.utf-8"])
    files = info.get(b"files")
    if (files is None) == (b"length" not in info):
        raise DownloadError("invalid_torrent_metadata")
    if files is None:
        files = [
            {b"length": info[b"length"], b"path": [info[b"name"]], b"attr": info.get(b"attr", b"")}
        ]
    if not isinstance(files, list) or not 1 <= len(files) <= 1024:
        raise DownloadError("torrent_file_limit")
    sizes, paths, names = [], set(), []
    for file in files:
        if not isinstance(file, dict) or file.get(b"attr", b"") or b"symlink path" in file:
            raise DownloadError("torrent_special_file_unsupported")
        path = file.get(b"path.utf-8", file.get(b"path"))
        if not isinstance(path, list) or not 1 <= len(path) <= 16:
            raise DownloadError("unsafe_torrent_path")
        for part in path:
            component(part)
        # Check both representations, even though all engine names will be generated.
        for part in file.get(b"path", []):
            component(part)
        key = tuple(path)
        if key in paths:
            raise DownloadError("duplicate_torrent_path")
        paths.add(key)
        names.append("/".join(part.decode("utf-8") for part in path))
        size = file.get(b"length")
        if not isinstance(size, int) or not 0 <= size <= 1099511627776:
            raise DownloadError("invalid_torrent_size")
        sizes.append(size)
    piece = info.get(b"piece length")
    hashes = info[b"pieces"]
    if (
        not isinstance(piece, int)
        or not 16384 <= piece <= 16777216
        or piece & (piece - 1)
        or not isinstance(hashes, bytes)
        or not 0 < sum(sizes) <= 1099511627776
        or len(hashes) != ((sum(sizes) + piece - 1) // piece) * 20
    ):
        raise DownloadError("invalid_torrent_pieces")
    trackers = []
    values = [root.get(b"announce")]
    tiers = root.get(b"announce-list", [])
    if not isinstance(tiers, list) or len(tiers) > 32:
        raise DownloadError("torrent_tracker_limit")
    for tier in tiers:
        if not isinstance(tier, list) or len(tier) > 32:
            raise DownloadError("torrent_tracker_limit")
        values.extend(tier)
    for value in values:
        if isinstance(value, bytes) and 0 < len(value) <= 8192:
            try:
                url = value.decode("ascii")
            except UnicodeError:
                continue
            if url not in trackers:
                trackers.append(url)
    if len(trackers) > 32:
        raise DownloadError("torrent_tracker_limit")
    return Metainfo(raw, hashlib.sha1(encode(info)).hexdigest(), sizes, piece, trackers, names)


def inspect(encoded: str) -> dict[str, Any]:
    meta = parse(encoded)
    return {
        "info_hash": meta.info_hash,
        "piece_length": meta.piece_length,
        "total_bytes": sum(meta.sizes),
        "files": [
            {"index": i, "name": name, "size_bytes": meta.sizes[i]}
            for i, name in enumerate(meta.names)
        ],
    }


def peer_allowed(host: str, port: int, settings: Settings) -> bool:
    try:
        ip = ipaddress.ip_address(host)
        return 1 <= port <= 65535 and (
            settings.torrent_allow_loopback_peers
            and ip.is_loopback
            or settings.torrent_allow_public_peers
            and ip.is_global
            and not ip.is_multicast
        )
    except ValueError:
        return False


def tracker_settings(settings: Settings) -> Settings:
    return settings.model_copy(
        update={
            "download_origins": settings.torrent_tracker_origins,
            "download_allow_loopback_http": settings.torrent_allow_loopback_peers,
        }
    )


def permitted_trackers(meta: Metainfo, settings: Settings) -> list[str]:
    result = []
    for url in meta.trackers:
        try:
            parse_url(
                url,
                tracker_settings(settings),
                allow_public_http=settings.torrent_allow_http_trackers,
            )
        except DownloadError:
            continue
        result.append(url)
    return result
