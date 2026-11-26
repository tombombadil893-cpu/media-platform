"""Explainable local plot/similarity retrieval over current reviewed English metadata."""

import re
import uuid
from typing import Any

from sqlalchemy import func, literal_column, select
from sqlalchemy.ext.asyncio import AsyncSession

from media_platform.db import Database
from media_platform.metadata_schemas import RetrievalQuery
from media_platform.models import CatalogueTitle, SourceRecord, SynopsisCandidate, TitleMapping
from media_platform.planning import Planning
from media_platform.security import Principal

ENGLISH: Any = literal_column("'english'::regconfig")


class Retrieval:
    def __init__(self, db: Database):
        self.db, self.planning = db, Planning(db)

    async def search(
        self,
        profile_id: uuid.UUID,
        data: RetrievalQuery,
        current: Principal,
        *,
        existing: AsyncSession | None = None,
    ) -> dict[str, Any]:
        async with self.planning.catalogue.write(existing) as session:
            await self.planning.profile(session, profile_id, current, owner=True)
            query_text = data.query or ""
            if data.similar_to:
                await self.planning.catalogue.title(session, data.similar_to)
                synopsis = await self.planning.catalogue.synopsis(data.similar_to, True)
                if synopsis["status"] != "available":
                    return {
                        "status": "comparison_metadata_missing",
                        "results": [],
                        "basis": "reviewed_english_synopses",
                        "next_offset": None,
                    }
                # The terms and ranking come from recorded prose, not model memory.
                lexemes = await session.scalar(
                    select(func.tsvector_to_array(func.to_tsvector(ENGLISH, synopsis["text"])))
                )
                query_text = " ".join(
                    sorted(
                        (w for w in (lexemes or []) if re.fullmatch(r"[a-z]{4,30}", w)),
                        key=lambda w: (-len(w), w),
                    )[:20]
                )
            words = list(dict.fromkeys(re.findall(r"[A-Za-z]{2,30}", query_text)))[:20]
            if not words:
                return {
                    "status": "no_reviewed_matches",
                    "results": [],
                    "basis": "reviewed_english_synopses",
                    "next_offset": None,
                }
            search = func.websearch_to_tsquery(ENGLISH, " OR ".join(words))
            vector = func.to_tsvector(ENGLISH, SynopsisCandidate.text)
            score = func.ts_rank_cd(vector, search)
            query = (
                select(CatalogueTitle, SynopsisCandidate, SourceRecord, score.label("rank"))
                .join(TitleMapping, TitleMapping.title_id == CatalogueTitle.id)
                .join(SourceRecord, SourceRecord.id == TitleMapping.record_id)
                .join(SynopsisCandidate, SynopsisCandidate.record_id == SourceRecord.id)
                .where(
                    TitleMapping.state == "confirmed",
                    TitleMapping.identity_fingerprint == SourceRecord.identity_fingerprint,
                    SynopsisCandidate.last_revision == SourceRecord.revision,
                    SynopsisCandidate.review == "verified_english",
                    vector.op("@@")(search),
                )
                .order_by(score.desc(), CatalogueTitle.id, SynopsisCandidate.id)
                .limit(101)
            )
            if data.similar_to:
                query = query.where(CatalogueTitle.id != data.similar_to)
            rows = list((await session.execute(query)).all())
            seen: set[uuid.UUID] = set()
            entries = []
            for title, synopsis, source, rank in rows[:100]:
                if title.id in seen:
                    continue
                resolution = await self.planning.catalogue._resolve(session, source.id)
                if resolution.status != "confirmed" or resolution.title_id != title.id:
                    continue
                seen.add(title.id)
                matched = await session.scalar(
                    select(func.tsvector_to_array(func.to_tsvector(ENGLISH, synopsis.text)))
                )
                searched = await session.scalar(
                    select(func.tsvector_to_array(func.to_tsvector(ENGLISH, " ".join(words))))
                )
                terms = sorted(set(matched or []) & set(searched or []))
                entries.append(
                    {
                        "title_id": str(title.id),
                        "name": title.name,
                        "kind": title.kind,
                        "year": title.year,
                        "score": float(rank),
                        "matched_terms": terms[:20],
                        "provider": source.provider,
                        "attribution": synopsis.attribution,
                        "reviewed_at": synopsis.reviewed_at.isoformat()
                        if synopsis.reviewed_at
                        else None,
                        "synopsis_hidden": True,
                        "acquisition_ready": False,
                    }
                )
            selected = entries[data.offset : data.offset + 6]
            return {
                "status": "matches" if selected else "no_reviewed_matches",
                "results": selected,
                "next_offset": data.offset + 6 if data.offset + 6 < len(entries) else None,
                "truncated": len(rows) > 100,
                "basis": "reviewed_english_synopsis_keyword_overlap",
                "limitation": "Local reviewed catalogue only. Similarity is text overlap, not a quality judgment or proof of release availability.",
            }
