"""Private runtime Gemini configuration; never returned with its credential."""

import contextlib
import fcntl
import json
import os
import re
import stat
import uuid
from pathlib import Path
from typing import Any

from pydantic import Field, SecretStr, ValidationError, field_validator

from media_platform.config import Settings
from media_platform.integration_config import GeminiSettings, IntegrationError, credential
from media_platform.schemas import Input
from media_platform.storage import open_directory

NAME = "gemini.json"
INTERNAL = {"credential_file", "runtime_revision", "allow_loopback_http"}
GOOGLE_API_BASE = "https://generativelanguage.googleapis.com/v1beta"


def google_endpoint_repair(previous: str | None, updated: str | None) -> bool:
    """Allow only removing a pasted generateContent suffix at the same Google origin."""
    return bool(
        updated == GOOGLE_API_BASE
        and previous
        and re.fullmatch(
            re.escape(GOOGLE_API_BASE) + r"/models/[A-Za-z0-9_.-]{1,100}:generateContent",
            previous,
        )
    )


class GeminiUpdate(Input):
    revision: str = Field(max_length=64)
    enabled: bool = False
    search_grouping: bool = False
    free_project_confirmed: bool = False
    base_url: str | None = Field(default=None, max_length=2048)
    model: str | None = Field(default=None, max_length=100)
    api_key: SecretStr | None = None
    remove_key: bool = False
    requests_per_day: int = Field(default=50, ge=1, le=1000)
    requests_per_hour: int = Field(default=20, ge=1, le=200)
    min_interval_seconds: int = Field(default=10, ge=1, le=3600)
    max_output_tokens: int = Field(default=512, ge=128, le=2048)
    timeout_seconds: int = Field(default=20, ge=2, le=60)

    @field_validator("api_key")
    @classmethod
    def valid_key(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and not re.fullmatch(
            r"[A-Za-z0-9_.-]{16,200}", value.get_secret_value()
        ):
            raise ValueError("Invalid credential format")
        return value


def location(settings: Settings) -> Path:
    return settings.state_dir / "integrations" / NAME


def read_document(settings: Settings) -> dict[str, Any] | None:
    path = location(settings)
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
                or not 1 <= info.st_size <= 16384
            ):
                raise ValueError
            document = json.loads(os.read(fd, 16385))
        finally:
            os.close(fd)
        if (
            not isinstance(document, dict)
            or set(document) != {"revision", "settings", "api_key"}
            or not re.fullmatch(r"[a-f0-9]{32}", document.get("revision", ""))
            or not isinstance(document["settings"], dict)
            or INTERNAL.intersection(document["settings"])
            or (
                document["api_key"] is not None
                and (
                    not isinstance(document["api_key"], str)
                    or not re.fullmatch(r"[A-Za-z0-9_.-]{16,200}", document["api_key"])
                )
            )
        ):
            raise ValueError
        return document
    except FileNotFoundError:
        return None
    except OSError, ValueError, TypeError:
        raise IntegrationError("gemini_settings_unavailable") from None


def effective(settings: Settings) -> GeminiSettings:
    document = read_document(settings)
    if document is None:
        return settings.gemini.model_copy(deep=True)
    try:
        result = GeminiSettings.model_validate(
            {
                **document["settings"],
                "runtime_revision": document["revision"],
                "credential_file": location(settings) if document["api_key"] else None,
            }
        )
        if result.enabled and not result.free_project_confirmed:
            raise ValueError
        return result
    except ValueError:
        raise IntegrationError("gemini_settings_unavailable") from None


def public(settings: Settings) -> dict[str, Any]:
    config = effective(settings)
    has_key = bool(config.credential_file)
    return {
        **config.model_dump(mode="json", exclude=INTERNAL),
        "revision": config.runtime_revision or "native",
        "has_key": has_key,
        "billing_verification": "administrator_confirmation_only",
    }


def unchanged(settings: Settings, snapshot: GeminiSettings) -> bool:
    try:
        return effective(settings) == snapshot
    except IntegrationError:
        return False


def enabled(settings: Settings) -> bool:
    try:
        return effective(settings).enabled
    except IntegrationError:
        return False


def save(settings: Settings, data: GeminiUpdate) -> dict[str, Any]:
    """Caller holds fresh administrator authority and the AssistantControl lock.

    Atomic file replacement is the durable settings commit. A crash before SQL
    invalidation commits is fenced by per-request configuration snapshots.
    """
    root = open_directory(settings.state_dir)
    try:
        try:
            os.mkdir("integrations", mode=0o700, dir_fd=root)
            os.fsync(root)
        except FileExistsError:
            pass
        directory = os.open(
            "integrations", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root
        )
    finally:
        os.close(root)
    lock = -1
    temporary = ".gemini-" + uuid.uuid4().hex
    try:
        info = os.fstat(directory)
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise IntegrationError("gemini_settings_unavailable")
        lock = os.open(
            "gemini.lock",
            os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,
            0o600,
            dir_fd=directory,
        )
        info = os.fstat(lock)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
        ):
            raise IntegrationError("gemini_settings_unavailable")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise IntegrationError("gemini_settings_busy") from None
        previous = effective(settings)
        if data.revision != (previous.runtime_revision or "native"):
            raise IntegrationError("gemini_settings_conflict")
        config = GeminiSettings.model_validate(
            data.model_dump(exclude={"revision", "api_key", "remove_key"})
        )
        key = data.api_key.get_secret_value() if data.api_key else None
        if data.remove_key and key:
            raise IntegrationError("gemini_key_conflict")
        if (
            previous.base_url != config.base_url
            and previous.credential_file
            and not key
            and not data.remove_key
            and not google_endpoint_repair(previous.base_url, config.base_url)
        ):
            raise IntegrationError("gemini_endpoint_requires_new_key")
        if not key and not data.remove_key and previous.credential_file:
            key = credential(previous.model_copy(update={"enabled": True}))
        if config.enabled and (
            not config.free_project_confirmed or not config.model or not config.base_url or not key
        ):
            raise IntegrationError("gemini_free_configuration_required")
        document = {
            "revision": uuid.uuid4().hex,
            "settings": config.model_dump(mode="json", exclude=INTERNAL),
            "api_key": key,
        }
        fd = os.open(
            temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory
        )
        with os.fdopen(fd, "wb") as output:
            output.write(json.dumps(document, ensure_ascii=True).encode("ascii"))
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, NAME, src_dir_fd=directory, dst_dir_fd=directory)
        os.fsync(directory)
        return public(settings)
    except ValidationError:
        raise IntegrationError("gemini_settings_invalid") from None
    except OSError:
        raise IntegrationError("gemini_settings_unavailable") from None
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temporary, dir_fd=directory)
        if lock >= 0:
            os.close(lock)
        os.close(directory)
