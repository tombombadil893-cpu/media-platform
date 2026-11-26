import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import AwareDatetime, Field, SecretStr, model_validator

from media_platform.schemas import Input, Output


class ResourceCreate(Input):
    candidate_id: uuid.UUID
    candidate_version: int = Field(ge=1)
    url: SecretStr = Field(min_length=1, max_length=8192)
    expires_at: AwareDatetime

    @model_validator(mode="after")
    def expiry(self) -> ResourceCreate:
        now = datetime.now(UTC)
        if not now < self.expires_at <= now + timedelta(hours=24):
            raise ValueError("Resource expiry must be within the next 24 hours")
        return self


class ResourceView(Output):
    id: uuid.UUID
    candidate_id: uuid.UUID
    candidate_fingerprint: str
    expires_at: datetime


class ExecutePlan(Input):
    plan_id: uuid.UUID
    version: int = Field(ge=1)
    resource_id: uuid.UUID


class TransferAction(Input):
    version: int = Field(ge=1)
    action: Literal["pause", "resume", "cancel", "discard_partial"]
    resource_id: uuid.UUID | None = None


class TransferView(Output):
    id: uuid.UUID
    plan_id: uuid.UUID
    profile_id: uuid.UUID
    resource_id: uuid.UUID | None
    torrent_resource_id: uuid.UUID | None = None
    protocol: str = "http"
    job_id: uuid.UUID | None
    asset_id: uuid.UUID | None
    state: str
    version: int
    size_bytes: int
    bytes_downloaded: int
    bytes_per_second: int
    reservation_bytes: int
    error_code: str | None
    created_at: datetime
    completed_at: datetime | None
    attempts: int = 0
    job_state: str | None = None
    waiting_for_episode_id: uuid.UUID | None = None
    waiting_for_label: str | None = None


class AssetView(Output):
    id: uuid.UUID
    sha256: str
    size_bytes: int
    relative_name: str
    media_report: dict
    integrity_state: str = "unchecked"
    checked_at: datetime | None = None
