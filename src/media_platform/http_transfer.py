"""Pinned-address HTTP fetches; no proxy environment, redirects or credential logging."""

import http.client
import ipaddress
import re
import signal
import socket
import ssl
from collections.abc import Iterator
from contextlib import contextmanager
from types import FrameType
from urllib.parse import SplitResult, urlsplit

from media_platform.config import Settings
from media_platform.storage import DownloadError


def parse_url(value: str, settings: Settings, *, allow_public_http: bool = False) -> SplitResult:
    try:
        value.encode("ascii")
        parsed = urlsplit(value)
        if any(ord(c) <= 32 or ord(c) >= 127 for c in value) or "\\" in value:
            raise ValueError
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.fragment
        ):
            raise ValueError
        if parsed.port is not None and not 1 <= parsed.port <= 65535:
            raise ValueError
        origin = f"{parsed.scheme}://{parsed.netloc}"
        if origin not in settings.download_origins:
            raise DownloadError("origin_not_allowed")
        if parsed.scheme == "http" and not allow_public_http:
            if (
                not settings.download_allow_loopback_http
                or not ipaddress.ip_address(parsed.hostname).is_loopback
            ):
                raise DownloadError("https_required")
        return parsed
    except ValueError, UnicodeError:
        raise DownloadError("invalid_download_url") from None


@contextmanager
def network_deadline(seconds: float) -> Iterator[None]:
    # The native transfer runner is a dedicated Linux process. Bound DNS, TLS and
    # complete header reads too: per-socket idle timeouts alone permit slow trickles.
    def timeout(signum: int, frame: FrameType | None) -> None:
        raise DownloadError("network_timeout", True)

    previous = signal.signal(signal.SIGALRM, timeout)
    timer = signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, *timer)
        signal.signal(signal.SIGALRM, previous)


def connect(
    value: str, settings: Settings, headers: dict[str, str]
) -> tuple[http.client.HTTPConnection, http.client.HTTPResponse]:
    with network_deadline(settings.download_socket_timeout):
        return _connect(value, settings, headers)


def _connect(
    value: str, settings: Settings, headers: dict[str, str], *, allow_public_http: bool = False
) -> tuple[http.client.HTTPConnection, http.client.HTTPResponse]:
    parsed = parse_url(value, settings, allow_public_http=allow_public_http)
    assert parsed.hostname is not None
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        addresses = socket.getaddrinfo(parsed.hostname, port, type=socket.SOCK_STREAM)
        if not addresses:
            raise DownloadError("dns_unavailable", True)
        for item in addresses:
            ip = ipaddress.ip_address(item[4][0])
            if not ip.is_global and not (settings.download_allow_loopback_http and ip.is_loopback):
                raise DownloadError("network_address_blocked")
        family, socktype, protocol, _, address = addresses[0]
        sock = socket.socket(family, socktype, protocol)
        try:
            sock.settimeout(settings.download_socket_timeout)
            sock.connect(address)  # Connect to the exact validated address; never resolve twice.
            if parsed.scheme == "https":
                context = ssl.create_default_context()
                context.set_alpn_protocols(["http/1.1"])
                sock = context.wrap_socket(sock, server_hostname=parsed.hostname)
            connection = http.client.HTTPConnection(
                parsed.hostname, port, timeout=settings.download_socket_timeout
            )
            connection.sock = sock
            path = parsed.path or "/"
            if parsed.query:
                path += "?" + parsed.query
            connection.request(
                "GET",
                path,
                headers={
                    "Host": (
                        (f"[{parsed.hostname}]" if ":" in parsed.hostname else parsed.hostname)
                        if port == (443 if parsed.scheme == "https" else 80)
                        else parsed.netloc
                    ),
                    "Accept-Encoding": "identity",
                    "Connection": "close",
                    "User-Agent": "MediaPlatform/0.4",
                    **headers,
                },
            )
            response = connection.getresponse()
            return connection, response
        except BaseException:
            sock.close()
            raise
    except ssl.SSLError:
        raise DownloadError("tls_failed") from None
    except OSError, http.client.HTTPException:
        raise DownloadError("connection_failed", True) from None


def response_offset(
    response: http.client.HTTPResponse, offset: int, size: int, etag: str | None
) -> tuple[int, str | None]:
    if response.status in {408, 429, 500, 502, 503, 504}:
        raise DownloadError("http_retryable", True)
    if 300 <= response.status < 400:
        raise DownloadError("redirect_not_allowed")
    if response.status not in {200, 206}:
        raise DownloadError("http_rejected")
    if response.getheader(
        "Content-Encoding", "identity"
    ).lower() != "identity" or response.getheader("Transfer-Encoding"):
        raise DownloadError("unsupported_http_encoding")
    lengths = response.headers.get_all("Content-Length", [])
    if len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,16}", lengths[0]):
        raise DownloadError("invalid_content_length")
    current = response.getheader("ETag")
    if current is not None and not re.fullmatch(r'"[\x21\x23-\x7e]{0,500}"', current):
        current = None  # Weak/invalid tags can never be used to resume.
    if offset and etag != current:
        raise DownloadError("remote_object_changed")
    start = 0
    if response.status == 206:
        if not offset or not etag:
            raise DownloadError("unexpected_partial_response")
        match = re.fullmatch(
            r"bytes ([0-9]+)-([0-9]+)/([0-9]+)", response.getheader("Content-Range", "")
        )
        if not match or tuple(map(int, match.groups())) != (offset, size - 1, size):
            raise DownloadError("invalid_content_range")
        start = offset
    elif response.getheader("Content-Range"):
        raise DownloadError("unexpected_content_range")
    if int(lengths[0]) != size - start:
        raise DownloadError("remote_size_changed")
    return start, current
