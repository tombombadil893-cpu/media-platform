"""Binding-scoped inline menus; core batch review/confirmation remains authoritative."""

import hmac
import re
import secrets
import uuid
from datetime import timedelta
from typing import Any

from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy import text as sql_text
from sqlalchemy.ext.asyncio import AsyncSession

from media_platform.audit import audit
from media_platform.batch_schemas import BatchCreate, BatchExecute, BatchSkip
from media_platform.batches import Batches
from media_platform.catalogue import conflict, fingerprint
from media_platform.chat_controls import ChatControls
from media_platform.config import Settings
from media_platform.db import Database
from media_platform.download_schemas import TransferAction
from media_platform.errors import AppError
from media_platform.guided_settings import GuidedSettings
from media_platform.models import (
    AssistantTurn,
    CatalogueEpisode,
    CataloguePart,
    CatalogueTitle,
    ChatMenu,
    DownloadBatch,
    DownloadPlan,
    Profile,
    ReleaseCandidate,
    TelegramBinding,
    TelegramEvent,
    Transfer,
)
from media_platform.planning_schemas import ConfirmPlan, PlanVersion
from media_platform.security import Principal, digest
from media_platform.sequences import episode_order

PAGE = 6
Option = tuple[str, dict[str, Any]]


class RemoteMenu(Exception):
    def __init__(self, action: dict[str, Any], profile_id: uuid.UUID):
        self.action, self.profile_id = action, profile_id
        super().__init__("Remote menu data required")


def compact(value: str, limit: int = 80) -> str:
    # Keep labels on one line and bound UTF-16 size even for astral characters.
    return " ".join(value.split())[:limit]


def parse_guided(words: list[str]) -> tuple[str, dict[str, Any]] | None:
    if words and words[0] == "/anime" and 2 <= len(" ".join(words[1:])) <= 120:
        return "guided", {"op": "anime_search", "query": " ".join(words[1:])}
    if len(words) == 2 and words[0] == "/assist":
        try:
            return "guided", {"op": "assistant", "turn_id": str(uuid.UUID(words[1]))}
        except ValueError:
            return None
    if words and words[0] in {"/metadata", "/plot"} and 2 <= len(" ".join(words[1:])) <= 120:
        return "guided", {
            "op": "meta_search" if words[0] == "/metadata" else "discover",
            "query": " ".join(words[1:]),
        }
    if words == ["/sources"]:
        return "guided", {"op": "sources"}
    if words and words[0] == "/similar" and 2 <= len(" ".join(words[1:])) <= 120:
        return "guided", {"op": "search", "query": " ".join(words[1:]), "intent": "similar"}
    if words == ["/preferences"]:
        return "guided", {"op": "settings"}
    if len(words) == 2 and words[0] == "/preferences":
        if words[1] in {"anime", "movie", "tv"} or re.fullmatch(r"title:[0-9a-f-]{36}", words[1]):
            return "guided", {"op": "policy", "scope": words[1]}
    for command, op in [
        ("/monitor", "monitors"),
        ("/notifications", "notices"),
        ("/progress", "downloads"),
        ("/history", "downloads"),
    ]:
        if words == [command]:
            return "guided", {"op": op}
    if words and words[0] == "/browse" and len(" ".join(words[1:])) <= 120:
        return "guided", {"op": "search", "query": " ".join(words[1:])}
    if words == ["/batches"]:
        return "guided", {"op": "batches"}
    return None


def callback(data: Any) -> dict[str, Any] | None:
    if not isinstance(data, str):
        return None
    match = re.fullmatch(r"g:([0-9a-f]{32}):([0-9]{1,2}):([A-Za-z0-9_-]{16})", data)
    if not match:
        return None
    return {
        "menu_id": str(uuid.UUID(match[1])),
        "index": int(match[2]),
        "token_hash": digest(match[3]),
    }


def release_label(choice: dict[str, Any]) -> str:
    audio, quality = choice.get("audio") or {}, choice["quality"]
    group = audio.get("group") or {}
    return (
        f"{compact(choice['provider'], 24)} · {quality['resolution']}p {quality['video_codec']} · "
        f"{audio.get('language', '?')} {audio.get('kind', '?').replace('_', ' ')} · "
        f"{compact(group.get('name', 'group unverified'), 40)}"
    )


class GuidedChat:
    def __init__(self, db: Database, settings: Settings):
        self.db, self.settings = db, settings
        self.batches = Batches(db, settings)
        self.planning = self.batches.planning

    async def handle(self, event_id: uuid.UUID, binding_id: uuid.UUID, current: Principal) -> None:
        try:
            await self._handle(event_id, binding_id, current)
        except RemoteMenu as pending:
            # Roll back read locks before any external I/O, then repeat authority,
            # menu expiry and event-state checks before publishing the result.
            from media_platform.metadata import Metadata

            metadata = Metadata(self.db, self.settings)
            action = pending.action
            try:
                if action["op"].startswith("anime_"):
                    from media_platform.provider_onboarding import ProviderOnboarding

                    result = await ProviderOnboarding(self.db, self.settings).fetch(
                        pending.profile_id, action, current
                    )
                else:
                    result = (
                        await metadata.search(pending.profile_id, action["query"], current)
                        if action["op"] == "meta_search"
                        else await metadata.preview(pending.profile_id, action["show_id"], current)
                    )
            except AppError as error:
                result = {"error": error.code}
            await self._handle(event_id, binding_id, current, (fingerprint(action), result))

    async def _handle(
        self,
        event_id: uuid.UUID,
        binding_id: uuid.UUID,
        current: Principal,
        prefetched: tuple[str, dict[str, Any]] | None = None,
    ) -> None:
        async with self.planning.catalogue.write() as session:
            from media_platform.guided_provider import GuidedProvider

            locked_action = await GuidedProvider.lock_edit(session, event_id, binding_id)
            # The lock-order probe read menu/event rows before serialization; reload
            # them below so concurrent approval replay sees the committed receipt.
            session.expire_all()
            binding = await ChatControls(self.db, self.settings).binding(
                session, binding_id, current
            )
            event = await session.get(TelegramEvent, event_id, with_for_update=True)
            if (
                not event
                or event.binding_id != binding.id
                or event.kind not in {"guided", "guided_callback"}
            ):
                raise AppError(404, "not_found", "Menu request not found.")
            if event.state != "pending":
                return
            now = await session.scalar(select(func.clock_timestamp()))
            assert now
            if now - event.created_at > timedelta(minutes=5):
                raise conflict("menu_expired")
            source = None
            index = 0
            action = dict(event.payload)
            if event.kind == "guided_callback":
                source = await session.get(
                    ChatMenu, uuid.UUID(action["menu_id"]), with_for_update=True
                )
                index = action["index"]
                if (
                    not source
                    or source.binding_id != binding.id
                    or not source.token_hash
                    or not hmac.compare_digest(source.token_hash, action["token_hash"])
                    or source.expires_at <= now
                    or not 0 <= index < len(source.options)
                ):
                    raise conflict("menu_expired_or_invalid")
                action = source.options[index]
                if str(index) in source.results:
                    result = source.results[str(index)]
                    action = (
                        {"op": "receipt", "text": result["text"]}
                        if isinstance(result, dict)
                        else {"op": "batch", "batch_id": result}
                    )
            if locked_action and action["op"] != "receipt" and fingerprint(action) != locked_action:
                raise conflict("provider_menu_changed")
            if action["op"] in {"meta_search", "meta_preview", "anime_search", "anime_preview"}:
                if prefetched is None:
                    raise RemoteMenu(action, binding.profile_id)
                if fingerprint(action) != prefetched[0]:
                    raise conflict("menu_changed")
                action = {**action, "fetched": prefetched[1]}
            text, options, minutes = await self.screen(
                session,
                binding,
                current,
                action,
                f"guided:{source.id if source else event.id}:{index}",
            )
            if source and action["op"] in {"confirm", "skip", "control"}:
                source.results = {**source.results, str(index): action["batch_id"]}
            elif source and action["op"] in {
                "policy_save",
                "watch_save",
                "notices_save",
                "download_save",
                "meta_import",
                "source_map_save",
                "source_create_save",
                "source_synopsis_save",
                "source_outline_save",
                "source_episode_save",
                "anime_import",
                "anime_feed_save",
                "anime_enable_save",
            }:
                source.results = {**source.results, str(index): {"text": text}}
            # Review state, outgoing capabilities and effects commit with this event.
            # No raw capability is stored in incoming payloads or menu rows.
            if options:
                token = secrets.token_urlsafe(12)
                menu = ChatMenu(
                    id=uuid.uuid4(),
                    event_id=event.id,
                    binding_id=binding.id,
                    token_hash=digest(token),
                    expires_at=now + timedelta(minutes=minutes),
                    options=[value for _, value in options],
                    results={},
                )
                assert len(options) <= 25
                session.add(menu)
                event.markup = {
                    "inline_keyboard": [
                        [
                            {
                                "text": compact(label, 55),
                                "callback_data": f"g:{menu.id.hex}:{n}:{token}",
                            }
                        ]
                        for n, (label, _) in enumerate(options)
                    ]
                }
            assert len(text.encode("utf-16-le")) // 2 <= 3900
            event.reply, event.state = text, "ready"

    async def selection(
        self, session: AsyncSession, action: dict[str, Any]
    ) -> list[tuple[CatalogueEpisode, CataloguePart]]:
        title_id = uuid.UUID(action["title_id"])
        query = (
            select(CatalogueEpisode, CataloguePart)
            .join(CataloguePart, CataloguePart.id == CatalogueEpisode.part_id)
            .where(CatalogueEpisode.title_id == title_id)
        )
        if "ids" in action:
            query = query.where(CatalogueEpisode.id.in_([uuid.UUID(i) for i in action["ids"]]))
        elif "season" in action:
            query = query.where(
                CataloguePart.season == action["season"], CataloguePart.kind.in_(["season", "cour"])
            )
        elif "part_id" in action:
            query = query.where(CataloguePart.id == uuid.UUID(action["part_id"]))
        rows = [(e, p) for e, p in (await session.execute(query.limit(201))).all()]
        if not rows or len(rows) > 200:
            raise AppError(
                422, "batch_episode_limit", "Select a part with between 1 and 200 known episodes."
            )
        if "ids" in action and {str(e.id) for e, _ in rows} != set(action["ids"]):
            raise conflict("episode_selection_changed")
        return sorted(rows, key=lambda pair: episode_order(pair[1], pair[0]))

    async def screen(
        self,
        session: AsyncSession,
        binding: TelegramBinding,
        current: Principal,
        action: dict[str, Any],
        key: str,
    ) -> tuple[str, list[Option], int]:
        op = action["op"]
        offset = action.get("offset", 0)
        options: list[Option] = []
        if op.startswith("anime_"):
            from media_platform.guided_provider import GuidedProvider

            return await GuidedProvider(self).screen(session, binding, current, action)
        if op == "assistant":
            from media_platform.assistant import Assistant

            turn = await session.get(
                AssistantTurn, uuid.UUID(action["turn_id"]), with_for_update=True
            )
            if (
                not turn
                or turn.actor_id != current.user.id
                or turn.session_id != current.session_id
                or turn.profile_id != binding.profile_id
            ):
                raise AppError(404, "not_found", "Assistant proposal not found.")
            profile = await session.get(Profile, binding.profile_id)
            assert profile
            value = await Assistant(self.db, self.settings).view(session, turn, profile)
            if value["state"] != "proposed":
                raise conflict("assistant_proposal_stale")
            proposal = value["proposal"]
            intent = proposal["action"]
            if intent not in {
                "discover_plot",
                "similar_titles",
                "request_batch",
                "find_missing",
                "check_dub",
                "manage_watch",
                "manage_preferences",
            }:
                return (
                    "Use " + (value["command"] or "/help") + " to review this suggestion.",
                    [],
                    15,
                )
            if intent == "discover_plot":
                next_action = {"op": "discover", "query": proposal["query"]}
            elif intent == "manage_preferences" and not proposal.get("query"):
                next_action = (
                    {"op": "policy", "scope": proposal["scope"]}
                    if proposal.get("scope")
                    else {"op": "settings"}
                )
            elif intent == "find_missing" and not proposal.get("query"):
                # Choose a title explicitly before drafting a missing-episode batch.
                next_action = {"op": "search", "query": "", "intent": "find_missing"}
            else:
                next_action = {
                    "op": "search",
                    "query": proposal["query"],
                    "intent": "similar" if intent == "similar_titles" else intent,
                    "selection_intent": proposal,
                }
            return await self.screen(session, binding, current, next_action, key)
        if op == "calendar":
            from media_platform.catalogue_schedule import calendar

            text = await calendar(
                session, binding.profile_id, offset, uuid.UUID(action["title_id"])
            )
            options = [
                ("Later air dates", {**action, "offset": offset + 5}),
                ("Back to title", {"op": "title", "title_id": action["title_id"]}),
            ]
            return text, options, 15
        if op.startswith(("meta_", "source")):
            from media_platform.guided_catalogue import GuidedCatalogue

            return await GuidedCatalogue(self).screen(session, binding, current, action)
        if op == "discover":
            from media_platform.metadata_schemas import RetrievalQuery
            from media_platform.retrieval import Retrieval

            result = await Retrieval(self.db).search(
                binding.profile_id,
                RetrievalQuery(
                    query=action.get("query"), similar_to=action.get("similar_to"), offset=offset
                ),
                current,
                existing=session,
            )
            lines = [
                "Matches from reviewed English synopses. Synopsis text stays hidden. Ranking uses text overlap, not ratings or download availability."
            ]
            for entry in result["results"]:
                lines.append(
                    f"{compact(entry['name'], 90)}: terms {', '.join(entry['matched_terms'][:8])}. Source: {entry['provider']}."
                )
                options.append((entry["name"], {"op": "title", "title_id": entry["title_id"]}))
            if result["next_offset"] is not None:
                options.append(("More matches", {**action, "offset": result["next_offset"]}))
            if not options:
                lines.append(
                    "No reviewed matches. Add and review English metadata with /metadata; an empty result does not establish that a title does not exist."
                )
            return "\n".join(lines), options, 15
        if op == "receipt":
            return (
                "Already applied.\n" + action["text"],
                [("Preferences", {"op": "settings"}), ("Progress", {"op": "downloads"})],
                15,
            )
        if op in {"settings", "monitors"} or op.startswith(("policy", "watch", "notices")):
            return await GuidedSettings(self).screen(session, binding, current, action)
        if op.startswith("download"):
            from media_platform.guided_downloads import GuidedDownloads

            return await GuidedDownloads(self).screen(session, binding, current, action)
        if op == "search":
            query = select(CatalogueTitle).order_by(CatalogueTitle.name, CatalogueTitle.id)
            if action.get("query"):
                query = query.where(CatalogueTitle.name.icontains(action["query"], autoescape=True))
            titles = list((await session.scalars(query.offset(offset).limit(PAGE + 1))).all())
            for title in titles[:PAGE]:
                options.append(
                    (
                        f"{title.name} ({title.year or 'year unknown'}) · {title.kind}",
                        {"op": "discover", "similar_to": str(title.id)}
                        if action.get("intent") == "similar"
                        else {
                            "op": "title",
                            "title_id": str(title.id),
                            "intent": action.get("intent"),
                            "selection_intent": action.get("selection_intent", {}),
                        },
                    )
                )
            if len(titles) > PAGE:
                options.append(("More titles", {**action, "offset": offset + PAGE}))
            return (
                "Choose the exact title. Similar names remain separate.\n"
                + (
                    "Search with /browse TITLE."
                    if titles
                    else "No local titles found. Try /provider TITLE for source discovery; new mappings need operator review."
                ),
                options,
                15,
            )
        if op == "title":
            title = await self.planning.catalogue.title(session, uuid.UUID(action["title_id"]))
            intent = action.get("intent")
            if intent == "manage_preferences":
                return await self.screen(
                    session,
                    binding,
                    current,
                    {"op": "policy", "scope": "title:" + str(title.id)},
                    key,
                )
            if intent == "manage_watch":
                return await self.screen(
                    session,
                    binding,
                    current,
                    {
                        "op": "watch_feeds",
                        "title_id": str(title.id),
                        "monitoring_intent": action.get("selection_intent", {}).get(
                            "monitoring_mode"
                        ),
                    },
                    key,
                )
            parts = list(
                (
                    await session.scalars(
                        select(CataloguePart)
                        .where(CataloguePart.title_id == title.id)
                        .order_by(CataloguePart.season, CataloguePart.number, CataloguePart.id)
                    )
                ).all()
            )
            part_choices: list[Option] = []
            selection_intent = action.get("selection_intent", {})
            if intent == "find_missing":
                selection_intent = {"batch_mode": "missing"}
            for season in sorted({p.season for p in parts if p.kind in {"season", "cour"}}):
                part_choices.append(
                    (
                        f"Season {season} — choose episodes",
                        {
                            "op": "episodes",
                            "title_id": str(title.id),
                            "season": season,
                            "selection_intent": selection_intent,
                        },
                    )
                )
            part_choices.extend(
                (
                    f"{p.kind}: {p.name}",
                    {
                        "op": "episodes",
                        "title_id": str(title.id),
                        "part_id": str(p.id),
                        "selection_intent": selection_intent,
                    },
                )
                for p in parts
            )
            options = part_choices[offset : offset + PAGE]
            if len(part_choices) > offset + PAGE:
                options.append(("More parts", {**action, "offset": offset + PAGE}))
            options.extend(
                [
                    ("Title preferences", {"op": "policy", "scope": "title:" + str(title.id)}),
                    ("Monitoring", {"op": "watch_feeds", "title_id": str(title.id)}),
                    ("Airing schedule", {"op": "calendar", "title_id": str(title.id)}),
                ]
            )
            return (
                f"{compact(title.name, 120)}\nChoose a season or part. Separate specials are not included in a season.",
                options,
                15,
            )
        if op == "episodes":
            episode_rows = await self.selection(session, action)
            selected = action.get("selected", [])
            if "selected" not in action and action.get("selection_intent"):
                intent = action["selection_intent"]
                requested = intent.get("episode_numbers")
                matching = [
                    str(e.id)
                    for e, p in episode_rows
                    if p.season == intent.get("season") and requested and e.number in requested
                ]
                if requested and all(
                    sum(
                        1
                        for e, p in episode_rows
                        if p.season == intent.get("season") and e.number == number
                    )
                    == 1
                    for number in requested
                ):
                    selected = matching
                elif intent.get("batch_mode") in {"all_known", "missing"}:
                    selected = [str(e.id) for e, _ in episode_rows]
                    if intent["batch_mode"] == "missing":
                        complete = set(
                            (
                                await session.scalars(
                                    select(DownloadPlan.episode_id)
                                    .join(Transfer, Transfer.plan_id == DownloadPlan.id)
                                    .where(
                                        Transfer.profile_id == binding.profile_id,
                                        Transfer.state == "completed",
                                    )
                                )
                            ).all()
                        )
                        selected = [str(e.id) for e, _ in episode_rows if e.id not in complete]
            base = {
                "title_id": action["title_id"],
                "ids": [str(e.id) for e, _ in episode_rows],
                "selected": selected,
                "candidates": action.get("candidates", {}),
                "skips": action.get("skips", []),
            }
            lines = [
                f"Selected {len(selected)} of {len(episode_rows)} known episodes. Tap to toggle, then choose releases."
            ]
            for episode, part in episode_rows[offset : offset + PAGE]:
                eid = str(episode.id)
                changed = [i for i in selected if i != eid] if eid in selected else selected + [eid]
                label = f"{'✓ ' if eid in selected else ''}S{part.season} {compact(part.name, 24)} / episode {episode.number}"
                options.append(
                    (label, {**base, "op": "episodes", "offset": offset, "selected": changed})
                )
            options.append(
                (
                    "Select all known episodes",
                    {**base, "op": "episodes", "selected": base["ids"], "offset": offset},
                )
            )
            options.append(
                ("Clear selection", {**base, "op": "episodes", "selected": [], "offset": offset})
            )
            if selected:
                options.append(("Choose releases / review", {**base, "op": "choices", "offset": 0}))
            self.pages(options, {**base, "op": "episodes"}, offset, len(episode_rows))
            return "\n".join(lines), options, 15
        if op in {"choices", "release", "choose"}:
            selected = action["selected"]
            episode_rows = await self.selection(
                session, {"title_id": action["title_id"], "ids": selected}
            )
            base = {k: action[k] for k in ("title_id", "ids", "selected", "candidates", "skips")}
            if op == "choose":
                candidate = await session.get(ReleaseCandidate, uuid.UUID(action["candidate_id"]))
                if (
                    not candidate
                    or candidate.version != action["candidate_version"]
                    or candidate.fingerprint != action["candidate_fingerprint"]
                ):
                    raise conflict("release_choice_changed")
                base["candidates"] = {
                    **base["candidates"],
                    action["episode_id"]: {
                        "id": action["candidate_id"],
                        "version": candidate.version,
                        "fingerprint": candidate.fingerprint,
                    },
                }
                return await self.screen(session, binding, current, {**base, "op": "choices"}, key)
            if op == "release":
                target_episode = next(
                    (e for e, _ in episode_rows if str(e.id) == action["episode_id"]), None
                )
                if not target_episode:
                    raise conflict("episode_selection_changed")
                profile = await self.planning.profile(
                    session, binding.profile_id, current, owner=True
                )
                title = await self.planning.catalogue.title(session, target_episode.title_id)
                policy = await self.planning.effective_policy(session, profile, title)
                choices = await self.planning._choices(session, target_episode.id, policy, None)
                lines = [
                    f"Episode {target_episode.number}: release and DUB choices.\nSaved audio/quality policy applies to every choice."
                ]
                for choice in choices[offset : offset + PAGE]:
                    label = release_label(choice)
                    lines.append(
                        label
                        + (
                            ""
                            if choice["eligible"]
                            else "\nBlocked: " + ", ".join(choice["reasons"])
                        )
                    )
                    if choice["eligible"]:
                        options.append(
                            (
                                label,
                                {
                                    **base,
                                    "op": "choose",
                                    "episode_id": str(target_episode.id),
                                    "candidate_id": choice["candidate_id"],
                                    "candidate_version": choice["candidate_version"],
                                    "candidate_fingerprint": choice["dependencies"][
                                        "candidate_fingerprint"
                                    ],
                                },
                            )
                        )
                self.pages(
                    options,
                    {**base, "op": "release", "episode_id": str(target_episode.id)},
                    offset,
                    len(choices),
                )
                options.append(("Back to selection", {**base, "op": "choices"}))
                options.append(
                    (
                        "Use saved policy for this episode",
                        {
                            **base,
                            "op": "choices",
                            "candidates": {
                                k: v
                                for k, v in base["candidates"].items()
                                if k != str(target_episode.id)
                            },
                        },
                    )
                )
                return (
                    "\n\n".join(lines)
                    + ("\nNo reviewed releases available." if not choices else ""),
                    options,
                    15,
                )
            lines = [
                f"{len(selected)} selected episodes. Unchanged choices use your saved DUB/quality policy.\nChoose a release below or review the ordered batch."
            ]
            for episode, part in episode_rows[offset : offset + PAGE]:
                label = f"S{part.season} / episode {episode.number}"
                if str(episode.id) in base["skips"]:
                    lines.append(label + " — explicitly skipped")
                    options.append(
                        (
                            "Include " + label,
                            {
                                **base,
                                "op": "choices",
                                "skips": [i for i in base["skips"] if i != str(episode.id)],
                            },
                        )
                    )
                else:
                    selected_choice = base["candidates"].get(str(episode.id))
                    lines.append(
                        label + (" — selected release" if selected_choice else " — saved policy")
                    )
                    options.append(
                        (
                            f"DUB / release: {label}",
                            {**base, "op": "release", "episode_id": str(episode.id)},
                        )
                    )
            self.pages(options, {**base, "op": "choices"}, offset, len(episode_rows))
            options.append(("Review ordered batch", {**base, "op": "review"}))
            options.append(("Edit episodes", {**base, "op": "episodes"}))
            return "\n".join(lines), options, 15
        if op == "review":
            # Explicit choices cannot silently pick up revised source evidence.
            for eid, choice in action["candidates"].items():
                if eid not in action["selected"] or eid in action["skips"]:
                    continue
                candidate = await session.get(ReleaseCandidate, uuid.UUID(choice["id"]))
                if (
                    not candidate
                    or candidate.version != choice["version"]
                    or candidate.fingerprint != choice["fingerprint"]
                ):
                    raise conflict("release_choice_changed")
            data = BatchCreate(
                profile_id=binding.profile_id,
                title_id=uuid.UUID(action["title_id"]),
                scope="episodes",
                episode_ids=[uuid.UUID(i) for i in action["selected"]],
                skip_episode_ids=[uuid.UUID(i) for i in action["skips"] if i in action["selected"]],
                candidates={
                    uuid.UUID(e): uuid.UUID(c["id"])
                    for e, c in action["candidates"].items()
                    if e in action["selected"] and e not in action["skips"]
                },
            )
            review = await self.batches.create(data, key, current, existing=session)
            return await self.screen(
                session,
                binding,
                current,
                {"op": "review_page", "batch_id": str(review["id"]), "draft": action, "offset": 0},
                key,
            )
        if op in {"review_page", "batch", "skip_review", "skip", "confirm", "control"}:
            batch_id = uuid.UUID(action["batch_id"])
            row, _, _, _ = await self.batches.owned(session, batch_id, current)
            if row.profile_id != binding.profile_id:
                raise AppError(404, "not_found", "Batch not found.")
            if op == "confirm":
                # Match execute's profile/plan -> admission -> registry/source order.
                # Confirmation takes the registry lock, so fence admission first.
                await session.execute(sql_text("SELECT pg_advisory_xact_lock(719001)"))
                confirmed = await self.batches.confirm(
                    batch_id,
                    ConfirmPlan(version=action["version"], token=SecretStr("0" * 43)),
                    current,
                    existing=session,
                    token_hash=action["confirmation_hash"],
                )
                await self.batches.execute(
                    batch_id, BatchExecute(version=confirmed["version"]), current, existing=session
                )
                audit(session, "chat.batch_confirmed", current.user.id, row.id)
                return await self.screen(
                    session, binding, current, {"op": "batch", "batch_id": str(batch_id)}, key
                )
            if op == "skip":
                await self.batches.skip(
                    batch_id,
                    BatchSkip(
                        version=action["version"],
                        episode_id=uuid.UUID(action["episode_id"]),
                        confirm=True,
                    ),
                    current,
                    existing=session,
                )
                return await self.screen(
                    session, binding, current, {"op": "batch", "batch_id": str(batch_id)}, key
                )
            view = await self.batches.view(session, row)
            if op == "control":
                item = next(
                    (i for i in view["items"] if str(i["episode_id"]) == action["episode_id"]), None
                )
                if not item or not item["transfer"]:
                    raise conflict("batch_item_changed")
                await self.batches.downloads.action(
                    item["transfer"].id,
                    TransferAction(version=action["version"], action=action["control"]),
                    current,
                    existing=session,
                )
                return await self.screen(
                    session, binding, current, {"op": "batch", "batch_id": str(batch_id)}, key
                )
            if op == "skip_review":
                item = next(
                    (i for i in view["items"] if str(i["episode_id"]) == action["episode_id"]), None
                )
                if not item or item["skipped"] or row.state != "executed" or row.sequence_suspended:
                    raise conflict("batch_item_not_skippable")
                text = f"Skip {compact(item['label'], 100)} in this batch?\nOther batches may still require it. This does not cancel transfers or delete media.\nPause/cancel a queued or running transfer before skipping."
                return (
                    text,
                    [
                        (
                            "Confirm skip",
                            {
                                "op": "skip",
                                "batch_id": str(batch_id),
                                "episode_id": action["episode_id"],
                                "version": row.version,
                            },
                        ),
                        ("Back", {"op": "batch", "batch_id": str(batch_id)}),
                    ],
                    2,
                )
            title = await self.planning.catalogue.title(session, row.title_id)
            sequence = view["sequence"]
            lines = [
                f"{compact(title.name, 90)} — {'Review' if op == 'review_page' else row.state}\n{len(view['items'])} episodes · {sequence['completed']} completed · {sequence['skipped']} skipped.\nOrder: one episode at a time, after verified import."
            ]
            for item in view["items"][offset : offset + PAGE]:
                state = (
                    "skipped"
                    if item["skipped"]
                    else item["transfer"].state
                    if item["transfer"]
                    else item["disposition"]
                )
                line = f"{item['position']}. {compact(item['label'], 65)} — {state}"
                selected = item["plan"].snapshot.get("selected") if item["plan"] else None
                if selected and not item["skipped"]:
                    line += "\n" + release_label(selected)
                if item["transfer"] and item["transfer"].waiting_for_label:
                    line += "\nWaiting for " + compact(item["transfer"].waiting_for_label, 65)
                if item["disposition"] == "blocked" and not item["skipped"]:
                    line += "\n" + compact(
                        ", ".join(item["plan"].snapshot["reasons"])
                        if item["plan"]
                        else "unavailable",
                        90,
                    )
                    if op == "review_page":
                        draft = action["draft"]
                        options.append(
                            (
                                f"Skip gap at position {item['position']} and re-review",
                                {
                                    **draft,
                                    "op": "review",
                                    "skips": sorted(
                                        set(draft["skips"] + [str(item["episode_id"])])
                                    ),
                                },
                            )
                        )
                if (
                    op == "batch"
                    and row.state == "executed"
                    and row.sequential
                    and not row.sequence_suspended
                    and not item["skipped"]
                    and state != "completed"
                ):
                    transfer = item["transfer"]
                    if transfer and transfer.state in {
                        "queued",
                        "downloading",
                        "verifying",
                        "importing",
                        "paused",
                        "failed",
                    }:
                        control = (
                            "pause"
                            if transfer.state in {"queued", "downloading", "verifying", "importing"}
                            and transfer.job_state != "failed"
                            else "resume"
                        )
                        options.append(
                            (
                                f"{control.title()} position {item['position']}",
                                {
                                    "op": "download_review" if control == "pause" else "control",
                                    "batch_id": str(batch_id),
                                    "batch_version": row.version,
                                    "transfer_id": str(transfer.id),
                                    "episode_id": str(item["episode_id"]),
                                    "version": transfer.version,
                                    "control": control,
                                },
                            )
                        )
                    if transfer and transfer.state not in {"completed", "cancelled"}:
                        options.append(
                            (
                                f"Cancel position {item['position']}",
                                {
                                    "op": "download_review",
                                    "transfer_id": str(transfer.id),
                                    "version": transfer.version,
                                    "control": "cancel",
                                },
                            )
                        )
                    options.append(
                        (
                            f"Review skip at position {item['position']}",
                            {
                                "op": "skip_review",
                                "batch_id": str(batch_id),
                                "episode_id": str(item["episode_id"]),
                            },
                        )
                    )
                lines.append(line)
            self.pages(options, action, offset, len(view["items"]))
            if row.sequence_suspended:
                lines.append("Restored batch is suspended. Review recovery in the app.")
            if op == "review_page":
                if view["sequence"]["gaps"]:
                    lines.append("Gaps must be resolved or explicitly skipped before confirmation.")
                elif row.state == "proposed" and offset + PAGE >= len(view["items"]):
                    challenge = await self.batches.challenge(
                        batch_id, PlanVersion(version=row.version), current, existing=session
                    )
                    options.append(
                        (
                            "Confirm sequential downloads",
                            {
                                "op": "confirm",
                                "batch_id": str(batch_id),
                                "version": challenge["version"],
                                "confirmation_hash": digest(challenge["token"]),
                            },
                        )
                    )
                    lines.append(
                        "No download starts until you confirm. Confirmation expires in 2 minutes."
                    )
                    options.append(("Change selection", {**action["draft"], "op": "choices"}))
                    return "\n\n".join(lines), options, 2
                options.append(("Change selection", {**action["draft"], "op": "choices"}))
            else:
                options.append(
                    ("Refresh batch", {"op": "batch", "batch_id": str(batch_id), "offset": offset})
                )
            return "\n\n".join(lines), options, 15
        if op == "batches":
            batch_rows = list(
                (
                    await session.scalars(
                        select(DownloadBatch)
                        .where(
                            DownloadBatch.profile_id == binding.profile_id,
                            DownloadBatch.actor_id == current.user.id,
                        )
                        .order_by(DownloadBatch.created_at.desc(), DownloadBatch.id)
                        .offset(offset)
                        .limit(PAGE + 1)
                    )
                ).all()
            )
            for batch in batch_rows[:PAGE]:
                title = await self.planning.catalogue.title(session, batch.title_id)
                options.append(
                    (
                        f"{title.name} · {batch.state} · {batch.created_at:%d %b %H:%M}",
                        {"op": "batch", "batch_id": str(batch.id)},
                    )
                )
            if len(batch_rows) > PAGE:
                options.append(("Older batches", {"op": "batches", "offset": offset + PAGE}))
            return (
                "Your recent batch requests."
                if batch_rows
                else "No batch requests. Start with /browse TITLE.",
                options,
                15,
            )
        raise AppError(422, "menu_action_invalid", "Unsupported menu action.")

    @staticmethod
    def pages(options: list[Option], action: dict[str, Any], offset: int, count: int) -> None:
        if offset:
            options.append(("Previous page", {**action, "offset": max(0, offset - PAGE)}))
        if offset + PAGE < count:
            options.append(("Next page", {**action, "offset": offset + PAGE}))
