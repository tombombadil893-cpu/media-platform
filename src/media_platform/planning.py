import secrets
import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from media_platform.audit import audit
from media_platform.catalogue import (
    Catalogue,
    conflict,
    episode_fingerprint,
    fingerprint,
    lock_key,
    normalize_title,
)
from media_platform.db import Database
from media_platform.errors import AppError
from media_platform.models import (
    AcquisitionSource,
    AuthSession,
    CatalogueEpisode,
    CatalogueTitle,
    DownloadPlan,
    DubAlias,
    DubGroup,
    EpisodeMapping,
    Profile,
    ProfileMembership,
    ProfilePolicy,
    ReleaseCandidate,
    SourceRecord,
    User,
)
from media_platform.planning_schemas import (
    ChallengeResult,
    ConfirmPlan,
    DubAliasSet,
    GroupCreate,
    GroupStatus,
    PlanCreate,
    PlanVersion,
    PolicyRules,
    PolicySet,
    ReleaseInput,
    SourcePermissionSet,
    language_key,
)
from media_platform.policy import evaluate
from media_platform.security import Principal, digest


class Planning:
    def __init__(self, db: Database):
        self.db = db
        self.catalogue = Catalogue(db)

    async def create_group(self, data: GroupCreate, actor: uuid.UUID | None) -> DubGroup:
        normalized = normalize_title(data.name)
        if not normalized:
            raise AppError(422, "invalid_group", "DUB group name must contain letters or numbers.")
        async with self.catalogue.write() as session:
            await lock_key(session, "dub-registry")
            row = DubGroup(name=data.name, normalized=normalized)
            session.add(row)
            await session.flush()
            audit(session, "planning.group_created", actor, row.id)
            return row

    async def group_status(
        self, group_id: uuid.UUID, data: GroupStatus, actor: uuid.UUID | None
    ) -> DubGroup:
        async with self.catalogue.write() as session:
            await lock_key(session, "dub-registry")
            row = await session.get(DubGroup, group_id)
            if row is None:
                raise AppError(404, "not_found", "DUB group not found.")
            if row.version != data.version:
                raise conflict()
            row.active, row.version = data.active, row.version + 1
            audit(
                session,
                "planning.group_status",
                actor,
                group_id,
                active=data.active,
                version=row.version,
            )
            return row

    async def set_alias(self, data: DubAliasSet, actor: uuid.UUID | None) -> DubAlias:
        normalized = normalize_title(data.label)
        if not normalized:
            raise AppError(422, "invalid_group_label", "DUB alias must contain letters or numbers.")
        async with self.catalogue.write() as session:
            await lock_key(session, "dub-registry")
            group = await session.get(DubGroup, data.group_id)
            if group is None or not group.active:
                raise AppError(422, "invalid_group", "An active canonical DUB group is required.")
            row = await session.get(DubAlias, (data.provider, normalized))
            if (row.version if row else 0) != data.version:
                raise conflict()
            if row is None:
                row = DubAlias(provider=data.provider, normalized=normalized)
                session.add(row)
            row.label, row.group_id = data.label, data.group_id
            row.version, row.reason = data.version + 1, data.reason
            audit(
                session,
                "planning.dub_alias_set",
                actor,
                data.group_id,
                provider=data.provider,
                version=row.version,
            )
            return row

    async def set_source(
        self,
        provider: str,
        data: SourcePermissionSet,
        actor: uuid.UUID | None,
        *,
        transaction: AsyncSession | None = None,
    ) -> AcquisitionSource:
        async with self.catalogue.write(transaction) as session:
            await lock_key(session, "acquisition-source|" + provider)
            row = await session.get(AcquisitionSource, provider, with_for_update=True)
            if (row.version if row else 0) != data.version:
                raise conflict()
            if row is None:
                row = AcquisitionSource(provider=provider)
                session.add(row)
            row.allow_http, row.allow_torrent = data.allow_http, data.allow_torrent
            row.requires_seeding, row.reason, row.version = (
                data.requires_seeding,
                data.reason,
                data.version + 1,
            )
            audit(
                session,
                "planning.source_permission_set",
                actor,
                provider=provider,
                version=row.version,
                allow_http=row.allow_http,
                allow_torrent=row.allow_torrent,
            )
            return row

    async def _binding(
        self, session: AsyncSession, record_id: uuid.UUID, source_episode_id: str
    ) -> tuple[SourceRecord, dict[str, Any]]:
        record, mapping, source_episode = await self.catalogue._episode_context(
            session, record_id, source_episode_id, True
        )
        episode_mapping = await session.get(EpisodeMapping, (record_id, source_episode_id))
        if (
            episode_mapping is None
            or episode_mapping.mapping_version != mapping.version
            or episode_mapping.episode_fingerprint != episode_fingerprint(source_episode)
        ):
            raise conflict("episode_mapping_required")
        episode = await session.get(CatalogueEpisode, episode_mapping.episode_id)
        if (
            episode is None
            or episode.title_id != mapping.title_id
            or (mapping.part_id and episode.part_id != mapping.part_id)
        ):
            raise conflict("episode_mapping_required")
        return record, {
            "observation_revision": record.revision,
            "mapping_version": mapping.version,
            "episode_mapping_version": episode_mapping.version,
            "episode_id": str(episode.id),
            "identity_fingerprint": record.identity_fingerprint,
            "episode_fingerprint": episode_mapping.episode_fingerprint,
        }

    async def ingest_release(
        self,
        data: ReleaseInput,
        actor: uuid.UUID | None,
        *,
        transaction: AsyncSession | None = None,
    ) -> ReleaseCandidate:
        payload = data.model_dump(mode="json", exclude={"version"})
        if data.verification_mode == "preverified":
            payload.pop("verification_mode")
        for optional in ("torrent_info_hash", "torrent_file_index"):
            if payload.get(optional) is None:
                payload.pop(optional, None)  # Preserve existing HTTP evidence fingerprints.
        for key in ("audio", "subtitles"):
            payload[key] = sorted(payload[key], key=lambda t: t["track_id"])
        async with self.catalogue.write(transaction) as session:
            record, binding = await self._binding(session, data.record_id, data.source_episode_id)
            for key in ("observation_revision", "mapping_version", "episode_mapping_version"):
                if binding[key] != getattr(data, key):
                    raise conflict("mapping_changed")
            row = await session.scalar(
                select(ReleaseCandidate).where(
                    ReleaseCandidate.record_id == record.id,
                    ReleaseCandidate.source_episode_id == data.source_episode_id,
                    ReleaseCandidate.release_id == data.release_id,
                )
            )
            content_hash = fingerprint({"payload": payload, "binding": binding})
            if row and row.fingerprint == content_hash:
                return row
            # A current, explicitly reviewed mapping may rebind unchanged provider evidence.
            # Do not invent a newer publication time when a cached manifest is replayed.
            local_keys = {"observation_revision", "mapping_version", "episode_mapping_version"}
            unchanged_evidence = row is not None and (
                {k: v for k, v in row.payload.items() if k not in local_keys}
                == {k: v for k, v in payload.items() if k not in local_keys}
            )
            if (row.version if row else 0) != data.version or (
                row
                and (
                    row.observed_at > data.observed_at
                    or (row.observed_at == data.observed_at and not unchanged_evidence)
                )
            ):
                raise conflict("candidate_changed")
            if row is None:
                row = ReleaseCandidate(
                    record_id=record.id,
                    source_episode_id=data.source_episode_id,
                    release_id=data.release_id,
                )
                session.add(row)
            bound_episode = uuid.UUID(binding["episode_id"])
            if row.episode_id and row.episode_id != bound_episode:
                row.first_available_at = None
            row.episode_id = bound_episode
            if data.availability == "available" and row.first_available_at is None:
                with session.no_autoflush:
                    row.first_available_at = (
                        await session.execute(select(func.clock_timestamp()))
                    ).scalar_one()
            row.version, row.observed_at, row.valid_until = (
                data.version + 1,
                data.observed_at,
                data.valid_until,
            )
            row.payload, row.binding, row.fingerprint = payload, binding, content_hash
            await session.flush()
            audit(session, "planning.candidate_observed", actor, row.id, version=row.version)
            return row

    async def profile(
        self, session: AsyncSession, profile_id: uuid.UUID, current: Principal, owner: bool = False
    ) -> Profile:
        if owner:
            # Serialize against account/session revocation, then profile/policy changes.
            user = await session.get(User, current.user.id, with_for_update={"read": True})
            auth = await session.scalar(
                select(AuthSession)
                .where(
                    AuthSession.id == current.session_id,
                    AuthSession.user_id == current.user.id,
                    AuthSession.revoked_at.is_(None),
                    AuthSession.expires_at > func.clock_timestamp(),
                )
                .with_for_update(read=True)
            )
            if user is None or not user.active or auth is None:
                raise AppError(401, "unauthorized", "A valid login session is required.")
        row = await session.get(Profile, profile_id, with_for_update=owner)
        if row is None:
            raise AppError(404, "not_found", "Profile not found.")
        allowed = (
            row.owner_id == current.user.id
            if owner
            else await session.get(ProfileMembership, (profile_id, current.user.id)) is not None
        )
        if not allowed:
            raise AppError(404, "not_found", "Profile not found.")
        return row

    async def _scope(self, session: AsyncSession, scope: str) -> uuid.UUID | None:
        if scope in {"anime", "movie", "tv"}:
            return None
        try:
            if not scope.startswith("title:"):
                raise ValueError
            title_id = uuid.UUID(scope[6:])
            if scope != "title:" + str(title_id):
                raise ValueError
        except ValueError:
            raise AppError(
                422, "invalid_scope", "Use anime, movie, tv, or title:<canonical UUID>."
            ) from None
        await self.catalogue.title(session, title_id)
        return title_id

    async def set_policy(
        self,
        profile_id: uuid.UUID,
        scope: str,
        data: PolicySet,
        current: Principal,
        *,
        existing: AsyncSession | None = None,
    ) -> ProfilePolicy:
        async with self.catalogue.write(existing) as session:
            profile = await self.profile(session, profile_id, current, owner=True)
            title_id = await self._scope(session, scope)
            await lock_key(session, "dub-registry")
            group_ids = [t.group_id for t in data.rules.dub_tiers if t.group_id]
            if data.rules.preferred_group_id:
                group_ids.append(data.rules.preferred_group_id)
            for group_id in group_ids:
                group = await session.get(DubGroup, group_id)
                if group is None or not group.active:
                    raise AppError(422, "invalid_group", "Choose an active canonical DUB group.")
            if (
                data.rules.subtitle_requirement == "required"
                and language_key(data.rules.subtitle_language or profile.subtitle_language) is None
            ):
                raise AppError(
                    422,
                    "subtitle_language_required",
                    "Choose a subtitle language for a required-subtitle policy.",
                )
            row = await session.get(ProfilePolicy, (profile_id, scope))
            if (row.version if row else 0) != data.version:
                raise conflict()
            if row is None:
                row = ProfilePolicy(profile_id=profile_id, scope=scope, title_id=title_id)
                session.add(row)
            row.version, row.rules = data.version + 1, data.rules.model_dump(mode="json")
            audit(
                session,
                "planning.policy_set",
                current.user.id,
                profile_id,
                scope=scope,
                version=row.version,
            )
            return row

    async def effective_policy(
        self, session: AsyncSession, profile: Profile, title: CatalogueTitle
    ) -> dict[str, Any]:
        base = await session.get(ProfilePolicy, (profile.id, title.kind))
        override = await session.get(ProfilePolicy, (profile.id, "title:" + str(title.id)))
        chosen = override or base
        rules = (
            PolicyRules.model_validate(chosen.rules)
            if chosen
            else PolicyRules(audio_mode="any_voice" if title.kind == "anime" else "original_audio")
        )
        policy_values = rules.model_dump(mode="json")
        for key, default in (
            ("dub_tiers", []),
            ("automatic_upgrades", False),
            ("download_priority", 0),
        ):
            if policy_values[key] == default:
                policy_values.pop(key)
        if not rules.allow_deferred_probe:
            policy_values.pop(
                "allow_deferred_probe"
            )  # Preserve previously accepted plan dependencies.
        return {
            "rules": policy_values,
            "scope": chosen.scope if chosen else "built_in",
            "base_version": base.version if base else 0,
            "override_version": override.version if override else 0,
            "profile_version": profile.version,
            "audio_language": language_key(
                rules.audio_language
                or (
                    profile.anime_audio_language
                    if title.kind == "anime"
                    else profile.audio_language
                )
            ),
            "subtitle_language": language_key(rules.subtitle_language or profile.subtitle_language),
        }

    async def _assess(
        self,
        session: AsyncSession,
        candidate_id: uuid.UUID,
        episode_id: uuid.UUID,
        effective: dict[str, Any],
        accepted: bool = False,
    ) -> dict[str, Any]:
        # SourceRecord is always locked before its candidate, matching catalogue updates.
        record_id = await session.scalar(
            select(ReleaseCandidate.record_id).where(ReleaseCandidate.id == candidate_id)
        )
        if record_id is None:
            raise AppError(404, "not_found", "Release candidate not found.")
        record, _ = await self.catalogue.snapshot(session, record_id, lock=True)
        candidate = await session.get(ReleaseCandidate, candidate_id, populate_existing=True)
        assert candidate is not None
        hard = []
        current_binding = None
        try:
            _, current_binding = await self._binding(
                session, record.id, candidate.source_episode_id
            )
        except AppError:
            hard.append("identity_unconfirmed")
        if current_binding != candidate.binding:
            hard.append("mapping_changed")
        if candidate.episode_id != episode_id:
            hard.append("episode_mismatch")
        release = ReleaseInput.model_validate(candidate.payload)
        now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
        if record.provider == "aniliberty" and release.verification_mode == "torrent_probe":
            from media_platform.models import AnimeReleaseReview, ProviderFeed

            feed = await session.scalar(
                select(ProviderFeed).where(ProviderFeed.record_id == record.id)
            )
            review = await session.get(AnimeReleaseReview, candidate.id) if feed is None else None
            if (
                feed is None
                and (review is None or review.candidate_fingerprint != candidate.fingerprint)
            ) or (
                feed is not None
                and (
                    feed.adapter != "aniliberty_v1"
                    or not feed.enabled
                    or not feed.trust_release_metadata
                    or feed.permission_expires_at <= now
                    or not feed.last_success_at
                    or feed.error_code
                )
            ):
                hard.append("provider_review_or_health_required")
        if not accepted and candidate.valid_until <= now:
            hard.append("candidate_expired")
        source = await session.get(
            AcquisitionSource, record.provider, with_for_update={"read": True}
        )
        permitted = source and (
            source.allow_http if release.protocol == "http" else source.allow_torrent
        )
        if not permitted:
            hard.append("source_not_permitted")
        if release.protocol == "torrent" and source and source.requires_seeding:
            hard.append("seeding_required")
        await lock_key(session, "dub-registry")
        groups = {}
        for track in release.audio:
            if track.group_label:
                alias = await session.get(
                    DubAlias, (record.provider, normalize_title(track.group_label))
                )
                if alias:
                    group = await session.get(DubGroup, alias.group_id)
                    assert group is not None
                    groups[track.track_id] = {
                        "group_id": str(group.id),
                        "name": group.name,
                        "active": group.active,
                        "group_version": group.version,
                        "alias_version": alias.version,
                    }
        rules = PolicyRules.model_validate(effective["rules"])
        first_available = (
            await session.scalar(
                select(func.min(ReleaseCandidate.first_available_at)).where(
                    ReleaseCandidate.episode_id == episode_id
                )
            )
            if rules.audio_mode == "custom_priority"
            else None
        )
        result = evaluate(
            rules,
            release,
            record.provider,
            effective["audio_language"],
            effective["subtitle_language"],
            groups,
            hard,
            max(0, (now - first_available).total_seconds()) if first_available else 0,
        )
        dependencies = {
            "policy": effective,
            "candidate_id": str(candidate.id),
            "candidate_version": candidate.version,
            "candidate_fingerprint": candidate.fingerprint,
            "binding": current_binding,
            "source_permission_version": source.version if source else 0,
            "groups": groups,
        }
        return {
            "candidate_id": str(candidate.id),
            "candidate_version": candidate.version,
            "provider": record.provider,
            "release_id": candidate.release_id,
            "eligible": result.eligible,
            "reasons": result.reasons,
            "audio": result.audio,
            "track_rejections": result.track_rejections,
            "score": result.score,
            **(
                {
                    "dub_preference": {
                        "mode": rules.audio_mode,
                        "rank": result.score[0],
                        "waiting_started_at": first_available.isoformat()
                        if first_available
                        else None,
                    }
                }
                if rules.audio_mode in {"upgrade_later", "custom_priority"}
                else {}
            ),
            "quality": {
                "resolution": release.resolution,
                "video_codec": release.video_codec,
                "hdr": release.hdr,
                "size_bytes": release.size_bytes,
            },
            "protocol": release.protocol,
            **(
                {
                    "pending_checks": [
                        "torrent_piece_integrity",
                        "file_sha256",
                        "audio_stream_binding",
                        "audio_codec",
                        "media_decode",
                    ],
                    "integrity_basis": "bittorrent_v1",
                }
                if release.verification_mode == "torrent_probe"
                else {}
            ),
            **(
                {
                    "torrent": {
                        "info_hash": release.torrent_info_hash,
                        "file_index": release.torrent_file_index,
                    }
                }
                if release.protocol == "torrent"
                else {}
            ),
            "observed_at": candidate.observed_at.isoformat(),
            "valid_until": candidate.valid_until.isoformat(),
            "dependencies": dependencies,
        }

    async def _choices(
        self,
        session: AsyncSession,
        episode_id: uuid.UUID,
        effective: dict[str, Any],
        exact: uuid.UUID | None,
    ) -> list[dict[str, Any]]:
        # Acquire the shared registry lock before any source rows, including multi-source plans.
        await lock_key(session, "dub-registry")
        if exact:
            ids = [exact]
        else:
            ids = list(
                (
                    await session.scalars(
                        select(ReleaseCandidate.id)
                        .where(ReleaseCandidate.episode_id == episode_id)
                        .order_by(ReleaseCandidate.record_id, ReleaseCandidate.id)
                        .limit(201)
                    )
                ).all()
            )
            if len(ids) > 200:
                raise conflict("too_many_candidates")
        choices = [await self._assess(session, cid, episode_id, effective) for cid in ids]
        return sorted(
            choices,
            key=lambda c: (not c["eligible"], c["score"], c["observed_at"], c["candidate_id"]),
        )

    async def preview(
        self, profile_id: uuid.UUID, episode_id: uuid.UUID, current: Principal
    ) -> dict[str, Any]:
        async with self.db.sessions.begin() as session:
            profile = await self.profile(session, profile_id, current)
            episode = await session.get(CatalogueEpisode, episode_id)
            if episode is None:
                raise AppError(404, "not_found", "Episode not found.")
            title = await self.catalogue.title(session, episode.title_id)
            effective = await self.effective_policy(session, profile, title)
            choices = await self._choices(session, episode_id, effective, None)
            return {
                "policy": effective,
                "candidates": choices,
                "execution_status": "explicit_http_execution",
            }

    async def create_plan(self, data: PlanCreate, key: str, current: Principal) -> DownloadPlan:
        async with self.catalogue.write() as session:
            profile = await self.profile(session, data.profile_id, current, owner=True)
            return await self.build_plan(session, profile, data, key, current.user.id)

    async def build_plan(
        self,
        session: AsyncSession,
        profile: Profile,
        data: PlanCreate,
        key: str,
        actor: uuid.UUID,
        *,
        selected_candidate: uuid.UUID | None = None,
    ) -> DownloadPlan:
        # Internal transaction helper. Caller holds the owner/profile authorization locks.
        request_values = data.model_dump(mode="json")
        if selected_candidate is not None:
            request_values["strategy_candidate"] = str(selected_candidate)
        request_hash = fingerprint(request_values)
        previous = await session.scalar(
            select(DownloadPlan).where(
                DownloadPlan.profile_id == profile.id,
                DownloadPlan.actor_id == actor,
                DownloadPlan.idempotency_key == key,
            )
        )
        if previous:
            if previous.request_fingerprint != request_hash:
                raise conflict("idempotency_conflict")
            return previous
        episode = await session.get(CatalogueEpisode, data.episode_id)
        if episode is None:
            raise AppError(404, "not_found", "Episode not found.")
        title = await self.catalogue.title(session, episode.title_id)
        effective = await self.effective_policy(session, profile, title)
        choices = await self._choices(
            session, episode.id, effective, selected_candidate or data.candidate_id
        )
        selected = next((c for c in choices if c["eligible"]), None)
        reasons = []
        if data.mode == "automatic" and not effective["rules"]["automatic_enabled"]:
            reasons.append("automatic_not_enabled")
            selected = None
        if not selected:
            reasons.append("no_eligible_selection")
        now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
        state = (
            "blocked"
            if selected is None
            else "authorized"
            if data.mode == "automatic"
            else "proposed"
        )
        expires = now + timedelta(minutes=15)
        if selected:
            candidate = await session.get(ReleaseCandidate, uuid.UUID(selected["candidate_id"]))
            assert candidate is not None
            expires = min(expires, candidate.valid_until)
            if expires <= now:
                selected, state = None, "blocked"
                reasons.append("candidate_expired")
                expires = now + timedelta(minutes=15)
        row = DownloadPlan(
            profile_id=profile.id,
            actor_id=actor,
            episode_id=episode.id,
            candidate_id=uuid.UUID(selected["candidate_id"]) if selected else None,
            mode=data.mode,
            state=state,
            idempotency_key=key,
            request_fingerprint=request_hash,
            snapshot={
                "policy": effective,
                "selected": selected,
                "candidates": choices,
                "reasons": reasons,
            },
            expires_at=expires,
            authorized_at=now if state == "authorized" else None,
        )
        session.add(row)
        await session.flush()
        audit(
            session,
            "planning.plan_created",
            actor,
            row.id,
            profile_id=str(profile.id),
            mode=data.mode,
            state=state,
        )
        return row

    async def _owned_plan(
        self, session: AsyncSession, plan_id: uuid.UUID, current: Principal
    ) -> tuple[DownloadPlan, Profile]:
        profile_id = await session.scalar(
            select(DownloadPlan.profile_id).where(DownloadPlan.id == plan_id)
        )
        if profile_id is None:
            raise AppError(404, "not_found", "Plan not found.")
        profile = await self.profile(session, profile_id, current, owner=True)
        row = await session.get(DownloadPlan, plan_id, with_for_update=True)
        assert row is not None
        if row.actor_id != current.user.id:
            raise AppError(404, "not_found", "Plan not found.")
        return row, profile

    async def _fresh(
        self, session: AsyncSession, plan: DownloadPlan, profile: Profile
    ) -> str | None:
        await lock_key(session, "dub-registry")
        now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
        failure = None
        if plan.expires_at <= now:
            failure = "expired"
        else:
            episode = await session.get(CatalogueEpisode, plan.episode_id)
            assert episode is not None and plan.candidate_id is not None
            title = await self.catalogue.title(session, episode.title_id)
            effective = await self.effective_policy(session, profile, title)
            assessment = await self._assess(session, plan.candidate_id, episode.id, effective)
            if (
                not assessment["eligible"]
                or assessment["dependencies"] != plan.snapshot["selected"]["dependencies"]
            ):
                failure = "stale"
            checked_at = (await session.execute(select(func.clock_timestamp()))).scalar_one()
            if plan.expires_at <= checked_at:
                failure = "expired"
        if failure:
            plan.token_session_id = None
            plan.state, plan.version, plan.token_hash, plan.token_expires_at = (
                failure,
                plan.version + 1,
                None,
                None,
            )
            audit(session, "planning.plan_invalidated", plan.actor_id, plan.id, state=failure)
        return failure

    async def challenge(
        self, plan_id: uuid.UUID, data: PlanVersion, current: Principal
    ) -> ChallengeResult:
        failure = None
        result = None
        async with self.catalogue.write() as session:
            plan, profile = await self._owned_plan(session, plan_id, current)
            if plan.state != "proposed" or plan.version != data.version:
                raise conflict("plan_not_proposed")
            failure = await self._fresh(session, plan, profile)
            if not failure:
                token = secrets.token_urlsafe(32)
                plan.token_session_id = current.session_id
                now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
                plan.token_hash, plan.token_expires_at = (
                    digest(token),
                    min(plan.expires_at, now + timedelta(minutes=2)),
                )
                plan.version += 1
                audit(
                    session,
                    "planning.confirmation_issued",
                    current.user.id,
                    plan.id,
                    version=plan.version,
                )
                result = ChallengeResult(
                    plan_id=plan.id,
                    version=plan.version,
                    token=token,
                    expires_at=plan.token_expires_at,
                )
        if failure:
            raise conflict("plan_" + failure)
        assert result is not None
        return result

    async def confirm(
        self, plan_id: uuid.UUID, data: ConfirmPlan, current: Principal
    ) -> DownloadPlan:
        failure = None
        async with self.catalogue.write() as session:
            plan, profile = await self._owned_plan(session, plan_id, current)
            failure = await self.confirm_in_transaction(
                session, plan, profile, data.version, digest(data.token.get_secret_value()), current
            )
        if failure:
            raise conflict("plan_" + failure)
        return plan

    async def confirm_in_transaction(
        self,
        session: AsyncSession,
        plan: DownloadPlan,
        profile: Profile,
        version: int,
        token_hash: str,
        current: Principal,
    ) -> str | None:
        # Internal helper: caller holds _owned_plan authorization/locks. Hashes are
        # accepted only from trusted command parsing, never from the public API.
        if plan.state != "proposed" or plan.version != version:
            raise conflict("plan_not_proposed")
        now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
        if (
            plan.token_session_id != current.session_id
            or not plan.token_hash
            or not plan.token_expires_at
            or plan.token_expires_at <= now
            or not secrets.compare_digest(plan.token_hash, token_hash)
        ):
            raise AppError(
                403, "invalid_confirmation", "The confirmation token is invalid or expired."
            )
        failure = await self._fresh(session, plan, profile)
        if failure:
            return failure
        now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
        assert plan.token_expires_at
        if plan.token_expires_at <= now:
            raise AppError(
                403, "invalid_confirmation", "The confirmation token is invalid or expired."
            )
        plan.state, plan.version = "authorized", plan.version + 1
        plan.authorized_at, plan.token_hash, plan.token_expires_at = now, None, None
        plan.token_session_id = None
        audit(session, "planning.plan_authorized", current.user.id, plan.id, version=plan.version)
        return None

    async def cancel(
        self, plan_id: uuid.UUID, data: PlanVersion, current: Principal
    ) -> DownloadPlan:
        async with self.catalogue.write() as session:
            plan, _ = await self._owned_plan(session, plan_id, current)
            if plan.version != data.version:
                raise conflict()
            if plan.state not in {"cancelled", "expired", "stale"}:
                plan.token_session_id = None
                plan.state, plan.version, plan.token_hash, plan.token_expires_at = (
                    "cancelled",
                    plan.version + 1,
                    None,
                    None,
                )
                audit(session, "planning.plan_cancelled", current.user.id, plan.id)
            return plan
