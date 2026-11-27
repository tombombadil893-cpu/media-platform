"""Optional connection settings. Endpoints and personal credentials have no defaults."""

import json
import os
import re
import stat
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class IntegrationError(Exception):
    def __init__(self, code: str, retry_after: int = 0):
        self.code, self.retry_after = code, retry_after
        super().__init__(code)


class Connection(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    enabled: bool = False
    base_url: str | None = Field(default=None, max_length=2048)
    credential_file: Path | None = None
    allow_loopback_http: bool = False

    @field_validator("credential_file")
    @classmethod
    def path(cls, value: Path | None) -> Path | None:
        if value and (not value.is_absolute() or ".." in value.parts):
            raise ValueError("Use an absolute private credential-file path")
        return value

    @model_validator(mode="after")
    def endpoint(self) -> Connection:
        if self.base_url is not None:
            url = urlsplit(self.base_url)
            if (
                not url.hostname
                or url.username is not None
                or url.password is not None
                or url.query
                or url.fragment
                or any(ord(c) <= 32 or ord(c) >= 127 for c in self.base_url)
                or "%" in self.base_url
                or "\\" in self.base_url
                or ".." in url.path.split("/")
                or not (
                    url.scheme == "https"
                    or (
                        self.allow_loopback_http
                        and url.scheme == "http"
                        and url.hostname in {"127.0.0.1", "::1"}
                    )
                )
            ):
                raise ValueError("Use an explicit HTTPS endpoint without credentials or query")
            try:
                url.port
            except ValueError:
                raise ValueError("Invalid endpoint port") from None
            self.base_url = self.base_url.rstrip("/")
        return self


class TelegramSettings(Connection):
    poll_seconds: int = Field(default=20, ge=1, le=25)
    binding_days: int = Field(default=30, ge=1, le=90)


class GeminiSettings(Connection):
    # Internal snapshot of the private, atomically replaced Settings document.
    runtime_revision: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    search_grouping: bool = False
    free_project_confirmed: bool = False
    requests_per_day: int = Field(default=50, ge=1, le=1000)
    model: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_.-]{1,100}$")
    timeout_seconds: int = Field(default=20, ge=2, le=60)
    max_output_tokens: int = Field(default=512, ge=128, le=2048)
    requests_per_hour: int = Field(default=20, ge=1, le=200)
    min_interval_seconds: int = Field(default=10, ge=1, le=3600)


def credential(connection: Connection, *, telegram: bool = False) -> str:
    from media_platform.storage import open_directory

    if not connection.enabled:
        raise IntegrationError("integration_disabled")
    if not connection.base_url or not connection.credential_file:
        raise IntegrationError("integration_not_configured")
    path = connection.credential_file
    try:
        directory = open_directory(path.parent)
        try:
            fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        finally:
            os.close(directory)
        try:
            info = os.fstat(fd)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_nlink != 1
                or info.st_uid != os.getuid()
                or info.st_mode & 0o077
                or not 1
                <= info.st_size
                <= (
                    16384
                    if isinstance(connection, GeminiSettings) and connection.runtime_revision
                    else 1024
                )
            ):
                raise IntegrationError("integration_credential_unsafe")
            value = os.read(fd, 16385).decode("ascii").strip()
        finally:
            os.close(fd)
    except OSError, UnicodeError, ValueError:
        raise IntegrationError("integration_credential_unavailable") from None
    if isinstance(connection, GeminiSettings) and connection.runtime_revision:
        try:
            document = json.loads(value)
            if document["revision"] != connection.runtime_revision:
                raise IntegrationError("gemini_configuration_changed")
            value = document["api_key"]
            if not isinstance(value, str):
                raise ValueError
        except ValueError, TypeError, KeyError:
            raise IntegrationError("integration_credential_invalid") from None
    pattern = r"[0-9]{1,20}:[A-Za-z0-9_-]{20,100}" if telegram else r"[A-Za-z0-9_.-]{16,200}"
    if not re.fullmatch(pattern, value):
        raise IntegrationError("integration_credential_invalid")
    return value


def connection_status(connection: Connection, implemented: bool) -> dict[str, object]:
    state = "disabled"
    if connection.enabled:
        if not implemented:
            state = "not_implemented"
        else:
            try:
                if isinstance(connection, GeminiSettings) and not connection.model:
                    raise IntegrationError("gemini_model_required")
                credential(connection, telegram=isinstance(connection, TelegramSettings))
                state = "configured"
            except IntegrationError as error:
                state = error.code
    return {"enabled": connection.enabled, "implemented": implemented, "state": state}
