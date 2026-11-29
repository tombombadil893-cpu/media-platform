import os
import tomllib
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict
from sqlalchemy.engine import make_url

from media_platform.integration_config import GeminiSettings, TelegramSettings
from media_platform.metadata_schemas import MetadataSettings
from media_platform.schedule import DownloadOperations


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="MEDIA_", extra="forbid", hide_input_in_errors=True
    )

    database_url: SecretStr = SecretStr(
        "postgresql+psycopg://media-platform@/media_platform?host=/var/run/postgresql"
    )
    api_host: Literal["127.0.0.1", "::1"] = "127.0.0.1"
    api_port: int = Field(default=8765, ge=1024, le=65535)
    docs_enabled: bool = False
    allowed_hosts: list[str] = ["localhost", "127.0.0.1", "[::1]", "media.home.arpa"]
    session_hours: int = Field(default=24, ge=1, le=720)
    login_ip_limit: int = Field(default=30, ge=1, le=1000)
    login_account_limit: int = Field(default=10, ge=1, le=1000)
    api_user_limit: int = Field(default=240, ge=1, le=10000)
    max_body_bytes: int = Field(default=65536, ge=1024, le=1048576)
    worker_poll_seconds: float = Field(default=1, ge=0.05, le=60)
    worker_lease_seconds: int = Field(default=30, ge=3, le=600)
    worker_shutdown_seconds: int = Field(default=10, ge=0, le=120)
    worker_concurrency: int = Field(default=2, ge=1, le=8)
    state_dir: Path = Path("/var/lib/media-platform")
    playback_cache_bytes: int = Field(default=10737418240, ge=1048576, le=1099511627776)
    playback_prepare_seconds: int = Field(default=1800, ge=10, le=14400)
    download_staging_dir: Path = Path("/var/lib/media-platform/staging")
    download_library_dir: Path = Path("/var/lib/media-platform/library")
    download_origins: list[str] = []
    download_allow_loopback_http: bool = False
    download_free_margin_bytes: int = Field(default=1073741824, ge=0)
    download_socket_timeout: float = Field(default=10, ge=1, le=30)
    download_attempt_timeout: int = Field(default=21600, ge=10, le=172800)
    download_verify_timeout: int = Field(default=21600, ge=10, le=86400)
    provider_origins: list[str] = []
    anime_sites: list[Literal["anidub", "anistar", "animevost"]] = []
    anime_catalogue_enabled: bool = False
    provider_allow_loopback_http: bool = False
    provider_timeout_seconds: int = Field(default=20, ge=2, le=60)
    provider_max_bytes: int = Field(default=1048576, ge=1024, le=2097152)
    torrent_enabled: bool = False
    torrent_https_seed_enabled: bool = False
    torrent_allow_public_peers: bool = False
    torrent_allow_loopback_peers: bool = False
    torrent_tracker_origins: list[str] = []
    torrent_allow_http_trackers: bool = False
    torrent_attempt_timeout: int = Field(default=21600, ge=5, le=172800)
    torrent_stall_timeout: int = Field(default=300, ge=3, le=3600)
    torrent_download_limit: int = Field(default=0, ge=0, le=1073741824)
    download_operations: DownloadOperations = Field(default_factory=DownloadOperations)
    telegram: TelegramSettings = Field(default_factory=TelegramSettings)
    gemini: GeminiSettings = Field(default_factory=GeminiSettings)
    metadata: MetadataSettings = Field(default_factory=MetadataSettings)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return env_settings, init_settings, file_secret_settings

    @field_validator("database_url")
    @classmethod
    def postgres_only(cls, value: SecretStr) -> SecretStr:
        try:
            url = make_url(value.get_secret_value())
        except Exception:
            raise ValueError("Invalid database URL") from None
        if url.drivername != "postgresql+psycopg" or not url.database:
            raise ValueError("A PostgreSQL psycopg database URL is required")
        return value

    @field_validator("allowed_hosts")
    @classmethod
    def explicit_hosts(cls, value: list[str]) -> list[str]:
        if not value or any(not host or "*" in host or "/" in host for host in value):
            raise ValueError("Use explicit trusted hostnames without wildcards")
        return value

    @model_validator(mode="after")
    def validate_paths(self) -> Settings:
        if not self.state_dir.is_absolute():
            raise ValueError("state_dir must be absolute")
        for path in (self.download_staging_dir, self.download_library_dir):
            if not path.is_absolute() or ".." in path.parts:
                raise ValueError("Download storage paths must be absolute without parent traversal")
        if (
            self.download_staging_dir == self.download_library_dir
            or self.download_staging_dir in self.download_library_dir.parents
            or self.download_library_dir in self.download_staging_dir.parents
        ):
            raise ValueError("Staging and library must be separate, non-nested roots")
        return self


def load_settings() -> Settings:
    values: dict[str, Any] = {}
    if config_path := os.environ.get("MEDIA_CONFIG"):
        with Path(config_path).open("rb") as source:
            values = tomllib.load(source)
    if credential_dir := os.environ.get("CREDENTIALS_DIRECTORY"):
        credential = Path(credential_dir) / "database-url"
        if credential.is_file() and "database_url" not in values:
            values["database_url"] = credential.read_text(encoding="utf-8").strip()
    return Settings(**values)
