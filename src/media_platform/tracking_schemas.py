import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal
from urllib.parse import urlsplit

from pydantic import AwareDatetime, Field, SecretStr, model_validator

from media_platform.catalogue_schemas import ObservationInput, Reason
from media_platform.planning_schemas import ReleaseMetadata
from media_platform.schemas import Input, Output
from media_platform.torrent_schemas import Peer


class AnimeSelection(Input):
    release_id: int = Field(gt=0)
    torrent_id: int = Field(gt=0)
    episode_id: uuid.UUID
    ordinal: int = Field(ge=1, le=100000)
    info_hash: str = Field(pattern=r"^[a-f0-9]{40}$")
    file_index: int = Field(ge=0, le=1023)
    file_name: str = Field(min_length=1, max_length=1024)
    size_bytes: int = Field(gt=0, le=1099511627776)


class FeedSet(Input):
    adapter: Literal["manifest_v1", "aniliberty_v1"] = "manifest_v1"
    anime_selection: AnimeSelection | None = None
    anime_selections: list[AnimeSelection] = Field(default_factory=list, max_length=200)
    record_id: uuid.UUID
    version: int = Field(default=0, ge=0)
    endpoint: SecretStr = Field(min_length=1, max_length=8192)
    enabled: bool = True
    interval_seconds: int = Field(default=900, ge=60, le=86400)
    permission_basis: Literal["owned", "licensed", "provider_permission"]
    permission_reason: Reason
    permission_reference: str | None = Field(default=None, max_length=500)
    reviewed_at: AwareDatetime
    permission_expires_at: AwareDatetime
    trust_release_metadata: bool = False

    @model_validator(mode="after")
    def permission(self) -> FeedSet:
        if self.anime_selection and self.anime_selections:
            raise ValueError("Use one selection form, not both")
        selections = self.reviewed_selections
        if (self.adapter == "aniliberty_v1") != bool(selections):
            raise ValueError("AniLiberty requires a reviewed episode and torrent file selection")
        if selections:
            keys = [(s.episode_id, s.torrent_id, s.file_index) for s in selections]
            if (
                len(keys) != len(set(keys))
                or len({s.release_id for s in selections}) != 1
                or len({s.torrent_id for s in selections}) > 8
            ):
                raise ValueError(
                    "Choose unique episode/file selections from one release and at most eight torrents"
                )
            episode_numbers: dict[uuid.UUID, int] = {}
            selected_files: dict[tuple[int, int], uuid.UUID] = {}
            for selection in selections:
                if (
                    selection.episode_id in episode_numbers
                    and episode_numbers[selection.episode_id] != selection.ordinal
                ):
                    raise ValueError("One source episode cannot have conflicting ordinals")
                key = (selection.torrent_id, selection.file_index)
                if key in selected_files and selected_files[key] != selection.episode_id:
                    raise ValueError(
                        "One torrent file cannot be mapped to different source episodes"
                    )
                episode_numbers[selection.episode_id] = selection.ordinal
                selected_files[key] = selection.episode_id
        if self.adapter == "aniliberty_v1" and not self.trust_release_metadata:
            raise ValueError("AniLiberty voice evidence requires explicit publisher trust")
        now = datetime.now(UTC)
        if self.reviewed_at > now + timedelta(minutes=5) or not (
            now < self.permission_expires_at <= self.reviewed_at + timedelta(days=366)
        ):
            raise ValueError("Record a current permission review and an expiry within one year")
        if self.permission_reference:
            parsed = urlsplit(self.permission_reference)
            if (
                parsed.scheme != "https"
                or not parsed.hostname
                or parsed.username is not None
                or parsed.password is not None
                or parsed.query
                or parsed.fragment
                or any(ord(c) <= 32 or ord(c) >= 127 for c in self.permission_reference)
            ):
                raise ValueError("Use a public HTTPS evidence URL without credentials or query")
        return self

    @property
    def reviewed_selections(self) -> list[AnimeSelection]:
        return [self.anime_selection] if self.anime_selection else self.anime_selections


class FeedState(Input):
    version: int = Field(ge=1)
    enabled: bool


class FeedView(Output):
    adapter: str = "manifest_v1"
    id: uuid.UUID
    record_id: uuid.UUID
    provider: str
    version: int
    enabled: bool
    interval_seconds: int
    permission_basis: str
    permission_reason: str
    permission_reference: str | None
    reviewed_at: datetime
    permission_expires_at: datetime
    trust_release_metadata: bool
    next_check_at: datetime
    last_checked_at: datetime | None
    last_success_at: datetime | None
    failures: int
    error_code: str | None
    pending_mappings: int


class ManifestRelease(ReleaseMetadata):
    url: SecretStr | None = Field(default=None, max_length=8192)
    url_expires_at: AwareDatetime | None = None
    torrent_metainfo_base64: SecretStr | None = Field(default=None, max_length=349528)
    torrent_peers: list[Peer] = Field(default_factory=list, max_length=100)
    torrent_use_trackers: bool = False
    torrent_expires_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def resource(self) -> ManifestRelease:
        if (self.torrent_metainfo_base64 is None) != (self.torrent_expires_at is None):
            raise ValueError("Torrent metadata requires an expiry")
        if self.torrent_metainfo_base64 and (
            self.protocol != "torrent" or self.availability != "available"
        ):
            raise ValueError("Only available torrent releases can carry torrent resources")
        if not self.torrent_metainfo_base64 and (self.torrent_peers or self.torrent_use_trackers):
            raise ValueError("Torrent peer sources require metainfo")
        if self.torrent_expires_at and self.torrent_expires_at > self.valid_until:
            raise ValueError("Torrent resource validity cannot outlive the release")
        if (self.url is None) != (self.url_expires_at is None):
            raise ValueError("A resource requires both URL and expiry")
        if self.url and (self.protocol != "http" or self.availability != "available"):
            raise ValueError("Only available HTTP releases can carry a resource")
        if self.url_expires_at and self.url_expires_at > self.valid_until:
            raise ValueError("Resource validity cannot outlive the release")
        return self


class Manifest(Input):
    schema_version: Literal[1]
    observation: ObservationInput
    releases: list[ManifestRelease] = Field(default_factory=list, max_length=200)

    @model_validator(mode="after")
    def identities(self) -> Manifest:
        keys = [(r.source_episode_id, r.release_id) for r in self.releases]
        known = {e.source_episode_id for e in self.observation.episodes}
        if len(set(keys)) != len(keys) or any(e not in known for e, _ in keys):
            raise ValueError("Releases need unique IDs and an episode in the observation")
        return self


class WatchSet(Input):
    feed_id: uuid.UUID
    title_id: uuid.UUID
    version: int = Field(default=0, ge=0)
    enabled: bool = True
    automatic: bool = False
    notifications: bool = True
    monitoring_mode: Literal["existing_only", "future_only", "existing_and_future"] = (
        "existing_and_future"
    )


class WatchView(Output):
    id: uuid.UUID
    profile_id: uuid.UUID
    feed_id: uuid.UUID
    title_id: uuid.UUID
    record_id: uuid.UUID
    version: int
    enabled: bool
    automatic: bool
    notifications: bool
    next_check_at: datetime
    monitoring_mode: str
    cutoff_at: datetime | None
