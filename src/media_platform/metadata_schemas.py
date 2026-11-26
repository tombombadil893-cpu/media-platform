"""Credential-free metadata settings and bounded, non-executable public snapshots."""

import uuid
from typing import Literal

from pydantic import AwareDatetime, Field, model_validator

from media_platform.catalogue_schemas import ObservationInput, TitleText
from media_platform.integration_config import Connection
from media_platform.schemas import Input


class MetadataSettings(Connection):
    @model_validator(mode="after")
    def no_credential(self) -> MetadataSettings:
        if self.credential_file is not None:
            raise ValueError("Public metadata does not use a credential")
        return self


class MetadataQuery(Input):
    query: str = Field(min_length=2, max_length=120, pattern=r"^[^\x00-\x1f]+$")


class MetadataLookup(Input):
    show_id: int = Field(gt=0, le=2147483647)


class ScheduledEpisode(Input):
    source_episode_id: str = Field(pattern=r"^[0-9]{1,12}$")
    season: int = Field(ge=0, le=1000)
    number: int | None = Field(default=None, ge=1, le=100000)
    name: TitleText | None = None
    air_at: AwareDatetime | None = None


class MetadataDocumentInput(Input):
    observation: ObservationInput
    genres: list[TitleText] = Field(default_factory=list, max_length=30)
    schedule: list[ScheduledEpisode] = Field(default_factory=list, max_length=200)
    attribution: str = Field(min_length=3, max_length=500)
    scope: Literal["first_200_episodes"] = "first_200_episodes"
    truncated: bool = False


class MetadataImport(Input):
    snapshot_id: uuid.UUID
    confirm: Literal[True]


class RetrievalQuery(Input):
    query: str | None = Field(default=None, min_length=2, max_length=120)
    similar_to: uuid.UUID | None = None
    offset: int = Field(default=0, ge=0, le=100000)

    @model_validator(mode="after")
    def one_mode(self) -> RetrievalQuery:
        if (self.query is None) == (self.similar_to is None):
            raise ValueError("Choose plot keywords or a canonical comparison title")
        return self
