"""Isolated provider process: bounded network I/O and atomic, fenced observation publication."""

import asyncio
import contextlib
import json
import random
import sys
import uuid
from datetime import timedelta
from typing import Any

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from media_platform.child_exec import parent_death
from media_platform.config import Settings, load_settings
from media_platform.db import Database
from media_platform.errors import AppError
from media_platform.jobs import Claim
from media_platform.models import ProviderBudget, ProviderFeed, StorageRoot
from media_platform.provider_http import Fetch, ProviderError, fetch
from media_platform.security import digest
from media_platform.storage import DownloadError, file_lock
from media_platform.tracking import Tracking
from media_platform.tracking_schemas import Manifest


class ProviderRunner:
    def __init__(self, db: Database, settings: Settings):
        self.db, self.settings = db, settings
        self.tracking = Tracking(db, settings)

    async def run(self, feed_id: uuid.UUID, claim: Claim) -> dict[str, Any]:
        async with self.db.sessions() as session:
            feed = await session.get(ProviderFeed, feed_id)
            if feed is None:
                raise DownloadError("feed_missing")
            root = await session.get(StorageRoot, feed.staging_root_id)
            assert root
            now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
            if (
                not feed.enabled
                or feed.version != claim.payload["version"]
                or feed.job_id != claim.id
                or feed.permission_expires_at <= now
            ):
                return {"status": "inactive"}
            if feed.applied_job_id == claim.id:
                return {"status": "already_applied"}
        storage = self.tracking.downloads.storage
        # Shared OS lock for this provider, including a replaced/expired worker lease.
        with storage.root(root) as fd, file_lock(fd, "provider-" + digest(feed.provider) + ".lock"):
            async with self.db.sessions.begin() as session:
                await self.tracking.fence(session, claim)
                budget = await session.get(ProviderBudget, feed.provider)
                if (
                    budget
                    and budget.next_allowed_at
                    > (await session.execute(select(func.clock_timestamp()))).scalar_one()
                ):
                    return {"status": "provider_cooldown"}
            try:
                endpoint = storage.secret_read(
                    root,
                    feed.endpoint_name,
                    feed.endpoint_hash,
                    1048576 if feed.adapter == "aniliberty_v1" else 8192,
                )
                if feed.adapter == "aniliberty_v1":
                    from media_platform.aniliberty import poll

                    cached = None
                    if feed.cache_name and feed.cache_hash:
                        cached = Manifest.model_validate_json(
                            storage.secret_read(
                                root,
                                feed.cache_name,
                                feed.cache_hash,
                                self.settings.provider_max_bytes * 6,
                            )
                        )
                    manifest = await poll(endpoint, self.settings, cached)
                    body = manifest.model_dump_json()
                    # SecretStr serialization intentionally redacts. The private normalized
                    # cache must retain resources for a subsequent reviewed mapping replay.
                    document = manifest.model_dump(mode="json")
                    for item, release in zip(document["releases"], manifest.releases, strict=True):
                        if release.torrent_metainfo_base64:
                            item["torrent_metainfo_base64"] = (
                                release.torrent_metainfo_base64.get_secret_value()
                            )
                    body = json.dumps(document, ensure_ascii=True)
                    if len(body.encode()) > self.settings.provider_max_bytes * 6:
                        raise ProviderError("provider_selection_cache_limit")
                    return await self.apply(
                        feed_id, claim, Fetch(body.encode(), None, None), manifest, body
                    )
                response = fetch(endpoint, self.settings, feed.etag, feed.last_modified)
                if response.body is None:
                    if not feed.cache_name or not feed.cache_hash:
                        raise ProviderError("provider_cache_missing")
                    body = storage.secret_read(
                        root, feed.cache_name, feed.cache_hash, self.settings.provider_max_bytes * 6
                    )
                else:
                    # Convert Unicode to ASCII escapes for the private store; no URLs enter SQL.
                    body = json.dumps(
                        json.loads(response.body), ensure_ascii=True, separators=(",", ":")
                    )
                manifest = Manifest.model_validate_json(body)
                return await self.apply(feed_id, claim, response, manifest, body)
            except Exception as error:
                code = (
                    error.code
                    if isinstance(error, DownloadError)
                    else "provider_invalid_manifest"
                    if isinstance(error, (ValidationError, ValueError))
                    else "provider_observation_conflict"
                    if isinstance(error, AppError)
                    else "provider_failed"
                )
                delay = error.retry_after if isinstance(error, ProviderError) else 0
                return await self.failed(feed_id, claim, code, delay)

    async def apply(
        self, feed_id: uuid.UUID, claim: Claim, response: Fetch, manifest: Manifest, body: str
    ) -> dict[str, Any]:
        async with self.tracking.catalogue.write() as session:
            feed = await session.get(ProviderFeed, feed_id, with_for_update=True)
            assert feed
            now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
            if (
                not feed.enabled
                or feed.version != claim.payload["version"]
                or feed.job_id != claim.id
                or feed.permission_expires_at <= now
            ):
                return {"status": "inactive"}
            if feed.applied_job_id == claim.id:
                return {"status": "already_applied"}
            feed.pending_mappings = await self.tracking.apply_manifest(session, feed, manifest)
            if response.body is not None:
                root = await session.get(StorageRoot, feed.staging_root_id)
                assert root
                feed.cache_name = f"manifest-{uuid.uuid4()}.secret"
                feed.cache_hash = self.tracking.downloads.storage.secret_write(
                    root, feed.cache_name, body
                )
            feed.etag, feed.last_modified = response.etag, response.last_modified
            feed.error_code, feed.failures = None, 0
            feed.last_checked_at = feed.last_success_at = now
            feed.next_check_at = now + timedelta(seconds=feed.interval_seconds)
            feed.applied_job_id = claim.id
            await self.budget(session, feed.provider, now + timedelta(seconds=60))
            await self.tracking.fence(session, claim)
            return {
                "status": "not_modified" if response.body is None else "updated",
                "pending_mappings": feed.pending_mappings,
            }

    async def failed(
        self, feed_id: uuid.UUID, claim: Claim, code: str, delay: int
    ) -> dict[str, Any]:
        async with self.db.sessions.begin() as session:
            feed = await session.get(ProviderFeed, feed_id, with_for_update=True)
            assert feed
            if feed.version != claim.payload["version"] or feed.job_id != claim.id:
                return {"status": "inactive"}
            now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
            feed.error_code, feed.failures = code, min(feed.failures + 1, 1000000)
            feed.last_checked_at = now
            backoff = min(86400, feed.interval_seconds * 2 ** min(feed.failures, 10))
            feed.next_check_at = now + timedelta(
                seconds=max(delay, backoff + random.randint(0, 30))
            )
            # Do not trap a publisher behind an unusable cached representation.
            if code in {
                "provider_snapshot_expired",
                "provider_invalid_manifest",
                "provider_cache_missing",
            }:
                feed.etag = feed.last_modified = None
            feed.applied_job_id = claim.id
            await self.budget(session, feed.provider, feed.next_check_at)
            await self.tracking.fence(session, claim)
            return {"status": "provider_unavailable", "error": code}

    @staticmethod
    async def budget(session: Any, provider: str, until: Any) -> None:
        await session.execute(
            insert(ProviderBudget)
            .values(provider=provider, next_allowed_at=until)
            .on_conflict_do_update(
                index_elements=[ProviderBudget.provider],
                set_={"next_allowed_at": func.greatest(ProviderBudget.next_allowed_at, until)},
            )
        )


async def main(feed_id: uuid.UUID, job_id: uuid.UUID, token: uuid.UUID, version: int) -> int:
    settings = load_settings()
    db = Database(settings)
    try:
        result = await ProviderRunner(db, settings).run(
            feed_id,
            Claim(job_id, token, "provider.poll", {"feed_id": str(feed_id), "version": version}),
        )
        print(json.dumps({"result": result}))
        return 0
    except Exception as error:
        failure = (
            error
            if isinstance(error, DownloadError)
            else DownloadError("provider_process_failed", True)
        )
        print(json.dumps({"error": failure.code, "retryable": failure.retryable}))
        return 1
    finally:
        with contextlib.suppress(Exception):
            await db.close()


if __name__ == "__main__":
    parent_death(int(sys.argv[1]))
    raise SystemExit(
        asyncio.run(
            main(
                uuid.UUID(sys.argv[2]),
                uuid.UUID(sys.argv[3]),
                uuid.UUID(sys.argv[4]),
                int(sys.argv[5]),
            )
        )
    )
