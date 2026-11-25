"""Deterministic private-chat commands; no natural-language or identity guesses."""

import re
import uuid
from typing import Any

from pydantic import ValidationError

from media_platform.acquisition import Acquisition
from media_platform.acquisition_schemas import DiscoverySearch, Selection, WatchChange
from media_platform.errors import AppError
from media_platform.models import CatalogueEpisode, CataloguePart, CatalogueTitle, DownloadPlan
from media_platform.planning_schemas import PlanView
from media_platform.security import Principal, digest
from media_platform.tracking_schemas import WatchSet

HELP = (
    "Find: /search TITLE (local), /provider TITLE (AniLiberty), /title TITLE_ID [OFFSET].\n"
    "Choose: /options EPISODE_ID [OFFSET], /select EPISODE_ID CANDIDATE_ID.\n"
    "Review: /review PLAN_ID; then copy the /confirm command shown (expires in 2 minutes).\n"
    "Watch: /watch FEED_ID TITLE_ID MODE, /watches, /unwatch WATCH_ID VERSION, /rewatch WATCH_ID VERSION, "
    "/watchmode WATCH_ID VERSION MODE. Modes: existing_only, future_only, existing_and_future. "
    "New chat watches notify only; automatic downloads need an explicit app policy and watch grant."
)


def parse(words: list[str]) -> tuple[str, dict[str, Any]] | None:
    if not words:
        return None
    command, args = words[0], words[1:]
    try:
        if command in {"/search", "/provider"}:
            search = DiscoverySearch(
                query=" ".join(args), provider=("aniliberty" if command == "/provider" else "local")
            )
            return "acq_search", search.model_dump()
        if command in {"/title", "/options"} and len(args) in {1, 2}:
            offset = int(args[1]) if len(args) == 2 else 0
            if not 0 <= offset <= 100000:
                return None
            return "acq_" + command[1:], {"id": str(uuid.UUID(args[0])), "offset": offset}
        if command == "/select" and len(args) == 2:
            return "acq_select", Selection(
                episode_id=uuid.UUID(args[0]), candidate_id=uuid.UUID(args[1])
            ).model_dump(mode="json")
        if command == "/review" and len(args) == 1:
            return "acq_review", {"plan_id": str(uuid.UUID(args[0]))}
        if command == "/confirm" and len(args) == 3 and re.fullmatch(r"[A-Za-z0-9_-]{43}", args[2]):
            version = int(args[1])
            if not 1 <= version <= 2147483647:
                return None
            return "acq_confirm", {
                "plan_id": str(uuid.UUID(args[0])),
                "version": version,
                "token_hash": digest(args[2]),
            }
        if command == "/watches" and not args:
            return "acq_watches", {}
        if command == "/watch" and len(args) == 3:
            return "acq_watch", WatchSet.model_validate(
                {
                    "feed_id": args[0],
                    "title_id": args[1],
                    "monitoring_mode": args[2],
                    "automatic": False,
                }
            ).model_dump(mode="json")
        if command in {"/unwatch", "/rewatch", "/watchmode"} and len(args) == (
            3 if command == "/watchmode" else 2
        ):
            change = WatchChange.model_validate(
                {
                    "version": args[1],
                    "enabled": None if command == "/watchmode" else command == "/rewatch",
                    "monitoring_mode": args[2] if len(args) == 3 else None,
                }
            )
            return "acq_change", {"watch_id": str(uuid.UUID(args[0])), **change.model_dump()}
    except ValueError, ValidationError:
        return None
    return None


def candidate_text(choice: dict[str, Any]) -> str:
    audio, quality = choice.get("audio") or {}, choice["quality"]
    group = audio.get("group") or {}
    reasons = ", ".join(choice["reasons"])[:180]
    return (
        f"{choice['provider']} | {quality['resolution']}p {quality['video_codec']} | "
        f"{quality['size_bytes']} bytes\n"
        f"Audio: {audio.get('language', 'unverified')} / {audio.get('kind', 'unverified')} / "
        f"{group.get('name', 'no reviewed DUB group')[:80]}\n"
        f"{'Eligible' if choice['eligible'] else 'Blocked: ' + reasons}\n"
        f"Candidate: {choice['candidate_id']}"
    )


class AcquisitionChat:
    def __init__(self, service: Acquisition):
        self.service = service

    async def review(self, profile: uuid.UUID, plan: dict[str, Any], current: Principal) -> str:
        selected = plan["snapshot"].get("selected")
        if not selected or plan["state"] != "proposed":
            return (
                f"Plan {plan['id']}: {plan['state']}. "
                + ", ".join(plan["snapshot"]["reasons"])
                + ". Use /options to review eligibility."
            )
        challenge = await self.service.challenge(
            profile, uuid.UUID(plan["id"]), plan["version"], current
        )
        async with self.service.db.sessions() as session:
            episode = await session.get(CatalogueEpisode, uuid.UUID(plan["episode_id"]))
            assert episode
            title = await session.get(CatalogueTitle, episode.title_id)
            part = await session.get(CataloguePart, episode.part_id)
            assert title and part
            description = (
                f"{title.name[:120]} / {part.name[:70]} / season {part.season} / "
                f"episode {episode.number}"
            )
        # Keep the explicit command last, with enough space to avoid reply truncation.
        checks = ", ".join(selected.get("pending_checks", [])) or "checksum and media verification"
        return (
            f"Review {description}\nEpisode ID: {plan['episode_id']}\n{candidate_text(selected)}\n"
            f"Required checks: {checks}.\nNo transfer starts until you send:\n"
            f"/confirm {challenge.plan_id} {challenge.version} {challenge.token}\n"
            f"Expires: {challenge.expires_at.isoformat()}. /review {plan['id']} refreshes it."
        )

    async def handle(
        self,
        profile: uuid.UUID,
        kind: str,
        payload: dict[str, Any],
        event_id: uuid.UUID,
        current: Principal,
    ) -> str:
        service = self.service
        if kind == "acq_search":
            result = await service.search(profile, DiscoverySearch.model_validate(payload), current)
            if payload["provider"] == "local":
                entries = [
                    f"{c.title.name[:100]} ({c.title.year or 'year unknown'})\n/title {c.title.id}"
                    for c in result["candidates"]
                ]
            else:
                entries = [
                    f"{r['titles'][0][:100]} ({r['year'] or 'year unknown'})\n"
                    f"AniLiberty release {r['release_id']}: {r['mapping_status']}\n"
                    + (
                        f"/title {r['title_id']}"
                        if r["title_id"]
                        else "Operator must review title/episode/file mappings in the app."
                    )
                    for r in result["results"]
                ]
            return (
                "Choose the exact title; similar names are separate matches.\n"
                + "\n\n".join(entries)
                if entries
                else "No matches. Try another title or /provider TITLE."
            ) + ("\nMore matches exist; narrow the title." if result["truncated"] else "")
        if kind == "acq_title":
            result = await service.title(
                profile, uuid.UUID(payload["id"]), current, payload["offset"]
            )
            entries = [
                f"{e['part'][:50]} / season {e['season']} / {e['kind']} episode {e['number']}\n"
                f"/options {e['id']}"
                for e in result["episodes"]
            ]
            feeds = [f"Watch source {f['provider']}: {f['id']}" for f in result["feeds"][:5]]
            next_page = (
                f"\n/title {result['id']} {result['next_offset']}"
                if result["next_offset"] is not None
                else ""
            )
            return f"{result['name'][:100]}\n" + "\n\n".join(entries + feeds) + next_page
        if kind == "acq_options":
            result = await service.options(profile, uuid.UUID(payload["id"]), current)
            offset = payload["offset"]
            choices = result["candidates"][offset : offset + 5]
            entries = [candidate_text(c) for c in choices]
            next_page = (
                f"\n/options {payload['id']} {offset + 5}"
                if len(result["candidates"]) > offset + 5
                else ""
            )
            return ("\n\n".join(entries) if entries else "No reviewed release candidates.") + (
                f"\nChoose with /select {payload['id']} CANDIDATE_ID. "
                "Saved DUB/quality rules apply; change them explicitly in the app." + next_page
            )
        if kind == "acq_select":
            result = await service.select(
                profile, Selection.model_validate(payload), "telegram:" + str(event_id), current
            )
            if "existing_transfer" in result:
                row = result["existing_transfer"]
                return f"Existing download preserved: {row['state']}. /status {row['id']}"
            return await self.review(profile, result["plan"], current)
        if kind == "acq_review":
            async with service.db.sessions() as session:
                await service.planning.profile(session, profile, current, owner=True)
                plan = await session.get(DownloadPlan, uuid.UUID(payload["plan_id"]))
                if not plan or plan.profile_id != profile or plan.actor_id != current.user.id:
                    raise AppError(404, "not_found", "Plan not found.")
                view = PlanView.model_validate(plan).model_dump(mode="json")
            return await self.review(profile, view, current)
        if kind == "acq_confirm":
            transfer = await service.confirm(
                profile,
                uuid.UUID(payload["plan_id"]),
                payload["version"],
                payload["token_hash"],
                current,
            )
            return f"Download {transfer.state}; version {transfer.version}. /status {transfer.id}"
        if kind == "acq_watch":
            row = await service.tracking.set_watch(
                profile, WatchSet.model_validate(payload), current
            )
            return f"Watch {row.id}; version {row.version}; {row.monitoring_mode}; automatic off."
        if kind == "acq_change":
            data = WatchChange.model_validate({k: v for k, v in payload.items() if k != "watch_id"})
            row = await service.change_watch(profile, uuid.UUID(payload["watch_id"]), data, current)
            return f"Watch {row.id}; version {row.version}; enabled {row.enabled}; {row.monitoring_mode}."
        rows = await service.watches(profile, current)
        return (
            "\n\n".join(
                f"{r['id']}\nVersion {r['version']}; enabled {r['enabled']}; "
                f"{r['monitoring_mode']}; automatic {r['automatic']}"
                for r in rows[:15]
            )
            or "No watches in this profile."
        )
