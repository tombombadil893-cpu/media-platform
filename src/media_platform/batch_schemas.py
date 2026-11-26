import uuid
from typing import Literal

from pydantic import Field, model_validator

from media_platform.schemas import Input


class BatchCreate(Input):
    profile_id: uuid.UUID
    title_id: uuid.UUID
    scope: Literal["episodes", "season", "title"]
    season: int | None = Field(default=None, ge=1, le=1000)
    episode_ids: list[uuid.UUID] = Field(default_factory=list, max_length=200)
    mode: Literal["manual", "assisted", "automatic"] = "assisted"
    candidates: dict[uuid.UUID, uuid.UUID] = Field(default_factory=dict, max_length=200)
    skip_episode_ids: list[uuid.UUID] = Field(default_factory=list, max_length=200)

    @model_validator(mode="after")
    def selection(self) -> BatchCreate:
        if (self.scope == "episodes") != bool(self.episode_ids):
            raise ValueError("Explicit episode IDs belong only to episode scope")
        if (self.scope == "season") != (self.season is not None):
            raise ValueError("Season scope requires a season number")
        if len(set(self.episode_ids)) != len(self.episode_ids):
            raise ValueError("Episode IDs must be unique")
        if len(set(self.skip_episode_ids)) != len(self.skip_episode_ids):
            raise ValueError("Skipped episode IDs must be unique")
        if self.mode == "automatic" and self.candidates:
            raise ValueError("Automatic batches select by policy")
        return self


class BatchExecute(Input):
    version: int = Field(ge=1)
    resources: dict[uuid.UUID, uuid.UUID] = Field(default_factory=dict, max_length=200)


class BatchSkip(Input):
    version: int = Field(ge=1)
    episode_id: uuid.UUID
    confirm: Literal[True]
