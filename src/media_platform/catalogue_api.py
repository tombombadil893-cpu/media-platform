import uuid
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Query, Response
from sqlalchemy import select

from media_platform.catalogue import Catalogue
from media_platform.catalogue_schemas import (
    AliasInput,
    EpisodeCreate,
    EpisodeMappingSet,
    EpisodeView,
    ExternalRef,
    IdentitySet,
    MappingSet,
    ObservationInput,
    PartCreate,
    PartView,
    SynopsisReview,
    TitleCreate,
    TitleText,
    TitleView,
)
from media_platform.errors import AppError
from media_platform.models import (
    CatalogueEpisode,
    CataloguePart,
    CatalogueTitle,
    ExternalIdentity,
    SourceObservation,
    SourceRecord,
    SynopsisCandidate,
    TitleAlias,
)
from media_platform.security import Principal


def add_catalogue_routes(
    app: FastAPI, catalogue: Catalogue, principal: Callable[..., Any], admin: Callable[..., Any]
) -> None:
    Current = Annotated[Principal, Depends(principal)]
    Admin = Annotated[Principal, Depends(admin)]
    Limit = Annotated[int, Query(ge=1, le=100)]
    Offset = Annotated[int, Query(ge=0, le=100000)]
    db = catalogue.db
    prefix = "/api/v1/catalogue"

    @app.post(prefix + "/titles", response_model=TitleView, status_code=201)
    async def create_title(data: TitleCreate, current: Admin) -> CatalogueTitle:
        return await catalogue.create_title(data, current.user.id)

    @app.get(prefix + "/search")
    async def search(
        q: TitleText, current: Current, limit: Annotated[int, Query(ge=1, le=50)] = 20
    ) -> Any:
        return await catalogue.search(q, limit)

    @app.get(prefix + "/titles", response_model=list[TitleView])
    async def titles(current: Current, limit: Limit = 50, offset: Offset = 0) -> Any:
        async with db.sessions() as session:
            return (
                await session.scalars(
                    select(CatalogueTitle)
                    .order_by(CatalogueTitle.name, CatalogueTitle.id)
                    .offset(offset)
                    .limit(limit)
                )
            ).all()

    @app.get(prefix + "/titles/{title_id}", response_model=TitleView)
    async def title(title_id: uuid.UUID, current: Current) -> CatalogueTitle:
        async with db.sessions() as session:
            return await catalogue.title(session, title_id)

    @app.get(prefix + "/titles/{title_id}/aliases")
    async def aliases(
        title_id: uuid.UUID, current: Current, limit: Limit = 50, offset: Offset = 0
    ) -> Any:
        async with db.sessions() as session:
            await catalogue.title(session, title_id)
            rows = (
                await session.scalars(
                    select(TitleAlias)
                    .where(TitleAlias.title_id == title_id)
                    .order_by(TitleAlias.language, TitleAlias.id)
                    .offset(offset)
                    .limit(limit)
                )
            ).all()
            return [{"id": r.id, "text": r.text, "language": r.language} for r in rows]

    @app.post(prefix + "/titles/{title_id}/aliases", status_code=204)
    async def add_alias(title_id: uuid.UUID, data: AliasInput, current: Admin) -> Response:
        await catalogue.add_alias(title_id, data, current.user.id)
        return Response(status_code=204)

    @app.delete(prefix + "/titles/{title_id}/aliases/{alias_id}", status_code=204)
    async def remove_alias(title_id: uuid.UUID, alias_id: uuid.UUID, current: Admin) -> Response:
        await catalogue.remove_alias(title_id, alias_id, current.user.id)
        return Response(status_code=204)

    @app.get(prefix + "/titles/{title_id}/identities")
    async def identities(
        title_id: uuid.UUID, current: Current, limit: Limit = 50, offset: Offset = 0
    ) -> Any:
        async with db.sessions() as session:
            await catalogue.title(session, title_id)
            rows = (
                await session.scalars(
                    select(ExternalIdentity)
                    .where(ExternalIdentity.title_id == title_id)
                    .order_by(ExternalIdentity.namespace, ExternalIdentity.external_id)
                    .offset(offset)
                    .limit(limit)
                )
            ).all()
            return [
                {
                    "namespace": r.namespace,
                    "external_id": r.external_id,
                    "title_id": r.title_id,
                    "part_id": r.part_id,
                    "version": r.version,
                }
                for r in rows
            ]

    @app.put(prefix + "/identities/{namespace}/{external_id}")
    async def set_identity(
        namespace: str, external_id: str, data: IdentitySet, current: Admin
    ) -> Any:
        # Path keys use the same bounded identifier contract as imported metadata.
        from pydantic import ValidationError

        try:
            ref = ExternalRef(namespace=namespace, external_id=external_id)
        except ValidationError:
            raise AppError(422, "invalid_identity", "Invalid namespaced external ID.") from None
        row = await catalogue.set_identity(ref, data, current.user.id)
        return {"title_id": row.title_id, "part_id": row.part_id, "version": row.version}

    @app.post(prefix + "/titles/{title_id}/parts", response_model=PartView, status_code=201)
    async def create_part(title_id: uuid.UUID, data: PartCreate, current: Admin) -> CataloguePart:
        return await catalogue.create_part(title_id, data, current.user.id)

    @app.get(prefix + "/titles/{title_id}/parts", response_model=list[PartView])
    async def parts(
        title_id: uuid.UUID, current: Current, limit: Limit = 50, offset: Offset = 0
    ) -> Any:
        async with db.sessions() as session:
            await catalogue.title(session, title_id)
            return (
                await session.scalars(
                    select(CataloguePart)
                    .where(CataloguePart.title_id == title_id)
                    .order_by(CataloguePart.season, CataloguePart.kind, CataloguePart.number)
                    .offset(offset)
                    .limit(limit)
                )
            ).all()

    @app.post(prefix + "/parts/{part_id}/episodes", response_model=EpisodeView, status_code=201)
    async def create_episode(
        part_id: uuid.UUID, data: EpisodeCreate, current: Admin
    ) -> CatalogueEpisode:
        return await catalogue.create_episode(part_id, data, current.user.id)

    @app.get(prefix + "/parts/{part_id}/episodes", response_model=list[EpisodeView])
    async def episodes(
        part_id: uuid.UUID, current: Current, limit: Limit = 50, offset: Offset = 0
    ) -> Any:
        async with db.sessions() as session:
            if await session.get(CataloguePart, part_id) is None:
                raise AppError(404, "not_found", "Part not found.")
            return (
                await session.scalars(
                    select(CatalogueEpisode)
                    .where(CatalogueEpisode.part_id == part_id)
                    .order_by(CatalogueEpisode.number)
                    .offset(offset)
                    .limit(limit)
                )
            ).all()

    @app.post(prefix + "/observations", status_code=201)
    async def observe(data: ObservationInput, current: Admin) -> Any:
        row = await catalogue.ingest(data, current.user.id)
        return {
            "record_id": row.id,
            "revision": row.revision,
            "provider": row.provider,
            "source_id": row.source_id,
        }

    @app.get(prefix + "/sources")
    async def sources(current: Admin, limit: Limit = 50, offset: Offset = 0) -> Any:
        async with db.sessions() as session:
            rows = (
                await session.scalars(
                    select(SourceRecord)
                    .order_by(SourceRecord.provider, SourceRecord.source_id)
                    .offset(offset)
                    .limit(limit)
                )
            ).all()
            return [
                {
                    "record_id": r.id,
                    "provider": r.provider,
                    "source_id": r.source_id,
                    "revision": r.revision,
                    "observed_at": r.observed_at,
                }
                for r in rows
            ]

    @app.get(prefix + "/sources/{record_id}/observations")
    async def observations(
        record_id: uuid.UUID, current: Admin, limit: Limit = 50, offset: Offset = 0
    ) -> Any:
        async with db.sessions() as session:
            await catalogue.snapshot(session, record_id)
            rows = (
                await session.scalars(
                    select(SourceObservation)
                    .where(SourceObservation.record_id == record_id)
                    .order_by(SourceObservation.revision.desc())
                    .offset(offset)
                    .limit(limit)
                )
            ).all()
            return [
                {"revision": r.revision, "observed_at": r.observed_at, "payload": r.payload}
                for r in rows
            ]

    @app.get(prefix + "/sources/{record_id}/resolution")
    async def resolve(record_id: uuid.UUID, current: Admin) -> Any:
        return await catalogue.resolve(record_id)

    @app.put(prefix + "/sources/{record_id}/mapping")
    async def map_title(record_id: uuid.UUID, data: MappingSet, current: Admin) -> Any:
        row = await catalogue.set_mapping(record_id, data, current.user.id)
        return {
            "state": row.state,
            "title_id": row.title_id,
            "part_id": row.part_id,
            "version": row.version,
            "observation_revision": row.observation_revision,
            "reason": row.reason,
        }

    @app.get(prefix + "/sources/{record_id}/episodes/{source_episode_id}/resolution")
    async def resolve_episode(record_id: uuid.UUID, source_episode_id: str, current: Admin) -> Any:
        return await catalogue.resolve_episode(record_id, source_episode_id)

    @app.put(prefix + "/sources/{record_id}/episodes/{source_episode_id}/mapping")
    async def map_episode(
        record_id: uuid.UUID, source_episode_id: str, data: EpisodeMappingSet, current: Admin
    ) -> Any:
        row = await catalogue.set_episode_mapping(
            record_id, source_episode_id, data, current.user.id
        )
        return {
            "episode_id": row.episode_id,
            "version": row.version,
            "mapping_version": row.mapping_version,
            "reason": row.reason,
        }

    @app.get(prefix + "/sources/{record_id}/synopses")
    async def synopsis_candidates(
        record_id: uuid.UUID, current: Admin, limit: Limit = 50, offset: Offset = 0
    ) -> Any:
        async with db.sessions() as session:
            source, _ = await catalogue.snapshot(session, record_id)
            rows = (
                await session.scalars(
                    select(SynopsisCandidate)
                    .where(SynopsisCandidate.record_id == record_id)
                    .order_by(SynopsisCandidate.id)
                    .offset(offset)
                    .limit(limit)
                )
            ).all()
            return [
                {
                    "id": r.id,
                    "text": r.text,
                    "language": r.language,
                    "attribution": r.attribution,
                    "review": r.review,
                    "version": r.version,
                    "current": r.last_revision == source.revision,
                }
                for r in rows
            ]

    @app.put(prefix + "/synopses/{candidate_id}/review")
    async def review_synopsis(candidate_id: uuid.UUID, data: SynopsisReview, current: Admin) -> Any:
        row = await catalogue.review_synopsis(candidate_id, data, current.user.id)
        return {"id": row.id, "review": row.review, "version": row.version}

    @app.get(prefix + "/titles/{title_id}/synopsis")
    async def synopsis(title_id: uuid.UUID, current: Current, reveal: bool = False) -> Any:
        return await catalogue.synopsis(title_id, reveal)
