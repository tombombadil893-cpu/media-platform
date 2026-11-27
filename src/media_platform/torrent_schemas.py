import uuid
from datetime import UTC, datetime, timedelta

from pydantic import AwareDatetime, Field, SecretStr, model_validator

from media_platform.schemas import Input, Output


class Peer(Input):
    host: str = Field(min_length=2, max_length=45)
    port: int = Field(ge=1, le=65535)


class TorrentInspect(Input):
    metainfo_base64: SecretStr = Field(min_length=4, max_length=349528)


class TorrentResourceCreate(TorrentInspect):
    https_seed: SecretStr | None = Field(default=None, max_length=8192)
    candidate_id: uuid.UUID
    candidate_version: int = Field(ge=1)
    peers: list[Peer] = Field(default_factory=list, max_length=100)
    use_trackers: bool = False
    expires_at: AwareDatetime

    @model_validator(mode="after")
    def expiry(self) -> TorrentResourceCreate:
        if not datetime.now(UTC) < self.expires_at <= datetime.now(UTC) + timedelta(hours=24):
            raise ValueError("Resource expiry must be within 24 hours")
        return self


class TorrentResourceView(Output):
    id: uuid.UUID
    candidate_id: uuid.UUID
    candidate_fingerprint: str
    info_hash: str
    file_index: int
    file_count: int
    expires_at: datetime
    retired: bool


class TorrentTaskView(Output):
    transfer_id: uuid.UUID
    info_hash: str
    file_index: int
    file_count: int
    network_complete: bool
    stopped_at: datetime | None
    cleaned_at: datetime | None
    cleanup_error: str | None
    resumed_bytes: int
    hash_failures: int
