import re
import unicodedata
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from pydantic import AfterValidator, AwareDatetime, Field, StringConstraints, model_validator

from media_platform.schemas import Input, Language, Output


def plain_text(value: str) -> str:
    if any(unicodedata.category(c).startswith("C") and c not in "\n\t" for c in value):
        raise ValueError("Control characters are not allowed")
    if re.search(r"<\s*/?\s*[A-Za-z][^>]*>", value):
        raise ValueError("Use plain text, not HTML")
    return value


TitleText = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=300),
    AfterValidator(plain_text),
]
Reason = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=3, max_length=500),
    AfterValidator(plain_text),
]
Provider = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_.-]{1,63}$")]
ExternalKey = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")]
Kind = Literal["anime", "movie", "tv"]
Format = Literal["series", "movie", "ova", "ona", "special"]
PartKind = Literal["season", "cour", "movie", "ova", "ona", "special"]
Year = Annotated[int, Field(ge=1888, le=2200)]


class AliasInput(Input):
    text: TitleText
    language: Language = "und"


class ExternalRef(Input):
    namespace: Provider
    external_id: ExternalKey


class TitleCreate(Input):
    name: TitleText
    kind: Kind
    format: Format
    year: Year | None = None
    aliases: list[AliasInput] = Field(default_factory=list, max_length=40)
    identities: list[ExternalRef] = Field(default_factory=list, max_length=20)
    allow_duplicate: bool = False

    @model_validator(mode="after")
    def compatible_format(self) -> TitleCreate:
        if (self.kind == "movie" and self.format != "movie") or (
            self.kind == "tv" and self.format != "series"
        ):
            raise ValueError("Movie and TV titles require movie and series formats respectively")
        return self


class TitleView(Output):
    id: uuid.UUID
    name: str
    kind: str
    format: str
    year: int | None
    version: int


class PartInput(Input):
    kind: PartKind
    season: int = Field(default=0, ge=0, le=1000)
    number: int = Field(default=1, ge=1, le=1000)

    @model_validator(mode="after")
    def numbering(self) -> PartInput:
        if self.kind in {"season", "cour"}:
            if self.season == 0 or (self.kind == "season" and self.number != 1):
                raise ValueError(
                    "Seasons/cours need a positive season; a whole season uses number 1"
                )
        elif self.season != 0:
            raise ValueError("Movies, OVAs, ONAs and specials use season 0")
        return self


class PartCreate(PartInput):
    name: TitleText


class PartView(Output):
    id: uuid.UUID
    title_id: uuid.UUID
    kind: str
    season: int
    number: int
    name: str


class EpisodeCreate(Input):
    number: int = Field(ge=1, le=100000)
    absolute_number: int | None = Field(default=None, ge=1, le=100000)
    name: TitleText | None = None


class EpisodeView(Output):
    id: uuid.UUID
    part_id: uuid.UUID
    title_id: uuid.UUID
    number: int
    absolute_number: int | None
    name: str | None


class IdentitySet(Input):
    title_id: uuid.UUID
    part_id: uuid.UUID | None = None
    version: int = Field(default=0, ge=0)
    reason: Reason


class SourceEpisode(Input):
    source_episode_id: ExternalKey
    number: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9 ._-]+$")
    kind: Literal["regular", "movie", "ova", "ona", "special"]
    numbering: Literal["local", "absolute", "unknown"] = "unknown"
    name: TitleText | None = None


class SynopsisInput(Input):
    text: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=20, max_length=40000),
        AfterValidator(plain_text),
    ]
    language: Language
    attribution: Reason


class ObservationInput(Input):
    provider: Provider
    source_id: ExternalKey
    observed_at: AwareDatetime
    titles: list[AliasInput] = Field(min_length=1, max_length=40)
    kind: Kind | None = None
    format: Format | None = None
    year: Year | None = None
    part: PartInput | None = None
    identities: list[ExternalRef] = Field(default_factory=list, max_length=20)
    episodes: list[SourceEpisode] = Field(default_factory=list, max_length=200)
    synopses: list[SynopsisInput] = Field(default_factory=list, max_length=4)

    @model_validator(mode="after")
    def valid_snapshot(self) -> ObservationInput:
        if self.observed_at > datetime.now(UTC) + timedelta(minutes=5):
            raise ValueError("Observation timestamp is in the future")
        keys = [e.source_episode_id for e in self.episodes]
        if len(set(keys)) != len(keys):
            raise ValueError("Source episode IDs must be unique in a snapshot")
        namespaces = [i.namespace for i in self.identities]
        if len(set(namespaces)) != len(namespaces):
            raise ValueError("Only one external ID per namespace is allowed")
        return self


class MappingSet(Input):
    state: Literal["confirmed", "rejected"]
    title_id: uuid.UUID | None = None
    part_id: uuid.UUID | None = None
    version: int = Field(default=0, ge=0)
    observation_revision: int = Field(ge=1)
    reason: Reason

    @model_validator(mode="after")
    def target(self) -> MappingSet:
        if self.state == "confirmed" and self.title_id is None:
            raise ValueError("Confirmed mappings need a title")
        if self.state == "rejected" and (self.title_id or self.part_id):
            raise ValueError("Rejected mappings cannot have a target")
        return self


class EpisodeMappingSet(Input):
    episode_id: uuid.UUID
    version: int = Field(default=0, ge=0)
    mapping_version: int = Field(ge=1)
    observation_revision: int = Field(ge=1)
    reason: Reason


class SynopsisReview(Input):
    review: Literal["verified_english", "rejected"]
    version: int = Field(ge=1)


class MatchCandidate(Input):
    title: TitleView
    score: float
    reasons: list[str]


ResolutionStatus = Literal[
    "confirmed",
    "rejected",
    "stale_mapping",
    "external_id",
    "suggested",
    "ambiguous",
    "conflict",
    "unmatched",
]


class Resolution(Input):
    status: ResolutionStatus
    record_id: uuid.UUID
    observation_revision: int
    mapping_version: int = 0
    title_id: uuid.UUID | None = None
    part_id: uuid.UUID | None = None
    candidates: list[MatchCandidate] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)
    truncated: bool = False
