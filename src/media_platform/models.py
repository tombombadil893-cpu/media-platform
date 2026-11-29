import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Identity:
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


class Created:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AnimeDiscovery(Base):
    __tablename__ = "anime_discovery"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    document: Mapped[dict[str, Any]] = mapped_column(JSONB)
    search_text: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class DiscoveryCache(Base):
    __tablename__ = "discovery_cache"
    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    document: Mapped[dict[str, Any]] = mapped_column(JSONB)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class AnimeSearchPreference(Base):
    __tablename__ = "anime_search_preferences"
    profile_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("profiles.id"), primary_key=True)
    provider: Mapped[str] = mapped_column(String(32))


class User(Identity, Created, Base):
    __tablename__ = "users"
    __table_args__ = (CheckConstraint("role IN ('admin','member')", name="ck_users_role"),)
    username: Mapped[str] = mapped_column(String(64), unique=True)
    password_hash: Mapped[str] = mapped_column(String(512))
    role: Mapped[str] = mapped_column(String(16), default="member")
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class AuthSession(Identity, Created, Base):
    __tablename__ = "auth_sessions"
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Profile(Identity, Created, Base):
    __tablename__ = "profiles"
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    name: Mapped[str] = mapped_column(String(80))
    anime_audio_language: Mapped[str] = mapped_column(String(16), default="ru")
    audio_language: Mapped[str] = mapped_column(String(16), default="en")
    subtitle_language: Mapped[str | None] = mapped_column(String(16))
    version: Mapped[int] = mapped_column(Integer, default=1)


class ProfileMembership(Base):
    __tablename__ = "profile_memberships"
    profile_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("profiles.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )


class AuditEvent(Identity, Created, Base):
    __tablename__ = "audit_events"
    actor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    action: Mapped[str] = mapped_column(String(80), index=True)
    target_id: Mapped[str | None] = mapped_column(String(80))
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


class RateBucket(Base):
    __tablename__ = "rate_buckets"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    hits: Mapped[int] = mapped_column(Integer)


class Job(Identity, Created, Base):
    __tablename__ = "jobs"
    __table_args__ = (
        UniqueConstraint("scope", "idempotency_key", name="uq_jobs_idempotency"),
        CheckConstraint(
            "state IN ('queued','running','succeeded','failed','cancelled')", name="ck_jobs_state"
        ),
        CheckConstraint("attempts >= 0 AND max_attempts BETWEEN 1 AND 10", name="ck_jobs_attempts"),
        CheckConstraint(
            "(state = 'running') = (lease_token IS NOT NULL AND lease_until IS NOT NULL)",
            name="ck_jobs_lease",
        ),
        Index("ix_jobs_claim", "state", "run_after", "priority", "created_at"),
    )
    kind: Mapped[str] = mapped_column(String(80))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    fingerprint: Mapped[str] = mapped_column(String(64))
    scope: Mapped[str] = mapped_column(String(100))
    idempotency_key: Mapped[str] = mapped_column(String(128))
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    state: Mapped[str] = mapped_column(String(16), default="queued")
    priority: Mapped[int] = mapped_column(Integer, default=0)
    run_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    lease_token: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    worker_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error_code: Mapped[str | None] = mapped_column(String(80))


class JobAttempt(Identity, Base):
    __tablename__ = "job_attempts"
    __table_args__ = (UniqueConstraint("job_id", "number", name="uq_job_attempt_number"),)
    job_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), index=True)
    number: Mapped[int] = mapped_column(Integer)
    lease_token: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    outcome: Mapped[str] = mapped_column(String(32), default="running")
    error_code: Mapped[str | None] = mapped_column(String(80))


class WorkerHeartbeat(Base):
    __tablename__ = "worker_heartbeats"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    stopped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CatalogueTitle(Identity, Created, Base):
    __tablename__ = "catalogue_titles"
    __table_args__ = (
        CheckConstraint("kind IN ('anime','movie','tv')", name="ck_title_kind"),
        CheckConstraint(
            "format IN ('series','movie','ova','ona','special')", name="ck_title_format"
        ),
    )
    name: Mapped[str] = mapped_column(String(300))
    normalized: Mapped[str] = mapped_column(String(600), index=True)
    kind: Mapped[str] = mapped_column(String(16))
    format: Mapped[str] = mapped_column(String(16))
    year: Mapped[int | None] = mapped_column(Integer)
    version: Mapped[int] = mapped_column(Integer, default=1)


class TitleAlias(Identity, Created, Base):
    __tablename__ = "title_aliases"
    __table_args__ = (
        UniqueConstraint("title_id", "normalized", "language", name="uq_title_alias"),
        Index(
            "ix_alias_trigram",
            "normalized",
            postgresql_using="gin",
            postgresql_ops={"normalized": "gin_trgm_ops"},
        ),
    )
    title_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("catalogue_titles.id"), index=True)
    text: Mapped[str] = mapped_column(String(300))
    normalized: Mapped[str] = mapped_column(String(600), index=True)
    language: Mapped[str] = mapped_column(String(16))


class CataloguePart(Identity, Created, Base):
    __tablename__ = "catalogue_parts"
    __table_args__ = (
        UniqueConstraint("title_id", "kind", "season", "number", name="uq_catalogue_part"),
        UniqueConstraint("id", "title_id", name="uq_part_title"),
        CheckConstraint(
            "kind IN ('season','cour','movie','ova','ona','special')", name="ck_part_kind"
        ),
        CheckConstraint("season >= 0 AND number > 0", name="ck_part_number"),
    )
    title_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("catalogue_titles.id"), index=True)
    kind: Mapped[str] = mapped_column(String(16))
    season: Mapped[int] = mapped_column(Integer)
    number: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(300))


class CatalogueEpisode(Identity, Created, Base):
    __tablename__ = "catalogue_episodes"
    __table_args__ = (
        ForeignKeyConstraint(
            ["part_id", "title_id"], ["catalogue_parts.id", "catalogue_parts.title_id"]
        ),
        UniqueConstraint("part_id", "number", name="uq_episode_part_number"),
        UniqueConstraint("title_id", "absolute_number", name="uq_episode_absolute"),
        CheckConstraint(
            "number > 0 AND (absolute_number IS NULL OR absolute_number > 0)",
            name="ck_episode_number",
        ),
    )
    title_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("catalogue_titles.id"), index=True)
    part_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    number: Mapped[int] = mapped_column(Integer)
    absolute_number: Mapped[int | None] = mapped_column(Integer)
    name: Mapped[str | None] = mapped_column(String(300))


class ExternalIdentity(Identity, Created, Base):
    __tablename__ = "external_identities"
    __table_args__ = (
        UniqueConstraint("namespace", "external_id", name="uq_external_identity"),
        ForeignKeyConstraint(
            ["part_id", "title_id"], ["catalogue_parts.id", "catalogue_parts.title_id"]
        ),
    )
    namespace: Mapped[str] = mapped_column(String(64))
    external_id: Mapped[str] = mapped_column(String(128))
    title_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("catalogue_titles.id"), index=True)
    part_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    version: Mapped[int] = mapped_column(Integer, default=1)
    reason: Mapped[str] = mapped_column(
        String(500), default="Declared during canonical title creation"
    )


class SourceRecord(Identity, Created, Base):
    __tablename__ = "source_records"
    __table_args__ = (UniqueConstraint("provider", "source_id", name="uq_source_record"),)
    provider: Mapped[str] = mapped_column(String(64))
    source_id: Mapped[str] = mapped_column(String(128))
    revision: Mapped[int] = mapped_column(Integer)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    fingerprint: Mapped[str] = mapped_column(String(64))
    identity_fingerprint: Mapped[str] = mapped_column(String(64))


class SourceObservation(Identity, Created, Base):
    __tablename__ = "source_observations"
    __table_args__ = (UniqueConstraint("record_id", "revision", name="uq_source_observation"),)
    record_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("source_records.id"), index=True)
    revision: Mapped[int] = mapped_column(Integer)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)


class MetadataSnapshot(Identity, Created, Base):
    __tablename__ = "metadata_snapshots"
    actor_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("auth_sessions.id"))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    document: Mapped[dict[str, Any]] = mapped_column(JSONB)
    record_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("source_records.id"))


class MetadataDocument(Base):
    __tablename__ = "metadata_documents"
    record_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("source_records.id"), primary_key=True)
    revision: Mapped[int] = mapped_column(Integer)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    document: Mapped[dict[str, Any]] = mapped_column(JSONB)


class TitleMapping(Base):
    __tablename__ = "title_mappings"
    __table_args__ = (
        ForeignKeyConstraint(
            ["part_id", "title_id"], ["catalogue_parts.id", "catalogue_parts.title_id"]
        ),
        CheckConstraint(
            "(state = 'confirmed' AND title_id IS NOT NULL) OR (state = 'rejected' AND title_id IS NULL AND part_id IS NULL)",
            name="ck_title_mapping_state",
        ),
    )
    record_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("source_records.id"), primary_key=True)
    title_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("catalogue_titles.id"), index=True
    )
    part_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    state: Mapped[str] = mapped_column(String(16))
    version: Mapped[int] = mapped_column(Integer)
    identity_fingerprint: Mapped[str] = mapped_column(String(64))
    observation_revision: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(String(500))
    actor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class EpisodeMapping(Base):
    __tablename__ = "episode_mappings"
    record_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("source_records.id"), primary_key=True)
    source_episode_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    episode_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("catalogue_episodes.id"))
    mapping_version: Mapped[int] = mapped_column(Integer)
    episode_fingerprint: Mapped[str] = mapped_column(String(64))
    version: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(String(500))


class SynopsisCandidate(Identity, Created, Base):
    __tablename__ = "synopsis_candidates"
    __table_args__ = (
        UniqueConstraint("record_id", "fingerprint", name="uq_synopsis_content"),
        CheckConstraint(
            "review IN ('pending','verified_english','rejected')", name="ck_synopsis_review"
        ),
    )
    record_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("source_records.id"), index=True)
    fingerprint: Mapped[str] = mapped_column(String(64))
    text: Mapped[str] = mapped_column(Text)
    language: Mapped[str] = mapped_column(String(16))
    attribution: Mapped[str] = mapped_column(String(500))
    last_revision: Mapped[int] = mapped_column(Integer)
    review: Mapped[str] = mapped_column(String(32), default="pending")
    version: Mapped[int] = mapped_column(Integer, default=1)
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DubGroup(Identity, Created, Base):
    __tablename__ = "dub_groups"
    name: Mapped[str] = mapped_column(String(300))
    normalized: Mapped[str] = mapped_column(String(600), unique=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    version: Mapped[int] = mapped_column(Integer, default=1)


class DubAlias(Base):
    __tablename__ = "dub_aliases"
    provider: Mapped[str] = mapped_column(String(64), primary_key=True)
    normalized: Mapped[str] = mapped_column(String(600), primary_key=True)
    label: Mapped[str] = mapped_column(String(300))
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("dub_groups.id"))
    version: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(String(500))


class AcquisitionSource(Base):
    __tablename__ = "acquisition_sources"
    provider: Mapped[str] = mapped_column(String(64), primary_key=True)
    allow_http: Mapped[bool] = mapped_column(Boolean)
    allow_torrent: Mapped[bool] = mapped_column(Boolean)
    requires_seeding: Mapped[bool] = mapped_column(Boolean)
    version: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(String(500))


class ProfilePolicy(Base):
    __tablename__ = "profile_policies"
    profile_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("profiles.id"), primary_key=True)
    scope: Mapped[str] = mapped_column(String(64), primary_key=True)
    title_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("catalogue_titles.id"))
    version: Mapped[int] = mapped_column(Integer)
    rules: Mapped[dict[str, Any]] = mapped_column(JSONB)


class ReleaseCandidate(Identity, Created, Base):
    __tablename__ = "release_candidates"
    __table_args__ = (
        UniqueConstraint(
            "record_id", "source_episode_id", "release_id", name="uq_release_candidate"
        ),
    )
    record_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("source_records.id"), index=True)
    source_episode_id: Mapped[str] = mapped_column(String(128))
    release_id: Mapped[str] = mapped_column(String(128))
    episode_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("catalogue_episodes.id"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    first_available_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    valid_until: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    fingerprint: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    binding: Mapped[dict[str, Any]] = mapped_column(JSONB)


class DownloadPlan(Identity, Created, Base):
    __tablename__ = "download_plans"
    __table_args__ = (
        UniqueConstraint("profile_id", "actor_id", "idempotency_key", name="uq_plan_idempotency"),
        CheckConstraint(
            "state IN ('proposed','authorized','blocked','cancelled','expired','stale')",
            name="ck_plan_state",
        ),
        CheckConstraint("mode IN ('manual','automatic','assisted')", name="ck_plan_mode"),
        CheckConstraint(
            "state NOT IN ('proposed','authorized') OR candidate_id IS NOT NULL",
            name="ck_plan_candidate",
        ),
    )
    profile_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("profiles.id"), index=True)
    actor_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    episode_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("catalogue_episodes.id"))
    candidate_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("release_candidates.id"))
    mode: Mapped[str] = mapped_column(String(16))
    state: Mapped[str] = mapped_column(String(16))
    version: Mapped[int] = mapped_column(Integer, default=1)
    idempotency_key: Mapped[str] = mapped_column(String(128))
    request_fingerprint: Mapped[str] = mapped_column(String(64))
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    token_hash: Mapped[str | None] = mapped_column(String(64))
    token_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    token_session_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("auth_sessions.id"))
    authorized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class StorageRoot(Identity, Created, Base):
    __tablename__ = "storage_roots"
    kind: Mapped[str] = mapped_column(String(16), unique=True)
    path: Mapped[str] = mapped_column(Text, unique=True)
    filesystem_id: Mapped[str] = mapped_column(String(32))
    inode: Mapped[int] = mapped_column(BigInteger)
    marker: Mapped[str] = mapped_column(String(36))


class HttpResource(Identity, Created, Base):
    __tablename__ = "http_resources"
    candidate_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("release_candidates.id"))
    candidate_fingerprint: Mapped[str] = mapped_column(String(64))
    staging_root_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("storage_roots.id"))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    secret_fingerprint: Mapped[str] = mapped_column(String(64))


class LibraryAsset(Identity, Created, Base):
    __tablename__ = "library_assets"
    sha256: Mapped[str] = mapped_column(String(64), unique=True)
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    root_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("storage_roots.id"))
    relative_name: Mapped[str] = mapped_column(String(80), unique=True)
    media_report: Mapped[dict[str, Any]] = mapped_column(JSONB)
    integrity_state: Mapped[str] = mapped_column(
        String(16), default="unchecked", server_default="unchecked"
    )
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LibraryScan(Identity, Created, Base):
    __tablename__ = "library_scans"
    state: Mapped[str] = mapped_column(String(16), default="queued")
    job_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("jobs.id"))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    summary: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    error_code: Mapped[str | None] = mapped_column(String(80))


class TorrentResource(Identity, Created, Base):
    __tablename__ = "torrent_resources"
    candidate_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("release_candidates.id"))
    candidate_fingerprint: Mapped[str] = mapped_column(String(64))
    staging_root_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("storage_roots.id"))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    secret_fingerprint: Mapped[str] = mapped_column(String(64))
    info_hash: Mapped[str] = mapped_column(String(40))
    file_index: Mapped[int] = mapped_column(Integer)
    file_count: Mapped[int] = mapped_column(Integer)
    boundary_bytes: Mapped[int] = mapped_column(BigInteger)
    retired: Mapped[bool] = mapped_column(Boolean, default=False)


class Transfer(Identity, Created, Base):
    __tablename__ = "transfers"
    __table_args__ = (
        CheckConstraint(
            "state IN ('queued','downloading','verifying','importing','paused','cancelled','failed','completed')",
            name="ck_transfer_state",
        ),
        CheckConstraint(
            "bytes_downloaded >= 0 AND bytes_downloaded <= size_bytes AND reservation_bytes >= 0",
            name="ck_transfer_bytes",
        ),
        CheckConstraint(
            "sha256 IS NOT NULL OR (protocol = 'torrent' AND state IN ('queued','downloading','paused','cancelled','failed'))",
            name="ck_transfer_hash_required",
        ),
        CheckConstraint(
            "(protocol = 'http' AND resource_id IS NOT NULL AND torrent_resource_id IS NULL) OR "
            "(protocol = 'torrent' AND resource_id IS NULL AND torrent_resource_id IS NOT NULL)",
            name="ck_transfer_resource_protocol",
        ),
    )
    plan_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("download_plans.id"), unique=True)
    profile_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("profiles.id"), index=True)
    actor_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    protocol: Mapped[str] = mapped_column(String(16), default="http", server_default="http")
    resource_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("http_resources.id"))
    torrent_resource_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("torrent_resources.id")
    )
    staging_root_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("storage_roots.id"))
    library_root_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("storage_roots.id"))
    job_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("jobs.id"))
    asset_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("library_assets.id"))
    state: Mapped[str] = mapped_column(String(16), default="queued")
    version: Mapped[int] = mapped_column(Integer, default=1)
    sha256: Mapped[str | None] = mapped_column(String(64))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    container: Mapped[str] = mapped_column(String(8))
    reservation_bytes: Mapped[int] = mapped_column(BigInteger)
    bytes_downloaded: Mapped[int] = mapped_column(BigInteger, default=0)
    bytes_per_second: Mapped[int] = mapped_column(BigInteger, default=0)
    etag: Mapped[str | None] = mapped_column(String(512))
    error_code: Mapped[str | None] = mapped_column(String(64))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ImportJournal(Created, Base):
    __tablename__ = "import_journals"
    transfer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("transfers.id"), primary_key=True)
    phase: Mapped[str] = mapped_column(String(16))
    relative_name: Mapped[str] = mapped_column(String(80))
    media_report: Mapped[dict[str, Any]] = mapped_column(JSONB)


class TorrentTask(Base):
    __tablename__ = "torrent_tasks"
    transfer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("transfers.id"), primary_key=True)
    info_hash: Mapped[str] = mapped_column(String(40))
    file_index: Mapped[int] = mapped_column(Integer)
    file_count: Mapped[int] = mapped_column(Integer)
    network_complete: Mapped[bool] = mapped_column(Boolean, default=False)
    stopped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cleaned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cleanup_error: Mapped[str | None] = mapped_column(String(64))
    resumed_bytes: Mapped[int] = mapped_column(BigInteger, default=0)
    hash_failures: Mapped[int] = mapped_column(Integer, default=0)


class ProviderBudget(Base):
    __tablename__ = "provider_budgets"
    provider: Mapped[str] = mapped_column(String(64), primary_key=True)
    next_allowed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ProviderFeed(Identity, Created, Base):
    __tablename__ = "provider_feeds"
    __table_args__ = (
        CheckConstraint("interval_seconds >= 60", name="ck_feed_interval"),
        CheckConstraint("version > 0 AND failures >= 0", name="ck_feed_versions"),
    )
    record_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("source_records.id"), unique=True)
    provider: Mapped[str] = mapped_column(String(64), index=True)
    adapter: Mapped[str] = mapped_column(
        String(32), default="manifest_v1", server_default="manifest_v1"
    )
    version: Mapped[int] = mapped_column(Integer, default=1)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    interval_seconds: Mapped[int] = mapped_column(Integer)
    permission_basis: Mapped[str] = mapped_column(String(32))
    permission_reason: Mapped[str] = mapped_column(Text)
    permission_reference: Mapped[str | None] = mapped_column(String(500))
    reviewed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    permission_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    trust_release_metadata: Mapped[bool] = mapped_column(Boolean, default=False)
    staging_root_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("storage_roots.id"))
    endpoint_name: Mapped[str] = mapped_column(String(100))
    endpoint_hash: Mapped[str] = mapped_column(String(64))
    cache_name: Mapped[str | None] = mapped_column(String(100))
    cache_hash: Mapped[str | None] = mapped_column(String(64))
    etag: Mapped[str | None] = mapped_column(String(512))
    last_modified: Mapped[str | None] = mapped_column(String(128))
    next_check_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failures: Mapped[int] = mapped_column(Integer, default=0)
    error_code: Mapped[str | None] = mapped_column(String(64))
    job_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("jobs.id"))
    applied_job_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("jobs.id"))
    pending_mappings: Mapped[int] = mapped_column(Integer, default=0)


class Watch(Identity, Created, Base):
    __tablename__ = "watches"
    __table_args__ = (UniqueConstraint("profile_id", "record_id", name="uq_watch_source"),)
    profile_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("profiles.id"), index=True)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    title_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("catalogue_titles.id"))
    record_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("source_records.id"))
    feed_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("provider_feeds.id"))
    version: Mapped[int] = mapped_column(Integer, default=1)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    automatic: Mapped[bool] = mapped_column(Boolean, default=False)
    notifications: Mapped[bool] = mapped_column(Boolean, default=True)
    monitoring_mode: Mapped[str] = mapped_column(
        String(32), default="existing_and_future", server_default="existing_and_future"
    )
    cutoff_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    baseline: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    next_check_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    job_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("jobs.id"))


class TrackingEpisode(Base):
    __tablename__ = "tracking_episodes"
    watch_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("watches.id"), primary_key=True)
    episode_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("catalogue_episodes.id"), primary_key=True
    )
    status: Mapped[str] = mapped_column(String(32))
    details: Mapped[dict[str, Any]] = mapped_column(JSONB)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Notification(Identity, Created, Base):
    __tablename__ = "notifications"
    __table_args__ = (
        UniqueConstraint("watch_id", "event_key", name="uq_notification_event"),
        Index("ix_notification_inbox", "profile_id", "created_at"),
    )
    profile_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("profiles.id"))
    watch_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("watches.id"))
    event_key: Mapped[str] = mapped_column(String(160))
    kind: Mapped[str] = mapped_column(String(40))
    episode_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("catalogue_episodes.id"))
    details: Mapped[dict[str, Any]] = mapped_column(JSONB)


class TransferNotice(Base):
    __tablename__ = "transfer_notices"
    transfer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("transfers.id"), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(40), primary_key=True)
    notification_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("notifications.id"))


class TitlePreference(Base):
    __tablename__ = "title_preferences"
    profile_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("profiles.id"), primary_key=True)
    title_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("catalogue_titles.id"), primary_key=True)
    saved: Mapped[bool] = mapped_column(Boolean, default=False)
    watched: Mapped[bool] = mapped_column(Boolean, default=False)
    version: Mapped[int] = mapped_column(Integer, default=1)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ViewingProgress(Base):
    __tablename__ = "viewing_progress"
    __table_args__ = (
        CheckConstraint(
            "position_ms >= 0 AND duration_ms > 0 AND version > 0", name="ck_viewing_progress"
        ),
    )
    profile_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("profiles.id"), primary_key=True)
    episode_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("catalogue_episodes.id"), primary_key=True
    )
    position_ms: Mapped[int] = mapped_column(BigInteger, default=0)
    duration_ms: Mapped[int] = mapped_column(BigInteger)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    version: Mapped[int] = mapped_column(Integer, default=1)
    active_session_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))


class PlaybackSession(Identity, Created, Base):
    __tablename__ = "playback_sessions"
    preparation_job_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("jobs.id"), index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    auth_session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("auth_sessions.id"))
    profile_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("profiles.id"))
    episode_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("catalogue_episodes.id"))
    transfer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("transfers.id"))
    device_name: Mapped[str] = mapped_column(String(80))
    state: Mapped[str] = mapped_column(String(16), default="paused")
    duration_ms: Mapped[int] = mapped_column(BigInteger)
    position_ms: Mapped[int] = mapped_column(BigInteger, default=0)
    version: Mapped[int] = mapped_column(Integer, default=1)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class NotificationRead(Base):
    __tablename__ = "notification_reads"
    notification_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("notifications.id"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    read_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DownloadBatch(Identity, Created, Base):
    __tablename__ = "download_batches"
    __table_args__ = (
        UniqueConstraint("profile_id", "actor_id", "idempotency_key", name="uq_batch_idempotency"),
        CheckConstraint(
            "state IN ('proposed','authorized','blocked','executed','cancelled','stale')",
            name="ck_batch_state",
        ),
    )
    profile_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("profiles.id"), index=True)
    actor_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    title_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("catalogue_titles.id"))
    mode: Mapped[str] = mapped_column(String(16))
    state: Mapped[str] = mapped_column(String(16))
    version: Mapped[int] = mapped_column(Integer, default=1)
    request: Mapped[dict[str, Any]] = mapped_column(JSONB)
    request_fingerprint: Mapped[str] = mapped_column(String(64))
    idempotency_key: Mapped[str] = mapped_column(String(128))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    token_hash: Mapped[str | None] = mapped_column(String(64))
    token_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    token_session_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("auth_sessions.id"))
    execution_fingerprint: Mapped[str | None] = mapped_column(String(64))
    sequential: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("false"))
    sequence_suspended: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )


class BatchItem(Base):
    __tablename__ = "batch_items"
    __table_args__ = (
        UniqueConstraint("batch_id", "position", name="uq_batch_position"),
        CheckConstraint("position IS NULL OR position > 0", name="ck_batch_position"),
        Index("ix_batch_items_transfer", "transfer_id"),
    )
    batch_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("download_batches.id"), primary_key=True)
    episode_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("catalogue_episodes.id"), primary_key=True
    )
    plan_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("download_plans.id"))
    plan_version: Mapped[int | None] = mapped_column(Integer)
    disposition: Mapped[str] = mapped_column(String(32))
    transfer_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("transfers.id"))
    position: Mapped[int | None] = mapped_column(Integer)
    order_key: Mapped[list[int] | None] = mapped_column(ARRAY(Integer))
    order_label: Mapped[str | None] = mapped_column(String(400))
    skipped: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))


class TelegramState(Base):
    __tablename__ = "telegram_states"
    bot_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    offset: Mapped[int] = mapped_column(BigInteger, default=0)
    suspended: Mapped[bool] = mapped_column(Boolean, default=False)
    last_poll_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TelegramPairing(Identity, Created, Base):
    __tablename__ = "telegram_pairings"
    bot_key: Mapped[str] = mapped_column(String(64))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    profile_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("profiles.id"))
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("auth_sessions.id"))
    code_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TelegramBinding(Identity, Created, Base):
    __tablename__ = "telegram_bindings"
    __table_args__ = (
        Index(
            "uq_telegram_active_remote",
            "bot_key",
            "remote_id",
            unique=True,
            postgresql_where=text("revoked_at IS NULL"),
        ),
    )
    bot_key: Mapped[str] = mapped_column(ForeignKey("telegram_states.bot_key"))
    remote_id: Mapped[int] = mapped_column(BigInteger)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    profile_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("profiles.id"))
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("auth_sessions.id"))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notice_mode: Mapped[str] = mapped_column(String(16), default="all", server_default="all")
    preference_version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    notice_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    notice_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), default=lambda: uuid.UUID(int=0)
    )


class TelegramEvent(Identity, Created, Base):
    __tablename__ = "telegram_events"
    __table_args__ = (UniqueConstraint("bot_key", "event_key", name="uq_telegram_event"),)
    bot_key: Mapped[str] = mapped_column(ForeignKey("telegram_states.bot_key"))
    event_key: Mapped[str] = mapped_column(String(128))
    binding_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("telegram_bindings.id"))
    kind: Mapped[str] = mapped_column(String(32))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    reply: Mapped[str | None] = mapped_column(Text)
    markup: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    state: Mapped[str] = mapped_column(String(16), default="pending")
    run_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ChatMenu(Identity, Created, Base):
    __tablename__ = "chat_menus"
    event_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("telegram_events.id"), unique=True)
    binding_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("telegram_bindings.id"))
    token_hash: Mapped[str | None] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    options: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    results: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


class AnimeStrategy(Identity, Created, Base):
    __tablename__ = "anime_strategies"
    __table_args__ = (
        UniqueConstraint("profile_id", "title_id", name="uq_anime_strategy_title"),
        CheckConstraint("mode IN ('full','from','watch','single')", name="ck_anime_strategy_mode"),
    )
    profile_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("profiles.id"))
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    title_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("catalogue_titles.id"))
    version: Mapped[int] = mapped_column(Integer, default=1)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    mode: Mapped[str] = mapped_column(String(16))
    start_season: Mapped[int] = mapped_column(Integer, default=1)
    start_cour: Mapped[int] = mapped_column(Integer, default=1)
    start_episode: Mapped[int] = mapped_column(Integer, default=1)
    sources: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    baseline: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    episodes: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    skipped: Mapped[list[str]] = mapped_column(JSONB, default=list)
    requested: Mapped[list[str]] = mapped_column(JSONB, default=list)
    next_check_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_code: Mapped[str | None] = mapped_column(String(64))
    job_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("jobs.id"))


class AnimeReleaseReview(Base):
    __tablename__ = "anime_release_reviews"
    candidate_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("release_candidates.id"), primary_key=True
    )
    strategy_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("anime_strategies.id"))
    candidate_fingerprint: Mapped[str] = mapped_column(String(64))


class AssistantControl(Base):
    __tablename__ = "assistant_control"
    __table_args__ = (CheckConstraint("id = 1", name="ck_assistant_singleton"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    suspended: Mapped[bool] = mapped_column(Boolean, default=False)
    next_allowed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class ChatAction(Identity, Created, Base):
    __tablename__ = "chat_actions"
    __table_args__ = (
        CheckConstraint(
            "state IN ('pending','executed','invalidated')", name="ck_chat_action_state"
        ),
    )
    event_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("telegram_events.id"), unique=True)
    binding_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("telegram_bindings.id"))
    kind: Mapped[str] = mapped_column(String(32))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    snapshot_hash: Mapped[str] = mapped_column(String(64))
    token_hash: Mapped[str | None] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    state: Mapped[str] = mapped_column(String(16), default="pending")
    result: Mapped[str | None] = mapped_column(Text)


class AssistantTurn(Identity, Created, Base):
    __tablename__ = "assistant_turns"
    __table_args__ = (
        UniqueConstraint("profile_id", "actor_id", "idempotency_key", name="uq_assistant_request"),
        CheckConstraint(
            "state IN ('requesting','proposed','failed','uncertain','invalidated')",
            name="ck_assistant_state",
        ),
        Index("ix_assistant_actor_created", "actor_id", "created_at"),
    )
    profile_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("profiles.id"))
    purpose: Mapped[str] = mapped_column(
        String(24), default="navigation", server_default="navigation"
    )
    actor_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("auth_sessions.id"))
    episode_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("catalogue_episodes.id"))
    idempotency_key: Mapped[str] = mapped_column(String(128))
    request_fingerprint: Mapped[str] = mapped_column(String(64))
    state: Mapped[str] = mapped_column(String(16), default="requesting")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    deadline: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    proposal: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    error_code: Mapped[str | None] = mapped_column(String(64))
