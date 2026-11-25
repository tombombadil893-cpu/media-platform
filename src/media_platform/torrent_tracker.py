"""Bounded HTTP(S) tracker announces using the app's pinned-address transport."""

import http.client
import ipaddress
import re
import struct
from urllib.parse import quote_from_bytes

from media_platform.config import Settings
from media_platform.http_transfer import _connect, network_deadline
from media_platform.provider_http import retry_delay
from media_platform.storage import DownloadError
from media_platform.torrent_meta import decode, peer_allowed, tracker_settings


def announce(
    url: str,
    info_hash: str,
    peer_id: bytes,
    port: int,
    downloaded: int,
    uploaded: int,
    left: int,
    settings: Settings,
    event: str = "",
) -> tuple[list[tuple[str, int]], int]:
    query = (
        "info_hash="
        + quote_from_bytes(bytes.fromhex(info_hash), safe="")
        + "&peer_id="
        + quote_from_bytes(peer_id, safe="")
        + f"&port={port}&downloaded={downloaded}&uploaded={uploaded}&left={left}&compact=1&numwant=50"
    )
    if event:
        query += "&event=" + event
    target = url + ("&" if "?" in url else "?") + query
    connection = None
    try:
        with network_deadline(settings.download_socket_timeout):
            connection, response = _connect(
                target,
                tracker_settings(settings),
                {},
                allow_public_http=settings.torrent_allow_http_trackers,
            )
            if response.status in {429, 503}:
                return [], max(60, retry_delay(response.getheader("Retry-After")))
            lengths = response.headers.get_all("Content-Length", [])
            if (
                response.status != 200
                or response.getheader("Transfer-Encoding")
                or response.getheader("Content-Encoding", "identity") != "identity"
                or len(lengths) != 1
                or not re.fullmatch(r"[0-9]{1,7}", lengths[0])
                or not 1 <= int(lengths[0]) <= 262144
            ):
                raise DownloadError("torrent_tracker_rejected")
            body = response.read(int(lengths[0]) + 1)
            if len(body) != int(lengths[0]):
                raise DownloadError("torrent_tracker_incomplete")
        result = decode(body)
        if not isinstance(result, dict) or b"failure reason" in result:
            raise DownloadError("torrent_tracker_rejected")
        interval = result.get(b"interval", 1800)
        minimum = result.get(b"min interval", 0)
        if (
            not isinstance(interval, int)
            or not isinstance(minimum, int)
            or max(interval, minimum) > 31536000
        ):
            raise DownloadError("torrent_tracker_interval")
        peers = []
        ipv4, ipv6 = result.get(b"peers", b""), result.get(b"peers6", b"")
        if isinstance(ipv4, list):
            for item in ipv4[:100]:
                if (
                    isinstance(item, dict)
                    and isinstance(item.get(b"ip"), bytes)
                    and isinstance(item.get(b"port"), int)
                ):
                    try:
                        peers.append(
                            (str(ipaddress.ip_address(item[b"ip"].decode("ascii"))), item[b"port"])
                        )
                    except ValueError, UnicodeError:
                        pass
        elif isinstance(ipv4, bytes) and len(ipv4) % 6 == 0:
            for n in range(0, min(len(ipv4), 600), 6):
                peers.append(
                    (
                        str(ipaddress.ip_address(ipv4[n : n + 4])),
                        struct.unpack("!H", ipv4[n + 4 : n + 6])[0],
                    )
                )
        if isinstance(ipv6, bytes) and len(ipv6) % 18 == 0:
            for n in range(0, min(len(ipv6), 1800), 18):
                peers.append(
                    (
                        str(ipaddress.ip_address(ipv6[n : n + 16])),
                        struct.unpack("!H", ipv6[n + 16 : n + 18])[0],
                    )
                )
        return [p for p in peers if peer_allowed(*p, settings)][:100], max(60, interval, minimum)
    except OSError, ValueError, http.client.HTTPException:
        raise DownloadError("torrent_tracker_failed", True) from None
    finally:
        if connection:
            connection.close()
