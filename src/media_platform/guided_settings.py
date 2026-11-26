"""Saved policy and monitoring drafts carried only by private expiring menus."""

import uuid
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from media_platform.audit import audit
from media_platform.catalogue import conflict, fingerprint
from media_platform.errors import AppError
from media_platform.models import (
    CatalogueTitle,
    DubGroup,
    Profile,
    ProfilePolicy,
    ProviderFeed,
    SourceRecord,
    TelegramBinding,
    Watch,
)
from media_platform.planning_schemas import PolicyRules, PolicySet
from media_platform.security import Principal
from media_platform.tracking import Tracking
from media_platform.tracking_schemas import WatchSet

if TYPE_CHECKING:
    from media_platform.guided_chat import GuidedChat

LABELS = {
    "audio_mode": "DUB mode",
    "audio_language": "Audio language",
    "preferred_group_id": "Preferred voice group",
    "dub_tiers": "Ordered DUB tiers",
    "resolutions": "Resolution priority",
    "video_codecs": "Video codec priority",
    "hdr": "HDR",
    "audio_codecs": "Audio codec priority",
    "max_size_bytes": "Maximum file size",
    "subtitle_requirement": "Subtitles",
    "subtitle_language": "Subtitle language",
    "protocols": "Download protocols",
    "allowed_providers": "Allowed providers",
    "preferred_providers": "Provider priority",
    "automatic_enabled": "Automatic downloads",
    "automatic_upgrades": "Automatic DUB upgrades",
    "allow_deferred_probe": "Verify torrent audio after download",
    "download_priority": "Queue priority",
}
VALUES: dict[str, list[Any]] = {
    "audio_mode": [
        "any_voice",
        "preferred_only",
        "upgrade_later",
        "custom_priority",
        "original_audio",
        "any_audio",
    ],
    "audio_language": [None, "ru", "en", "ja"],
    "subtitle_language": [None, "ru", "en", "ja"],
    "resolutions": [720, 1080, 2160],
    "video_codecs": ["h264", "hevc", "av1"],
    "audio_codecs": ["aac", "ac3", "eac3", "dts", "truehd", "flac", "opus", "mp3"],
    "hdr": ["sdr_only", "allow", "require"],
    "subtitle_requirement": ["optional", "required"],
    "protocols": ["http", "torrent"],
    "max_size_bytes": [n * 1073741824 for n in [1, 2, 5, 10, 20, 50, 100]],
    "download_priority": [-100, -10, 0, 10, 100],
    "automatic_enabled": [False, True],
    "automatic_upgrades": [False, True],
    "allow_deferred_probe": [False, True],
}
LISTS = {
    "resolutions",
    "video_codecs",
    "audio_codecs",
    "protocols",
    "allowed_providers",
    "preferred_providers",
}


def label(value: Any) -> str:
    if value is None:
        return "Use profile language"
    if isinstance(value, bool):
        return "on" if value else "off"
    return str(value).replace("_", " ")


class GuidedSettings:
    def __init__(self, guided: GuidedChat):
        self.guided, self.planning = guided, guided.planning

    async def policy_lines(self, session: AsyncSession, rules: dict[str, Any]) -> list[str]:
        groups = {str(g.id): g.name for g in (await session.scalars(select(DubGroup))).all()}
        lines = []
        for name, value in rules.items():
            if name == "preferred_group_id":
                value = groups.get(value, "none")
            elif name == "dub_tiers":
                value = (
                    "; ".join(
                        f"{groups.get(t['group_id'], t['fallback'])} after {t['wait_seconds']} seconds"
                        for t in value
                    )
                    or "none"
                )
            elif isinstance(value, list):
                value = " > ".join(map(label, value)) or "all / no priority"
            elif name == "max_size_bytes":
                value = f"{value / 1073741824:g} GiB"
            lines.append(f"{LABELS[name]}: {label(value)}")
        return lines

    async def screen(
        self,
        session: AsyncSession,
        binding: TelegramBinding,
        current: Principal,
        action: dict[str, Any],
    ) -> tuple[str, list[tuple[str, dict[str, Any]]], int]:
        op, offset = action["op"], action.get("offset", 0)
        options: list[tuple[str, dict[str, Any]]] = []
        profile = await session.get(Profile, binding.profile_id)
        assert profile
        if op == "settings":
            return (
                "Saved preferences for this profile. Changes require a separate review.",
                [
                    (f"{kind.title()} defaults", {"op": "policy", "scope": kind})
                    for kind in ["anime", "movie", "tv"]
                ]
                + [
                    ("Monitoring rules", {"op": "monitors"}),
                    ("Telegram notifications", {"op": "notices"}),
                ],
                15,
            )
        if op.startswith("policy"):
            scope = action["scope"]
            await self.planning._scope(session, scope)
            saved = await session.get(ProfilePolicy, (binding.profile_id, scope))
            base = dict(action)
            if "rules" not in base:
                inherited = saved
                if not inherited and scope.startswith("title:"):
                    title = await self.planning.catalogue.title(session, uuid.UUID(scope[6:]))
                    inherited = await session.get(ProfilePolicy, (binding.profile_id, title.kind))
                    kind = title.kind
                else:
                    kind = scope
                base.update(
                    rules=PolicyRules.model_validate(inherited.rules).model_dump(mode="json")
                    if inherited
                    else PolicyRules(
                        audio_mode="any_voice" if kind == "anime" else "original_audio"
                    ).model_dump(mode="json"),
                    version=saved.version if saved else 0,
                    profile_version=profile.version,
                )
            rules = dict(base["rules"])
            draft = {**base, "op": "policy", "offset": 0, "rules": rules}
            if op == "policy_field":
                field = action["field"]
                values = VALUES.get(field, [])
                if field in {"preferred_group_id", "dub_tiers"}:
                    groups = list(
                        (
                            await session.scalars(
                                select(DubGroup)
                                .where(DubGroup.active.is_(True))
                                .order_by(DubGroup.name, DubGroup.id)
                            )
                        ).all()
                    )
                    values = [str(g.id) for g in groups]
                    names = {str(g.id): g.name for g in groups}
                    if field == "dub_tiers":
                        values += ["any_voice", "multi_voice", "clear"]
                elif field in {"allowed_providers", "preferred_providers"}:
                    values = list(
                        (
                            await session.scalars(
                                select(SourceRecord.provider)
                                .distinct()
                                .order_by(SourceRecord.provider)
                            )
                        ).all()
                    )
                    names = {}
                else:
                    names = {}
                for value in values[offset : offset + 6]:
                    text = names.get(value, label(value))
                    if field in LISTS:
                        text = ("Remove " if value in rules[field] else "Append ") + text
                    options.append(
                        (text, {**draft, "op": "policy_value", "field": field, "value": value})
                    )
                if field == "dub_tiers" and rules["dub_tiers"]:
                    for wait in [0, 3600, 86400, 604800]:
                        options.append(
                            (
                                f"Last tier wait: {wait // 3600} hours",
                                {**draft, "op": "policy_wait", "value": wait},
                            )
                        )
                self.guided.pages(options, base, offset, len(values))
                options.append(("Back to draft", draft))
                return (
                    LABELS[field]
                    + ". Lists use tap order as priority; remove and append to reorder.\nNo saved change yet.",
                    options,
                    15,
                )
            if op in {"policy_value", "policy_wait"}:
                field, value = action.get("field", "dub_tiers"), action["value"]
                if op == "policy_wait":
                    rules["dub_tiers"] = [dict(t) for t in rules["dub_tiers"]]
                    rules["dub_tiers"][-1]["wait_seconds"] = value
                elif field == "audio_mode":
                    rules.update(
                        audio_mode=value,
                        preferred_group_id=None,
                        dub_tiers=[],
                        automatic_upgrades=False,
                    )
                    if value in {"preferred_only", "upgrade_later", "custom_priority"}:
                        return await self.screen(
                            session,
                            binding,
                            current,
                            {
                                **draft,
                                "rules": rules,
                                "op": "policy_field",
                                "field": "dub_tiers"
                                if value == "custom_priority"
                                else "preferred_group_id",
                            },
                        )
                elif field == "dub_tiers":
                    tiers = list(rules["dub_tiers"])
                    if value == "clear":
                        tiers = []
                    else:
                        tiers.append(
                            {
                                "group_id": value
                                if value not in {"any_voice", "multi_voice"}
                                else None,
                                "fallback": value
                                if value in {"any_voice", "multi_voice"}
                                else None,
                                "wait_seconds": tiers[-1]["wait_seconds"] if tiers else 0,
                            }
                        )
                    rules["dub_tiers"] = tiers
                elif field in LISTS:
                    rules[field] = (
                        [v for v in rules[field] if v != value]
                        if value in rules[field]
                        else rules[field] + [value]
                    )
                else:
                    rules[field] = value
                    if field == "automatic_enabled" and not value:
                        rules["automatic_upgrades"] = False
                return await self.screen(session, binding, current, {**draft, "rules": rules})
            title_label = scope
            if scope.startswith("title:"):
                title_label = (
                    await self.planning.catalogue.title(session, uuid.UUID(scope[6:]))
                ).name[:100] + " (title override)"
            if op in {"policy_review", "policy_save"}:
                try:
                    data = PolicySet(
                        version=base["version"], rules=PolicyRules.model_validate(rules)
                    )
                except ValidationError:
                    return (
                        "Draft is incomplete or inconsistent. Choose a DUB group/valid ordered tiers and at least one resolution, codec and protocol. Automatic upgrades require an upgrade mode and automatic downloads.",
                        [("Edit draft", draft)],
                        15,
                    )
                if (
                    profile.version != base["profile_version"]
                    or (saved.version if saved else 0) != base["version"]
                ):
                    raise conflict("policy_review_stale")
                if op == "policy_save":
                    row = await self.planning.set_policy(
                        binding.profile_id, scope, data, current, existing=session
                    )
                    return (
                        f"Saved {title_label} preferences; version {row.version}. Existing work is rechecked against current policy. New automatic downloads still require an enabled automatic watch.",
                        [("Preferences", {"op": "settings"})],
                        15,
                    )
                lines = await self.policy_lines(session, rules)
                # Full review, including large provider/tier lists, remains paginated.
                text = "\n".join(lines)
                chunks = [text[i : i + 1400] for i in range(0, len(text), 1400)]
                page = action.get("page", 0)
                if page + 1 < len(chunks):
                    options.append(
                        ("Continue review", {**base, "op": "policy_review", "page": page + 1})
                    )
                else:
                    options.append(("Save reviewed preferences", {**base, "op": "policy_save"}))
                options.append(("Edit draft", draft))
                return (
                    f"Review {title_label}; saved version {base['version']}. Page {page + 1}/{len(chunks)}.\n{chunks[page]}\nNo change yet. Automatic grants can authorize future downloads without individual confirmations. Existing title overrides take precedence over defaults.",
                    options,
                    2,
                )
            fields = list(LABELS)
            for field in fields[offset : offset + 6]:
                options.append(
                    (LABELS[field], {**base, "op": "policy_field", "field": field, "offset": 0})
                )
            self.guided.pages(options, {**base, "op": "policy"}, offset, len(fields))
            options.append(("Review preferences", {**draft, "op": "policy_review"}))
            lines = await self.policy_lines(session, rules)
            return (
                f"Draft: {title_label}. Saved version {base['version']}. Nothing changed until reviewed and saved.\n"
                + "\n".join(line[:180] for line in lines[offset : offset + 6]),
                options,
                15,
            )
        if op == "notices":
            return (
                f"Telegram delivery for this connection: {binding.notice_mode}. The in-app inbox is retained. Muting does not change monitoring or downloads.",
                [
                    (
                        label(mode),
                        {
                            "op": "notices_review",
                            "mode": mode,
                            "version": binding.preference_version,
                        },
                    )
                    for mode in ["all", "important", "muted"]
                ],
                15,
            )
        if op in {"notices_review", "notices_save"}:
            if binding.preference_version != action["version"]:
                raise conflict("notification_preference_stale")
            if op == "notices_save":
                binding.notice_mode, binding.preference_version = (
                    action["mode"],
                    binding.preference_version + 1,
                )
                audit(
                    session,
                    "telegram.preferences_set",
                    current.user.id,
                    binding.id,
                    notice_mode=binding.notice_mode,
                )
                return (
                    f"Telegram notifications: {binding.notice_mode}. In-app notifications remain available.",
                    [],
                    15,
                )
            return (
                f"Review Telegram notifications: {binding.notice_mode} → {action['mode']}. Important includes completed/failed downloads, provider problems and preferred DUB updates. Muting also suppresses queued notifications. No change yet.",
                [("Save notification preference", {**action, "op": "notices_save"})],
                2,
            )
        if op == "monitors":
            query = (
                select(Watch, CatalogueTitle.name)
                .join(CatalogueTitle, Watch.title_id == CatalogueTitle.id)
                .where(Watch.profile_id == binding.profile_id)
                .order_by(CatalogueTitle.name, Watch.id)
            )
            rows = list((await session.execute(query.offset(offset).limit(7))).all())
            options = [
                (f"{name} · {'on' if w.enabled else 'off'}", {"op": "watch", "watch_id": str(w.id)})
                for w, name in rows[:6]
            ]
            if len(rows) > 6:
                options.append(("More watches", {**action, "offset": offset + 6}))
            return (
                "Choose a monitoring rule. To add a watch, open a title with /browse and choose Monitoring.",
                options,
                15,
            )
        if op == "watch_feeds":
            title_id = uuid.UUID(action["title_id"])
            feeds = list(
                (await session.scalars(select(ProviderFeed).order_by(ProviderFeed.id))).all()
            )
            choices = []
            for feed in feeds:
                resolution = await self.planning.catalogue._resolve(session, feed.record_id)
                if resolution.status == "confirmed" and resolution.title_id == title_id:
                    record = await session.get(SourceRecord, feed.record_id)
                    assert record
                    watch = await session.scalar(
                        select(Watch).where(
                            Watch.profile_id == binding.profile_id,
                            Watch.record_id == feed.record_id,
                        )
                    )
                    choices.append(
                        (
                            f"{record.provider} · {record.source_id}",
                            {
                                "op": "watch",
                                "monitoring_intent": action.get("monitoring_intent"),
                                **(
                                    {"watch_id": str(watch.id)}
                                    if watch
                                    else {"feed_id": str(feed.id), "title_id": str(title_id)}
                                ),
                            },
                        )
                    )
            options = choices[offset : offset + 6]
            self.guided.pages(options, action, offset, len(choices))
            return (
                "Choose the reviewed source for monitoring. No matching source: complete provider onboarding first."
                if not choices
                else "Choose a monitoring source. Each source has its own availability and episode coverage.",
                options,
                15,
            )
        if op.startswith("watch"):
            watch = (
                await session.get(Watch, uuid.UUID(action["watch_id"]))
                if "watch_id" in action
                else None
            )
            if "watch_id" in action and (not watch or watch.profile_id != binding.profile_id):
                raise AppError(404, "not_found", "Watch not found.")
            watch_values = action.get("watch_values") or (
                WatchSet.model_validate(
                    {k: getattr(watch, k) for k in WatchSet.model_fields}
                ).model_dump(mode="json")
                if watch
                else WatchSet(
                    feed_id=uuid.UUID(action["feed_id"]), title_id=uuid.UUID(action["title_id"])
                ).model_dump(mode="json")
            )
            if "watch_values" not in action and action.get("monitoring_intent"):
                watch_values = {**watch_values, "monitoring_mode": action["monitoring_intent"]}
            watch_data = WatchSet.model_validate(watch_values)
            watch_feed = await session.get(ProviderFeed, watch_data.feed_id)
            if not watch_feed:
                raise AppError(404, "not_found", "Feed not found.")
            existing = await session.scalar(
                select(Watch).where(
                    Watch.profile_id == binding.profile_id, Watch.record_id == watch_feed.record_id
                )
            )
            if (existing.version if existing else 0) != watch_data.version:
                raise conflict("watch_review_stale")
            resolution = await self.planning.catalogue._resolve(session, watch_feed.record_id)
            if resolution.status != "confirmed" or resolution.title_id != watch_data.title_id:
                raise conflict("confirmed_title_required")
            title = await self.planning.catalogue.title(session, watch_data.title_id)
            effective = await self.planning.effective_policy(session, profile, title)
            snapshot = fingerprint(
                {
                    "watch_values": watch_values,
                    "watch_feed": watch_feed.version,
                    "mapping": resolution.model_dump(mode="json"),
                    "policy": effective,
                }
            )
            base = {**action, "watch_values": watch_values, "op": "watch"}
            if op == "watch_save":
                if action["snapshot"] != snapshot:
                    raise conflict("watch_review_stale")
                saved_watch = await Tracking(self.guided.db, self.guided.settings).set_watch(
                    binding.profile_id, watch_data, current, existing=session
                )
                return (
                    f"Saved monitoring for {title.name[:100]}; version {saved_watch.version}; enabled {saved_watch.enabled}; automatic {saved_watch.automatic}; {saved_watch.monitoring_mode}.",
                    [("Monitoring", {"op": "monitors"})],
                    15,
                )
            description = f"{title.name[:100]}\nEnabled: {label(watch_data.enabled)}. Automatic watch grant: {label(watch_data.automatic)}. Notifications: {label(watch_data.notifications)}. Mode: {label(watch_data.monitoring_mode)}.\nAutomatic policy: {label(effective['rules']['automatic_enabled'])}. Both grants and current source permission are required for automatic acquisition. Enabling both can queue existing/future eligible episodes without another confirmation.\nExisting downloads and media are preserved."
            if op == "watch_review":
                return (
                    "Review monitoring changes.\n" + description,
                    [
                        (
                            "Save reviewed monitoring",
                            {**base, "op": "watch_save", "snapshot": snapshot},
                        ),
                        ("Edit draft", base),
                    ],
                    2,
                )
            for field in ["enabled", "automatic", "notifications"]:
                options.append(
                    (
                        f"{field.title()}: {label(not watch_values[field])}",
                        {**base, "watch_values": {**watch_values, field: not watch_values[field]}},
                    )
                )
            for mode in ["existing_only", "future_only", "existing_and_future"]:
                options.append(
                    (
                        label(mode),
                        {**base, "watch_values": {**watch_values, "monitoring_mode": mode}},
                    )
                )
            options.append(("Review monitoring", {**base, "op": "watch_review"}))
            return "Draft — nothing changed.\n" + description, options, 15
        raise AppError(422, "invalid_action", "Unsupported preference screen.")
