"""Catalogue identity and matching. External observations are evidence, never executable instructions."""

import hashlib
import json
import unicodedata
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from sqlalchemy import func, or_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from media_platform.audit import audit
from media_platform.catalogue_schemas import (
    AliasInput,
    EpisodeCreate,
    EpisodeMappingSet,
    ExternalRef,
    IdentitySet,
    MappingSet,
    MatchCandidate,
    ObservationInput,
    PartCreate,
    Resolution,
    ResolutionStatus,
    SourceEpisode,
    SynopsisReview,
    TitleCreate,
    TitleView,
)
from media_platform.db import Database
from media_platform.errors import AppError
from media_platform.models import (
    CatalogueEpisode,
    CataloguePart,
    CatalogueTitle,
    EpisodeMapping,
    ExternalIdentity,
    SourceObservation,
    SourceRecord,
    SynopsisCandidate,
    TitleAlias,
    TitleMapping,
)


def normalize_title(value: str) -> str:
    # Do not transliterate or remove season numbers, accents, kana marks or sequel words.
    value = unicodedata.normalize("NFKC", value).casefold()
    normalized = " ".join(
        "".join(
            c if c.isalnum() or unicodedata.category(c).startswith("M") else " " for c in value
        ).split()
    )
    if len(normalized) > 600:
        raise AppError(
            422, "normalized_title_too_long", "Normalized title exceeds the supported length."
        )
    return normalized


def fingerprint(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def episode_fingerprint(value: SourceEpisode) -> str:
    return fingerprint(value.model_dump(exclude={"name"}))


def conflict(code: str = "version_conflict") -> AppError:
    return AppError(
        409, code, "The record changed or conflicts with existing data; refresh and review."
    )


async def lock_key(session: AsyncSession, key: str) -> None:
    number = int.from_bytes(hashlib.sha256(key.encode()).digest()[:8], signed=True)
    await session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": number})


class Catalogue:
    def __init__(self, db: Database):
        self.db = db

    @asynccontextmanager
    async def write(self, existing: AsyncSession | None = None) -> AsyncIterator[AsyncSession]:
        if existing is not None:
            yield existing
            return
        try:
            async with self.db.sessions.begin() as session:
                yield session
        except IntegrityError:
            raise conflict("identity_conflict") from None

    async def title(
        self, session: AsyncSession, title_id: uuid.UUID, lock: bool = False
    ) -> CatalogueTitle:
        result = await session.get(CatalogueTitle, title_id, with_for_update=lock)
        if result is None:
            raise AppError(404, "not_found", "Catalogue title not found.")
        return result

    async def target(
        self, session: AsyncSession, title_id: uuid.UUID, part_id: uuid.UUID | None
    ) -> None:
        await self.title(session, title_id)
        if part_id:
            part = await session.get(CataloguePart, part_id)
            if part is None or part.title_id != title_id:
                raise AppError(422, "invalid_part", "Part does not belong to this title.")

    async def create_title(
        self, data: TitleCreate, actor: uuid.UUID | None, *, transaction: AsyncSession | None = None
    ) -> CatalogueTitle:
        normalized = normalize_title(data.name)
        if not normalized:
            raise AppError(422, "invalid_title", "Title must contain letters or numbers.")
        async with self.write(transaction) as session:
            await lock_key(
                session, "title|" + fingerprint([normalized, data.kind, data.format, data.year])
            )
            duplicate = await session.scalar(
                select(CatalogueTitle.id)
                .where(
                    CatalogueTitle.normalized == normalized,
                    CatalogueTitle.kind == data.kind,
                    CatalogueTitle.format == data.format,
                    CatalogueTitle.year == data.year,
                )
                .limit(1)
            )
            if duplicate and not data.allow_duplicate:
                raise conflict("possible_duplicate")
            title = CatalogueTitle(
                name=data.name,
                normalized=normalized,
                kind=data.kind,
                format=data.format,
                year=data.year,
            )
            session.add(title)
            await session.flush()
            for alias in [AliasInput(text=data.name), *data.aliases]:
                await self._alias(session, title.id, alias)
            for ref in data.identities:
                session.add(ExternalIdentity(title_id=title.id, **ref.model_dump()))
            audit(
                session,
                "catalogue.title_created",
                actor,
                title.id,
                duplicate_allowed=data.allow_duplicate,
            )
            return title

    async def _alias(self, session: AsyncSession, title_id: uuid.UUID, data: AliasInput) -> None:
        normalized = normalize_title(data.text)
        if not normalized:
            raise AppError(422, "invalid_alias", "Alias must contain letters or numbers.")
        await session.execute(
            insert(TitleAlias)
            .values(
                title_id=title_id, text=data.text, normalized=normalized, language=data.language
            )
            .on_conflict_do_nothing(constraint="uq_title_alias")
        )

    async def add_alias(
        self, title_id: uuid.UUID, data: AliasInput, actor: uuid.UUID | None
    ) -> None:
        async with self.write() as session:
            await self.title(session, title_id, lock=True)
            await self._alias(session, title_id, data)
            audit(session, "catalogue.alias_added", actor, title_id)

    async def remove_alias(
        self, title_id: uuid.UUID, alias_id: uuid.UUID, actor: uuid.UUID | None
    ) -> None:
        async with self.write() as session:
            title = await self.title(session, title_id, lock=True)
            alias = await session.get(TitleAlias, alias_id)
            if alias is None or alias.title_id != title_id:
                raise AppError(404, "not_found", "Alias not found.")
            if alias.normalized == title.normalized and alias.language == "und":
                raise conflict("primary_alias")
            await session.delete(alias)
            audit(session, "catalogue.alias_removed", actor, title_id, alias_id=str(alias_id))

    async def set_identity(
        self, ref: ExternalRef, data: IdentitySet, actor: uuid.UUID | None
    ) -> ExternalIdentity:
        async with self.write() as session:
            await lock_key(session, "identity|" + ref.namespace + "|" + ref.external_id)
            await self.target(session, data.title_id, data.part_id)
            row = await session.scalar(
                select(ExternalIdentity)
                .where(
                    ExternalIdentity.namespace == ref.namespace,
                    ExternalIdentity.external_id == ref.external_id,
                )
                .with_for_update()
            )
            if (row.version if row else 0) != data.version:
                raise conflict()
            previous = str(row.title_id) if row else None
            if row is None:
                row = ExternalIdentity(
                    **ref.model_dump(), title_id=data.title_id, part_id=data.part_id, version=1
                )
                session.add(row)
            else:
                row.title_id, row.part_id, row.version = (
                    data.title_id,
                    data.part_id,
                    row.version + 1,
                )
            row.reason = data.reason
            audit(
                session,
                "catalogue.identity_set",
                actor,
                data.title_id,
                previous_title_id=previous,
                version=row.version,
            )
            return row

    async def create_part(
        self,
        title_id: uuid.UUID,
        data: PartCreate,
        actor: uuid.UUID | None,
        *,
        transaction: AsyncSession | None = None,
    ) -> CataloguePart:
        async with self.write(transaction) as session:
            title = await self.title(session, title_id, lock=True)
            permitted = {
                "series": {"season", "cour", "ova", "ona", "special"},
                "movie": {"movie"},
                "ova": {"ova"},
                "ona": {"ona"},
                "special": {"special"},
            }[title.format]
            if data.kind not in permitted or (
                title.kind == "tv" and data.kind not in {"season", "special"}
            ):
                raise AppError(
                    422, "invalid_part_kind", "Part kind is incompatible with the title format."
                )
            if data.kind in {"season", "cour"}:
                opposite = "cour" if data.kind == "season" else "season"
                existing = await session.scalar(
                    select(CataloguePart.id)
                    .where(
                        CataloguePart.title_id == title_id,
                        CataloguePart.season == data.season,
                        CataloguePart.kind == opposite,
                    )
                    .limit(1)
                )
                if existing:
                    raise conflict("season_structure_conflict")
            part = CataloguePart(title_id=title_id, **data.model_dump())
            session.add(part)
            await session.flush()
            audit(session, "catalogue.part_created", actor, part.id, title_id=str(title_id))
            return part

    async def create_episode(
        self,
        part_id: uuid.UUID,
        data: EpisodeCreate,
        actor: uuid.UUID | None,
        *,
        transaction: AsyncSession | None = None,
    ) -> CatalogueEpisode:
        async with self.write(transaction) as session:
            part = await session.get(CataloguePart, part_id, with_for_update=True)
            if part is None:
                raise AppError(404, "not_found", "Part not found.")
            if data.absolute_number is not None and part.kind not in {"season", "cour"}:
                raise AppError(
                    422,
                    "invalid_absolute_number",
                    "Only regular episodes use the title's absolute timeline.",
                )
            if part.kind == "movie" and data.number != 1:
                raise AppError(
                    422, "invalid_movie_number", "A movie part has one item, numbered 1."
                )
            episode = CatalogueEpisode(title_id=part.title_id, part_id=part_id, **data.model_dump())
            session.add(episode)
            await session.flush()
            audit(session, "catalogue.episode_created", actor, episode.id, part_id=str(part_id))
            return episode

    async def ingest(
        self,
        data: ObservationInput,
        actor: uuid.UUID | None,
        *,
        transaction: AsyncSession | None = None,
    ) -> SourceRecord:
        payload = data.model_dump(mode="json", exclude={"observed_at", "provider", "source_id"})
        for key in ("titles", "identities", "episodes", "synopses"):
            payload[key] = sorted(
                payload[key], key=lambda item: json.dumps(item, sort_keys=True, ensure_ascii=False)
            )
        full_hash = fingerprint(payload)
        identity_hash = fingerprint(
            {k: v for k, v in payload.items() if k not in {"episodes", "synopses"}}
        )
        async with self.write(transaction) as session:
            await lock_key(session, f"source|{data.provider}|{data.source_id}")
            record = await session.scalar(
                select(SourceRecord)
                .where(
                    SourceRecord.provider == data.provider, SourceRecord.source_id == data.source_id
                )
                .with_for_update()
            )
            if record and record.fingerprint == full_hash:
                # An identical older replay cannot move the high-water timestamp backwards.
                record.observed_at = max(record.observed_at, data.observed_at)
                return record
            if record and record.observed_at >= data.observed_at:
                raise conflict("stale_observation")
            if record is None:
                record = SourceRecord(
                    provider=data.provider,
                    source_id=data.source_id,
                    revision=1,
                    observed_at=data.observed_at,
                    fingerprint=full_hash,
                    identity_fingerprint=identity_hash,
                )
                session.add(record)
            else:
                record.revision += 1
                record.observed_at = data.observed_at
                record.fingerprint, record.identity_fingerprint = full_hash, identity_hash
            await session.flush()
            session.add(
                SourceObservation(
                    record_id=record.id,
                    revision=record.revision,
                    observed_at=data.observed_at,
                    payload=payload,
                )
            )
            for synopsis in data.synopses:
                content_hash = fingerprint(synopsis.model_dump())
                await session.execute(
                    insert(SynopsisCandidate)
                    .values(
                        record_id=record.id,
                        fingerprint=content_hash,
                        last_revision=record.revision,
                        **synopsis.model_dump(),
                    )
                    .on_conflict_do_update(
                        constraint="uq_synopsis_content", set_={"last_revision": record.revision}
                    )
                )
            audit(session, "catalogue.source_observed", actor, record.id, revision=record.revision)
            return record

    async def snapshot(
        self, session: AsyncSession, record_id: uuid.UUID, lock: bool = False
    ) -> tuple[SourceRecord, dict[str, Any]]:
        record = await session.get(SourceRecord, record_id, with_for_update=lock)
        if record is None:
            raise AppError(404, "not_found", "Source record not found.")
        payload = await session.scalar(
            select(SourceObservation.payload).where(
                SourceObservation.record_id == record_id,
                SourceObservation.revision == record.revision,
            )
        )
        assert payload is not None
        return record, payload

    async def set_mapping(
        self,
        record_id: uuid.UUID,
        data: MappingSet,
        actor: uuid.UUID | None,
        *,
        transaction: AsyncSession | None = None,
    ) -> TitleMapping:
        async with self.write(transaction) as session:
            record, _ = await self.snapshot(session, record_id, lock=True)
            row = await session.get(TitleMapping, record_id)
            if (
                record.revision != data.observation_revision
                or (row.version if row else 0) != data.version
            ):
                raise conflict()
            if data.title_id:
                await self.target(session, data.title_id, data.part_id)
            previous = str(row.title_id) if row and row.title_id else None
            if row is None:
                row = TitleMapping(record_id=record_id)
                session.add(row)
            row.title_id, row.part_id, row.state = data.title_id, data.part_id, data.state
            row.version = data.version + 1
            row.identity_fingerprint = record.identity_fingerprint
            row.observation_revision = record.revision
            row.reason, row.actor_id = data.reason, actor
            audit(
                session,
                "catalogue.mapping_set",
                actor,
                record_id,
                title_id=str(data.title_id) if data.title_id else None,
                part_id=str(data.part_id) if data.part_id else None,
                previous_title_id=previous,
                state=data.state,
                version=row.version,
            )
            return row

    async def _search(
        self, session: AsyncSession, queries: list[str], limit: int = 20
    ) -> tuple[list[MatchCandidate], bool]:
        queries = sorted({normalize_title(q) for q in queries} - {""})
        if not queries:
            return [], False
        scores = [func.similarity(TitleAlias.normalized, q) for q in queries]
        score = func.max(func.greatest(*scores)) if len(scores) > 1 else func.max(scores[0])
        conditions = [
            or_(
                TitleAlias.normalized == q,
                TitleAlias.normalized.bool_op("%")(q),
                TitleAlias.normalized.contains(q, autoescape=True),
            )
            for q in queries
        ]
        rows = (
            await session.execute(
                select(TitleAlias.title_id, score.label("score"))
                .where(or_(*conditions))
                .group_by(TitleAlias.title_id)
                .order_by(score.desc(), TitleAlias.title_id)
                .limit(limit + 1)
            )
        ).all()
        candidates = []
        for title_id, value in rows[:limit]:
            title = await self.title(session, title_id)
            exact = await session.scalar(
                select(TitleAlias.id)
                .where(TitleAlias.title_id == title_id, TitleAlias.normalized.in_(queries))
                .limit(1)
            )
            candidates.append(
                MatchCandidate(
                    title=TitleView.model_validate(title),
                    score=round(float(value), 4),
                    reasons=["exact_alias" if exact else "similar_title_requires_review"],
                )
            )
        return candidates, len(rows) > limit

    async def search(self, query: str, limit: int = 20) -> dict[str, Any]:
        async with self.db.sessions() as session:
            candidates, truncated = await self._search(session, [query], limit)
            return {"candidates": candidates, "truncated": truncated, "automatic_match": False}

    def hint_conflicts(
        self, title: CatalogueTitle | TitleView, payload: dict[str, Any]
    ) -> list[str]:
        return [
            f"{key}_conflict"
            for key in ("kind", "format", "year")
            if payload.get(key) is not None
            and getattr(title, key) is not None
            and payload[key] != getattr(title, key)
        ]

    async def resolve(self, record_id: uuid.UUID) -> Resolution:
        async with self.db.sessions() as session:
            return await self._resolve(session, record_id)

    async def _resolve(self, session: AsyncSession, record_id: uuid.UUID) -> Resolution:
        record, payload = await self.snapshot(session, record_id)
        mapping = await session.get(TitleMapping, record_id)
        base: dict[str, Any] = {"record_id": record_id, "observation_revision": record.revision}
        if mapping:
            status: ResolutionStatus = "confirmed" if mapping.state == "confirmed" else "rejected"
            if mapping.identity_fingerprint != record.identity_fingerprint:
                status = "stale_mapping"
            return Resolution(
                **base,
                status=status,
                mapping_version=mapping.version,
                title_id=mapping.title_id,
                part_id=mapping.part_id,
                reasons=[
                    "saved_manual_decision"
                    if status != "stale_mapping"
                    else "source_identity_changed_requires_review"
                ],
            )
        identities = []
        for ref in payload["identities"]:
            row = await session.scalar(
                select(ExternalIdentity).where(
                    ExternalIdentity.namespace == ref["namespace"],
                    ExternalIdentity.external_id == ref["external_id"],
                )
            )
            if row:
                identities.append(row)
        if identities:
            titles = {i.title_id for i in identities}
            parts = {i.part_id for i in identities if i.part_id}
            if len(titles) > 1 or len(parts) > 1:
                return Resolution(**base, status="conflict", reasons=["external_ids_disagree"])
            title = await self.title(session, identities[0].title_id)
            part_id = next(iter(parts), None)
            reasons = self.hint_conflicts(title, payload)
            if part_id and payload["part"]:
                part = await session.get(CataloguePart, part_id)
                if any(getattr(part, k) != v for k, v in payload["part"].items()):
                    reasons.append("part_conflict")
            if reasons:
                return Resolution(**base, status="conflict", reasons=reasons)
            return Resolution(
                **base,
                status="external_id",
                title_id=title.id,
                part_id=part_id,
                reasons=["verified_external_identity"],
            )
        candidates, truncated = await self._search(
            session, [t["text"] for t in payload["titles"]], 50
        )
        for candidate in candidates:
            candidate.reasons.extend(self.hint_conflicts(candidate.title, payload))
        exact = [c for c in candidates if c.reasons == ["exact_alias"]]
        status = (
            "ambiguous"
            if len(exact) > 1 or truncated
            else "suggested"
            if candidates
            else "unmatched"
        )
        return Resolution(
            **base,
            status=status,
            candidates=candidates,
            truncated=truncated,
            reasons=["title_text_never_confirms_identity"],
        )

    async def _episode_context(
        self,
        session: AsyncSession,
        record_id: uuid.UUID,
        source_episode_id: str,
        lock: bool = False,
    ) -> tuple[SourceRecord, TitleMapping, SourceEpisode]:
        record, payload = await self.snapshot(session, record_id, lock)
        mapping = await session.get(TitleMapping, record_id)
        if (
            mapping is None
            or mapping.state != "confirmed"
            or mapping.identity_fingerprint != record.identity_fingerprint
        ):
            raise conflict("title_mapping_required")
        episode = next(
            (
                SourceEpisode.model_validate(e)
                for e in payload["episodes"]
                if e["source_episode_id"] == source_episode_id
            ),
            None,
        )
        if episode is None:
            raise AppError(
                404, "not_found", "Source episode not present in the latest observation."
            )
        return record, mapping, episode

    async def set_episode_mapping(
        self,
        record_id: uuid.UUID,
        source_episode_id: str,
        data: EpisodeMappingSet,
        actor: uuid.UUID | None,
        *,
        transaction: AsyncSession | None = None,
    ) -> EpisodeMapping:
        async with self.write(transaction) as session:
            record, mapping, episode = await self._episode_context(
                session, record_id, source_episode_id, True
            )
            row = await session.get(EpisodeMapping, (record_id, source_episode_id))
            if (
                record.revision != data.observation_revision
                or mapping.version != data.mapping_version
                or (row.version if row else 0) != data.version
            ):
                raise conflict()
            target = await session.get(CatalogueEpisode, data.episode_id)
            if (
                target is None
                or target.title_id != mapping.title_id
                or (mapping.part_id and target.part_id != mapping.part_id)
            ):
                raise AppError(
                    422,
                    "invalid_episode",
                    "Episode must belong to the confirmed title and optional part.",
                )
            # Manual decisions can correct wrong provider kind/number claims; reasons are mandatory.
            previous = str(row.episode_id) if row else None
            if row is None:
                row = EpisodeMapping(record_id=record_id, source_episode_id=source_episode_id)
                session.add(row)
            row.episode_id, row.mapping_version = target.id, mapping.version
            row.episode_fingerprint = episode_fingerprint(episode)
            row.version, row.reason = data.version + 1, data.reason
            audit(
                session,
                "catalogue.episode_mapping_set",
                actor,
                record_id,
                source_episode_id=source_episode_id,
                episode_id=str(target.id),
                previous_episode_id=previous,
                version=row.version,
            )
            return row

    async def resolve_episode(self, record_id: uuid.UUID, source_episode_id: str) -> dict[str, Any]:
        async with self.db.sessions() as session:
            record, mapping, episode = await self._episode_context(
                session, record_id, source_episode_id
            )
            row = await session.get(EpisodeMapping, (record_id, source_episode_id))
            base = {
                "record_id": record_id,
                "source_episode_id": source_episode_id,
                "observation_revision": record.revision,
                "mapping_version": mapping.version,
                "version": row.version if row else 0,
            }
            if row:
                current = (
                    row.mapping_version == mapping.version
                    and row.episode_fingerprint == episode_fingerprint(episode)
                )
                return {
                    **base,
                    "status": "confirmed" if current else "stale_mapping",
                    "episode_id": row.episode_id,
                    "candidates": [],
                }
            # No arithmetic offsets or '12.5 means special' guesses. Fractional/unknown labels need review.
            candidates = []
            if (
                episode.number.isascii()
                and episode.number.isdigit()
                and 0 < int(episode.number) <= 100000
                and episode.numbering != "unknown"
            ):
                query = (
                    select(CatalogueEpisode)
                    .join(CataloguePart, CatalogueEpisode.part_id == CataloguePart.id)
                    .where(CatalogueEpisode.title_id == mapping.title_id)
                )
                kinds = ["season", "cour"] if episode.kind == "regular" else [episode.kind]
                query = query.where(CataloguePart.kind.in_(kinds))
                if mapping.part_id:
                    query = query.where(CatalogueEpisode.part_id == mapping.part_id)
                if episode.numbering == "absolute" and episode.kind == "regular":
                    query = query.where(CatalogueEpisode.absolute_number == int(episode.number))
                elif episode.numbering == "local":
                    query = query.where(CatalogueEpisode.number == int(episode.number))
                else:
                    return {**base, "status": "unmatched", "episode_id": None, "candidates": []}
                rows = (await session.scalars(query.order_by(CatalogueEpisode.id).limit(51))).all()
                candidates = [
                    {
                        "episode_id": e.id,
                        "part_id": e.part_id,
                        "number": e.number,
                        "absolute_number": e.absolute_number,
                    }
                    for e in rows
                ]
            return {
                **base,
                "status": "ambiguous"
                if len(candidates) > 1
                else "suggested"
                if candidates
                else "unmatched",
                "episode_id": None,
                "candidates": candidates[:50],
                "truncated": len(candidates) > 50,
            }

    async def review_synopsis(
        self,
        candidate_id: uuid.UUID,
        data: SynopsisReview,
        actor: uuid.UUID | None,
        *,
        transaction: AsyncSession | None = None,
    ) -> SynopsisCandidate:
        async with self.write(transaction) as session:
            row = await session.get(SynopsisCandidate, candidate_id, with_for_update=True)
            if row is None:
                raise AppError(404, "not_found", "Synopsis candidate not found.")
            if row.version != data.version:
                raise conflict()
            if data.review == "verified_english":
                letters = [c for c in row.text if c.isalpha()]
                latin = sum("LATIN" in unicodedata.name(c, "") for c in letters)
                if (
                    row.language.split("-")[0] != "en"
                    or latin < 15
                    or latin / max(1, len(letters)) < 0.9
                ):
                    raise AppError(
                        422,
                        "english_review_required",
                        "The language label and script do not support an English synopsis; submit corrected metadata.",
                    )
            row.review, row.version = data.review, row.version + 1
            row.reviewed_by = actor
            row.reviewed_at = await session.scalar(select(func.clock_timestamp()))
            audit(
                session,
                "catalogue.synopsis_reviewed",
                actor,
                row.id,
                review=data.review,
                version=row.version,
            )
            return row

    async def synopsis(self, title_id: uuid.UUID, reveal: bool = False) -> dict[str, Any]:
        async with self.db.sessions() as session:
            await self.title(session, title_id)
            result = (
                await session.execute(
                    select(SynopsisCandidate, SourceRecord)
                    .join(SourceRecord, SynopsisCandidate.record_id == SourceRecord.id)
                    .join(TitleMapping, TitleMapping.record_id == SourceRecord.id)
                    .where(
                        TitleMapping.title_id == title_id,
                        TitleMapping.state == "confirmed",
                        TitleMapping.identity_fingerprint == SourceRecord.identity_fingerprint,
                        SynopsisCandidate.last_revision == SourceRecord.revision,
                        SynopsisCandidate.review == "verified_english",
                    )
                    .order_by(func.length(SynopsisCandidate.text).desc(), SynopsisCandidate.id)
                    .limit(1)
                )
            ).first()
            if result is None:
                return {"status": "missing_verified_english", "text": None, "hidden": False}
            row, source = result
            return {
                "status": "available",
                "text": row.text if reveal else None,
                "hidden": not reveal,
                "candidate_id": row.id,
                "language": "en",
                "characters": len(row.text),
                "provider": source.provider,
                "source_id": source.source_id,
                "observation_revision": source.revision,
                "reviewed_at": row.reviewed_at,
                "attribution": row.attribution,
            }
