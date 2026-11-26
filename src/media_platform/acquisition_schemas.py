import uuid
from typing import Literal

from pydantic import Field, field_validator

from media_platform.schemas import Input


class DiscoverySearch(Input):
    query: str = Field(min_length=2, max_length=160)
    provider: Literal["local", "aniliberty"] = "local"

    @field_validator("query")
    @classmethod
    def clean_query(cls, value: str) -> str:
        value = value.strip()
        if len(value) < 2 or any(ord(c) < 32 for c in value) or "://" in value:
            raise ValueError("Enter a title, not a URL")
        return value


class Selection(Input):
    episode_id: uuid.UUID
    candidate_id: uuid.UUID


class ProviderPreview(Input):
    release_id: int = Field(gt=0, le=2147483647)
    torrent_id: int | None = Field(default=None, gt=0, le=2147483647)


class WatchChange(Input):
    version: int = Field(ge=1)
    enabled: bool | None = None
    monitoring_mode: Literal["existing_only", "future_only", "existing_and_future"] | None = None
