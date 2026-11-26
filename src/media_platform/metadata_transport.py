"""Public TVmaze contract; all network operations run in a bounded child process."""

import asyncio
import contextlib
import json
import os
import sys
from datetime import UTC, datetime, timedelta
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urlencode, urlsplit

from sqlalchemy import func, select

from media_platform.catalogue import lock_key
from media_platform.child_exec import parent_death
from media_platform.config import Settings
from media_platform.db import Database
from media_platform.errors import AppError
from media_platform.metadata_schemas import MetadataDocumentInput, MetadataLookup, MetadataQuery
from media_platform.models import ProviderBudget
from media_platform.provider_http import ProviderError, fetch
from media_platform.provider_runner import ProviderRunner
from media_platform.storage import DownloadError


class PlainHTML(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.hidden = 0

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if tag in {"script", "style"}:
            self.hidden += 1
        if tag in {"p", "br", "li"}:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style"}:
            self.hidden = max(0, self.hidden - 1)
        if tag == "p":
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.hidden:
            self.parts.append(data)


def plain_html(value: Any) -> str:
    if value is None:
        return ""
    if not isinstance(value, str) or len(value) > 80000:
        raise ProviderError("metadata_invalid_response")
    parser = PlainHTML()
    parser.feed(value)
    text = "\n".join(" ".join(line.split()) for line in "".join(parser.parts).splitlines()).strip()
    return text


def show_summary(item: Any) -> dict[str, Any]:
    if (
        not isinstance(item, dict)
        or type(item.get("id")) is not int
        or not 0 < item["id"] <= 2147483647
    ):
        raise ProviderError("metadata_invalid_response")
    from media_platform.catalogue_schemas import AliasInput

    name = AliasInput(text=item["name"]).text
    premiered = item.get("premiered")
    year = datetime.strptime(premiered, "%Y-%m-%d").year if premiered else None
    return {
        "show_id": item["id"],
        "name": name,
        "year": year,
        "type": str(item.get("type", "Unknown"))[:60],
        "acquisition_ready": False,
    }


def normalize(show: Any, episodes: Any) -> dict[str, Any]:
    summary = show_summary(show)
    if not isinstance(episodes, list) or len(episodes) > 20000:
        raise ProviderError("metadata_invalid_response")
    source_id = str(summary["show_id"])
    attribution = f"TVmaze: https://www.tvmaze.com/shows/{source_id} — CC BY-SA; summary converted from HTML to plain text."
    synopsis = plain_html(show.get("summary"))
    source_episodes, schedule = [], []
    for episode in episodes[:200]:
        if type(episode.get("id")) is not int or episode["id"] <= 0:
            raise ProviderError("metadata_invalid_response")
        eid = str(episode["id"])
        number, season = episode.get("number"), episode.get("season")
        name = plain_html(episode.get("name")) or None
        source_episodes.append(
            {
                "source_episode_id": eid,
                "number": f"S{season} E{number}" if number else f"special {eid}",
                "kind": "regular" if season and number else "special",
                "numbering": "local",
                "name": name,
            }
        )
        schedule.append(
            {
                "source_episode_id": eid,
                "season": season,
                "number": number,
                "name": name,
                "air_at": episode.get("airstamp") or None,
            }
        )
    document = MetadataDocumentInput.model_validate(
        {
            "observation": {
                "provider": "tvmaze",
                "source_id": source_id,
                "observed_at": datetime.now(UTC),
                "titles": [{"text": summary["name"], "language": "und"}],
                "kind": None,
                "format": "series",
                "year": summary["year"],
                "episodes": source_episodes,
                "synopses": [{"text": synopsis, "language": "en", "attribution": attribution}]
                if len(synopsis) >= 20
                else [],
            },
            "genres": show.get("genres") or [],
            "schedule": schedule,
            "attribution": attribution,
            "truncated": len(episodes) > 200,
        }
    )
    return document.model_dump(mode="json")


async def run_request(
    db: Database, settings: Settings, operation: str, value: Any
) -> dict[str, Any]:
    connection = settings.metadata
    if not connection.enabled or not connection.base_url:
        raise ProviderError("metadata_not_configured")
    url = urlsplit(connection.base_url)
    network = settings.model_copy(
        update={
            "provider_origins": [f"{url.scheme}://{url.netloc}"],
            "provider_allow_loopback_http": connection.allow_loopback_http,
        }
    )
    async with db.sessions.begin() as session:
        await lock_key(session, "metadata:tvmaze")
        now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
        budget = await session.get(ProviderBudget, "metadata.tvmaze")
        if budget and budget.next_allowed_at > now:
            raise ProviderError("provider_cooldown")
        await ProviderRunner.budget(session, "metadata.tvmaze", now + timedelta(seconds=3))
    try:
        if operation == "search":
            query = MetadataQuery(query=value).query
            response = fetch(
                connection.base_url + "/search/shows?" + urlencode({"q": query}),
                network,
                None,
                None,
                allow_chunked=True,
            )
            body = json.loads(response.body or b"")
            if not isinstance(body, list) or len(body) > 200:
                raise ProviderError("metadata_invalid_response")
            return {
                "provider": "tvmaze",
                "results": [show_summary(i["show"]) for i in body[:10]],
                "truncated": len(body) > 10,
            }
        show_id = MetadataLookup(show_id=value).show_id
        response = fetch(
            connection.base_url + f"/shows/{show_id}", network, None, None, allow_chunked=True
        )
        show = json.loads(response.body or b"")
        if show.get("id") != show_id:
            raise ProviderError("metadata_identity_changed")
        await asyncio.sleep(1)
        response = fetch(
            connection.base_url + f"/shows/{show_id}/episodes?specials=1",
            network,
            None,
            None,
            allow_chunked=True,
        )
        return {"document": normalize(show, json.loads(response.body or b""))}
    except ProviderError as error:
        async with db.sessions.begin() as session:
            await lock_key(session, "metadata:tvmaze")
            now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
            await ProviderRunner.budget(
                session,
                "metadata.tvmaze",
                now + timedelta(seconds=max(3, min(86400, error.retry_after))),
            )
        raise


async def request(settings: Settings, operation: str, value: Any) -> dict[str, Any]:
    data = settings.model_dump(mode="json")
    data["database_url"] = settings.database_url.get_secret_value()
    child = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "media_platform.metadata_transport",
        str(os.getpid()),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        output, _ = await asyncio.wait_for(
            child.communicate(
                json.dumps({"settings": data, "operation": operation, "value": value}).encode()
            ),
            timeout=settings.provider_timeout_seconds * 2 + 15,
        )
        if len(output) > 524288:
            raise ValueError("bounded output")
        result = json.loads(output)
        if child.returncode or "error" in result:
            code = result.get("error", "metadata_unavailable")
            if code not in {
                "metadata_not_configured",
                "provider_cooldown",
                "provider_backoff",
                "metadata_identity_changed",
            }:
                code = "metadata_unavailable"
            raise AppError(
                503, code, "Metadata unavailable; the local catalogue remains available."
            )
        return dict(result)
    except ValueError, TypeError, TimeoutError:
        raise AppError(503, "metadata_unavailable", "Metadata unavailable.") from None
    finally:
        if child.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                child.kill()
        await child.wait()


async def main() -> int:
    db = None
    try:
        data = json.loads(sys.stdin.buffer.read(65537))
        settings = Settings(**data["settings"])
        db = Database(settings)
        print(json.dumps(await run_request(db, settings, data["operation"], data["value"])))
        return 0
    except Exception as error:
        print(
            json.dumps(
                {
                    "error": error.code
                    if isinstance(error, DownloadError)
                    else "metadata_unavailable"
                }
            )
        )
        return 1
    finally:
        if db:
            await db.close()


if __name__ == "__main__":
    parent_death(int(sys.argv[1]))
    raise SystemExit(asyncio.run(main()))
