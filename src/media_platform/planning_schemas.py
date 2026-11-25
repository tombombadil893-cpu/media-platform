import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import AwareDatetime, Field, SecretStr, model_validator

from media_platform.catalogue_schemas import ExternalKey, Provider, Reason, TitleText
from media_platform.schemas import Input, Language, Output

Evidence = Literal[
    "unknown", "release_label", "stream_tag", "trusted_metadata", "human_verified", "file_probe"
]
VoiceKind = Literal[
    "unknown", "original", "dub", "professional_dub", "multi_voice", "single_voice", "voice_over"
]
VideoCodec = Literal["h264", "hevc", "av1"]
AudioCodec = Literal["aac", "ac3", "eac3", "dts", "truehd", "flac", "opus", "mp3"]
Resolution = Literal[720, 1080, 2160]
Protocol = Literal["http", "torrent"]


def language_key(value: str | None) -> str | None:
    if value is None:
        return None
    primary = value.lower().split("-")[0]
    if primary in {"und", "mul", "zxx"}:
        return None
    return {"rus": "ru", "eng": "en", "jpn": "ja"}.get(primary, primary)


class GroupCreate(Input):
    name: TitleText


class GroupStatus(Input):
    active: bool
    version: int = Field(ge=1)


class DubAliasSet(Input):
    provider: Provider
    label: TitleText
    group_id: uuid.UUID
    version: int = Field(default=0, ge=0)
    reason: Reason


class SourcePermissionSet(Input):
    allow_http: bool = False
    allow_torrent: bool = False
    requires_seeding: bool = False
    version: int = Field(default=0, ge=0)
    reason: Reason


class AudioTrack(Input):
    track_id: ExternalKey
    stream_index: int | None = Field(default=None, ge=0, le=255)
    language: Language | None = None
    language_evidence: Evidence = "unknown"
    kind: VoiceKind = "unknown"
    kind_evidence: Evidence = "unknown"
    group_label: TitleText | None = None
    group_evidence: Evidence = "unknown"
    codec: AudioCodec | None = None
    codec_evidence: Evidence = "unknown"


class SubtitleTrack(Input):
    track_id: ExternalKey
    stream_index: int | None = Field(default=None, ge=0, le=255)
    language: Language | None = None
    language_evidence: Evidence = "unknown"


class ReleaseMetadata(Input):
    source_episode_id: ExternalKey
    release_id: ExternalKey
    observed_at: AwareDatetime
    valid_until: AwareDatetime
    availability: Literal["announced", "available", "withdrawn"]
    protocol: Protocol
    requires_seeding: bool = False
    content_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    verification_mode: Literal["preverified", "torrent_probe"] = "preverified"
    torrent_info_hash: str | None = Field(default=None, pattern=r"^[a-f0-9]{40}$")
    torrent_file_index: int | None = Field(default=None, ge=0, le=1023)
    container: Literal["mkv", "mp4", "webm"] | None = None
    size_bytes: int | None = Field(default=None, gt=0, le=1099511627776)
    resolution: Resolution | None = None
    video_codec: VideoCodec | None = None
    hdr: Literal["sdr", "hdr"] | None = None
    quality_evidence: Evidence = "unknown"
    audio: list[AudioTrack] = Field(default_factory=list, max_length=32)
    subtitles: list[SubtitleTrack] = Field(default_factory=list, max_length=64)

    @model_validator(mode="after")
    def bounded_observation(self) -> ReleaseMetadata:
        if self.verification_mode == "torrent_probe" and (
            self.protocol != "torrent"
            or not self.torrent_info_hash
            or self.torrent_file_index is None
            or self.content_sha256 is not None
            or len(self.audio) != 1
            or self.audio[0].language_evidence not in {"trusted_metadata", "human_verified"}
        ):
            raise ValueError(
                "Torrent probing requires metainfo identity and one attested audio track"
            )
        if self.observed_at > datetime.now(UTC) + timedelta(minutes=5):
            raise ValueError("Observation cannot be in the future")
        if not self.observed_at < self.valid_until <= self.observed_at + timedelta(hours=24):
            raise ValueError("Validity must end within 24 hours after observation")
        ids = [track.track_id for track in self.audio] + [
            track.track_id for track in self.subtitles
        ]
        if len(ids) != len(set(ids)):
            raise ValueError("Track IDs must be unique")
        return self


class ReleaseInput(ReleaseMetadata):
    record_id: uuid.UUID
    observation_revision: int = Field(ge=1)
    mapping_version: int = Field(ge=1)
    episode_mapping_version: int = Field(ge=1)
    version: int = Field(default=0, ge=0)


class DubTier(Input):
    group_id: uuid.UUID | None = None
    fallback: Literal["any_voice", "multi_voice"] | None = None
    wait_seconds: int = Field(default=0, ge=0, le=2592000)

    @model_validator(mode="after")
    def target(self) -> DubTier:
        if (self.group_id is None) == (self.fallback is None):
            raise ValueError(
                "Each DUB tier needs either a canonical group or an explicit voice fallback"
            )
        return self


class PolicyRules(Input):
    audio_mode: Literal[
        "any_voice",
        "preferred_only",
        "upgrade_later",
        "custom_priority",
        "original_audio",
        "any_audio",
    ]
    audio_language: Language | None = None  # Inherit the profile when omitted.
    preferred_group_id: uuid.UUID | None = None
    dub_tiers: list[DubTier] = Field(default_factory=list, max_length=16)
    automatic_upgrades: bool = False
    download_priority: int = Field(default=0, ge=-100, le=100)
    resolutions: list[Resolution] = Field(default=[1080], min_length=1, max_length=3)
    video_codecs: list[VideoCodec] = Field(
        default=["h264", "hevc", "av1"], min_length=1, max_length=3
    )
    hdr: Literal["sdr_only", "allow", "require"] = "sdr_only"
    audio_codecs: list[AudioCodec] = Field(
        default=["aac", "ac3", "eac3", "flac", "opus"], min_length=1, max_length=8
    )
    max_size_bytes: int = Field(default=10737418240, gt=0, le=1099511627776)
    subtitle_requirement: Literal["optional", "required"] = "optional"
    subtitle_language: Language | None = None  # Inherit the profile when omitted.
    protocols: list[Protocol] = Field(default=["http"], min_length=1, max_length=2)
    allowed_providers: list[Provider] = Field(default_factory=list, max_length=32)
    preferred_providers: list[Provider] = Field(default_factory=list, max_length=32)
    automatic_enabled: bool = False
    allow_deferred_probe: bool = False

    @model_validator(mode="after")
    def valid_policy(self) -> PolicyRules:
        if (self.audio_mode in {"preferred_only", "upgrade_later"}) != (
            self.preferred_group_id is not None
        ):
            raise ValueError("Preferred-only and upgrade-later modes require a canonical DUB group")
        if (self.audio_mode == "custom_priority") != bool(self.dub_tiers):
            raise ValueError("Custom priority requires ordered DUB tiers")
        if self.automatic_upgrades and (
            self.audio_mode not in {"upgrade_later", "custom_priority"}
            or not self.automatic_enabled
        ):
            raise ValueError(
                "Automatic upgrades require an upgrade mode and automatic policy opt-in"
            )
        identities = [(str(t.group_id), t.fallback) for t in self.dub_tiers]
        waits = [t.wait_seconds for t in self.dub_tiers]
        if len(identities) != len(set(identities)) or (
            waits and (waits[0] != 0 or waits != sorted(waits))
        ):
            raise ValueError(
                "DUB tiers must be unique, start immediately and use non-decreasing waits"
            )
        if any(t.fallback is not None for t in self.dub_tiers[:-1]):
            raise ValueError("A voice fallback must be the final priority tier")
        for key in (
            "resolutions",
            "video_codecs",
            "audio_codecs",
            "protocols",
            "allowed_providers",
            "preferred_providers",
        ):
            values = getattr(self, key)
            if len(values) != len(set(values)):
                raise ValueError("Policy preference lists cannot contain duplicates")
        if self.audio_language is not None and language_key(self.audio_language) is None:
            raise ValueError("A known audio language is required")
        return self


class PolicySet(Input):
    version: int = Field(default=0, ge=0)
    rules: PolicyRules


class PlanCreate(Input):
    profile_id: uuid.UUID
    episode_id: uuid.UUID
    mode: Literal["manual", "automatic", "assisted"]
    candidate_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def selection_mode(self) -> PlanCreate:
        if self.mode == "manual" and self.candidate_id is None:
            raise ValueError("Manual mode requires an exact release candidate")
        if self.mode == "automatic" and self.candidate_id is not None:
            raise ValueError("Automatic mode selects by the saved policy")
        return self


class PlanVersion(Input):
    version: int = Field(ge=1)


class ConfirmPlan(PlanVersion):
    token: SecretStr = Field(min_length=43, max_length=43)


class PlanView(Output):
    id: uuid.UUID
    profile_id: uuid.UUID
    episode_id: uuid.UUID
    candidate_id: uuid.UUID | None
    mode: str
    state: str
    version: int
    snapshot: dict
    created_at: datetime
    expires_at: datetime
    authorized_at: datetime | None
    execution_status: Literal["explicit_http_execution", "explicit_torrent_execution"] = (
        "explicit_http_execution"
    )

    @model_validator(mode="after")
    def execution_protocol(self) -> PlanView:
        selected = self.snapshot.get("selected") or {}
        if selected.get("protocol") == "torrent":
            self.execution_status = "explicit_torrent_execution"
        return self


class CandidateView(Output):
    id: uuid.UUID
    record_id: uuid.UUID
    source_episode_id: str
    release_id: str
    episode_id: uuid.UUID
    version: int
    observed_at: datetime
    valid_until: datetime
    payload: dict
    binding: dict


class ChallengeResult(Input):
    plan_id: uuid.UUID
    version: int
    token: str
    expires_at: datetime
