"""Bounded manifest transport. Called only by the dedicated provider child process."""

import http.client
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

from media_platform.config import Settings
from media_platform.http_transfer import _connect, network_deadline, parse_url
from media_platform.storage import DownloadError


class ProviderError(DownloadError):
    def __init__(self, code: str, retry_after: int = 0):
        super().__init__(code)
        self.retry_after = retry_after


@dataclass
class Fetch:
    body: bytes | None
    etag: str | None
    last_modified: str | None


def image_media_type(body: bytes) -> str:
    if body.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if body.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if body.startswith(b"RIFF") and body[8:12] == b"WEBP":
        return "image/webp"
    raise ProviderError("provider_content_type")


def network_settings(settings: Settings) -> Settings:
    return settings.model_copy(
        update={
            "download_origins": settings.provider_origins,
            "download_allow_loopback_http": settings.provider_allow_loopback_http,
            "download_socket_timeout": min(10, settings.provider_timeout_seconds),
        }
    )


def validate_endpoint(value: str, settings: Settings) -> None:
    parse_url(value, network_settings(settings))


def retry_delay(value: str | None) -> int:
    if not value:
        return 0
    if re.fullmatch(r"[0-9]{1,10}", value):
        return int(value)
    try:
        date = parsedate_to_datetime(value)
        if date.tzinfo is None:
            return 0
        return max(0, int((date - datetime.now(UTC)).total_seconds()) + 1)
    except ValueError, TypeError, OverflowError:
        return 0


def fetch(
    value: str,
    settings: Settings,
    etag: str | None,
    modified: str | None,
    *,
    binary: bool = False,
    allow_chunked: bool = False,
    html: bool = False,
    image: bool = False,
) -> Fetch:
    headers = {
        "Accept": "image/jpeg, image/png, image/webp"
        if image
        else "application/x-bittorrent, application/octet-stream"
        if binary
        else "text/html"
        if html
        else "application/json"
    }
    if etag:
        headers["If-None-Match"] = etag
    elif modified:
        headers["If-Modified-Since"] = modified
    connection = None
    try:
        with network_deadline(settings.provider_timeout_seconds):
            connection, response = _connect(value, network_settings(settings), headers)
            if response.status in {429, 503}:
                raise ProviderError(
                    "provider_backoff", retry_delay(response.getheader("Retry-After"))
                )
            if response.status == 304:
                if not etag and not modified:
                    raise ProviderError("unexpected_not_modified")
                return Fetch(None, etag, modified)
            if response.status != 200:
                raise ProviderError("provider_http_rejected")
            types = (
                {"image/jpeg", "image/png", "image/webp"}
                if image
                else {"application/x-bittorrent", "application/octet-stream"}
                if binary
                else {"text/html"}
                if html
                else {"application/json"}
            )
            if response.getheader("Content-Type", "").split(";")[0].strip() not in types:
                raise ProviderError("provider_content_type")
            if response.getheader("Content-Encoding", "identity") != "identity":
                raise ProviderError("provider_encoding")
            # This first adapter has an intentionally strict, length-delimited contract.
            lengths = response.headers.get_all("Content-Length", [])
            chunked = (
                allow_chunked
                and response.getheader("Transfer-Encoding", "").lower() == "chunked"
                and not lengths
            )
            if not chunked and (
                response.getheader("Transfer-Encoding")
                or len(lengths) != 1
                or not re.fullmatch(r"[0-9]{1,10}", lengths[0])
            ):
                raise ProviderError("provider_content_length")
            length = settings.provider_max_bytes if chunked else int(lengths[0])
            if not 1 <= length <= settings.provider_max_bytes:
                raise ProviderError("provider_response_too_large")
            body = response.read(length + 1)
            if len(body) > length:
                raise ProviderError("provider_response_too_large")
            if (not chunked and len(body) != length) or not body:
                raise ProviderError("provider_incomplete_response")
            if (
                image
                and image_media_type(body)
                != response.getheader("Content-Type", "").split(";")[0].strip()
            ):
                raise ProviderError("provider_content_type")
            tag = response.getheader("ETag")
            if tag and not re.fullmatch(r'(W/)?"[\x21\x23-\x7e]{0,500}"', tag):
                tag = None
            modified = response.getheader("Last-Modified")
            if modified:
                try:
                    parsedate_to_datetime(modified)
                    if len(modified) > 128 or any(ord(c) < 32 or ord(c) > 126 for c in modified):
                        modified = None
                except ValueError, TypeError, OverflowError:
                    modified = None
            return Fetch(body, tag, modified)
    except OSError, http.client.HTTPException:
        raise ProviderError("provider_connection_failed") from None
    finally:
        if connection:
            connection.close()
