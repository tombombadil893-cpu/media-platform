"""Pure policy evaluation. Evidence for voice, studio and media properties is intentionally separate."""

from dataclasses import dataclass
from typing import Any

from media_platform.planning_schemas import PolicyRules, ReleaseInput, language_key

VOICE_EVIDENCE = {"trusted_metadata", "human_verified"}
MEDIA_EVIDENCE = {*VOICE_EVIDENCE, "file_probe"}
VOICE_KINDS = {"dub", "professional_dub", "multi_voice", "single_voice", "voice_over"}


def dub_rank(rules: PolicyRules, audio: dict[str, Any] | None) -> int:
    """Rank only trusted canonical groups; a release label never acquires priority."""
    audio = audio or {}
    group = audio.get("group") or {}
    verified = audio.get("group_evidence") in VOICE_EVIDENCE and group.get("active")
    if rules.audio_mode == "upgrade_later":
        return 0 if verified and group.get("group_id") == str(rules.preferred_group_id) else 1
    if rules.audio_mode == "custom_priority":
        for index, tier in enumerate(rules.dub_tiers):
            if tier.group_id and verified and group.get("group_id") == str(tier.group_id):
                return index
            if tier.fallback == "any_voice" and audio.get("kind") in VOICE_KINDS:
                return index
            if tier.fallback == "multi_voice" and audio.get("kind") == "multi_voice":
                return index
        return len(rules.dub_tiers)
    return 0


@dataclass
class Evaluation:
    eligible: bool
    reasons: list[str]
    audio: dict[str, Any] | None
    score: list[int]
    track_rejections: list[dict[str, Any]]


def evaluate(
    rules: PolicyRules,
    release: ReleaseInput,
    provider: str,
    audio_language: str | None,
    subtitle_language: str | None,
    groups: dict[str, dict[str, Any]],
    hard_reasons: list[str],
    available_for_seconds: float = 0,
) -> Evaluation:
    reasons = list(hard_reasons)
    deferred = release.verification_mode == "torrent_probe" and rules.allow_deferred_probe
    if release.verification_mode == "torrent_probe" and not deferred:
        reasons.append("deferred_probe_not_allowed")
    if release.availability != "available":
        reasons.append("release_not_available")
    if release.protocol not in rules.protocols:
        reasons.append("protocol_not_allowed")
    if release.protocol == "torrent" and release.requires_seeding:
        reasons.append("seeding_required")
    if rules.allowed_providers and provider not in rules.allowed_providers:
        reasons.append("provider_not_allowed")
    if release.size_bytes is None:
        reasons.append("size_unknown")
    elif release.size_bytes > rules.max_size_bytes:
        reasons.append("size_limit")
    if release.quality_evidence not in MEDIA_EVIDENCE and not (
        deferred and release.resolution is None and release.video_codec is None
    ):
        reasons.append("quality_unverified")
    if release.resolution not in rules.resolutions and not (
        deferred and release.resolution is None
    ):
        reasons.append(
            "resolution_unknown" if release.resolution is None else "resolution_not_allowed"
        )
    if release.video_codec not in rules.video_codecs and not (
        deferred and release.video_codec is None
    ):
        reasons.append(
            "video_codec_unknown" if release.video_codec is None else "video_codec_not_allowed"
        )
    if release.hdr is None and not (deferred and rules.hdr == "allow"):
        reasons.append("hdr_unknown")
    elif (rules.hdr == "sdr_only" and release.hdr != "sdr") or (
        rules.hdr == "require" and release.hdr != "hdr"
    ):
        reasons.append("hdr_not_allowed")
    if audio_language is None:
        reasons.append("policy_audio_language_unknown")
    tracks = []
    rejected = []
    for track in release.audio:
        failures = []
        if language_key(track.language) != audio_language or audio_language is None:
            failures.append("audio_language_mismatch")
        if track.language_evidence not in VOICE_EVIDENCE:
            failures.append("audio_language_unverified")
        if rules.audio_mode in {"any_voice", "preferred_only", "upgrade_later", "custom_priority"}:
            if track.kind not in VOICE_KINDS:
                failures.append("voiced_audio_required")
            if track.kind_evidence not in VOICE_EVIDENCE:
                failures.append("voice_kind_unverified")
        elif rules.audio_mode == "original_audio":
            if track.kind != "original":
                failures.append("original_audio_required")
            if track.kind_evidence not in VOICE_EVIDENCE:
                failures.append("voice_kind_unverified")
        group = groups.get(track.track_id)
        rank = dub_rank(
            rules, {"group": group, "group_evidence": track.group_evidence, "kind": track.kind}
        )
        if rules.audio_mode == "custom_priority":
            if rank >= len(rules.dub_tiers):
                failures.append("no_matching_dub_tier")
            elif available_for_seconds < rules.dub_tiers[rank].wait_seconds:
                failures.append("dub_priority_wait")
        if rules.audio_mode == "preferred_only":
            if track.group_evidence not in VOICE_EVIDENCE:
                failures.append("dub_group_unverified")
            if (
                not group
                or not group["active"]
                or group["group_id"] != str(rules.preferred_group_id)
            ):
                failures.append("preferred_dub_unavailable")
        if track.codec is None and not deferred:
            failures.append("audio_codec_unknown")
        elif track.codec is not None and track.codec not in rules.audio_codecs:
            failures.append("audio_codec_not_allowed")
        if track.codec_evidence not in MEDIA_EVIDENCE and not (deferred and track.codec is None):
            failures.append("audio_codec_unverified")
        if failures:
            rejected.append({"track_id": track.track_id, "reasons": failures})
        else:
            tracks.append(track)
    if not tracks:
        reasons.append("audio_not_satisfied")
        if any("dub_priority_wait" in r["reasons"] for r in rejected):
            reasons.append("dub_priority_wait")
        if rules.audio_mode == "preferred_only":
            reasons.append("preferred_dub_unavailable")
    if rules.subtitle_requirement == "required":
        if subtitle_language is None:
            reasons.append("policy_subtitle_language_unknown")
        elif not any(
            language_key(t.language) == subtitle_language and t.language_evidence in VOICE_EVIDENCE
            for t in release.subtitles
        ):
            reasons.append("required_subtitles_missing")
    codec_order = {codec: index for index, codec in enumerate(rules.audio_codecs)}
    selected = (
        min(
            tracks,
            key=lambda t: (
                dub_rank(
                    rules,
                    {
                        "group": groups.get(t.track_id),
                        "group_evidence": t.group_evidence,
                        "kind": t.kind,
                    },
                ),
                codec_order.get(t.codec, 999) if t.codec else 999,
                t.track_id,
            ),
        )
        if tracks
        else None
    )
    audio = None
    if selected:
        audio = {
            "track_id": selected.track_id,
            "language": language_key(selected.language),
            "kind": selected.kind,
            "codec": selected.codec,
            "group": groups.get(selected.track_id),
            **(
                {"group_evidence": selected.group_evidence}
                if rules.audio_mode in {"upgrade_later", "custom_priority"}
                else {}
            ),
        }
    score = [
        rules.resolutions.index(release.resolution)
        if release.resolution in rules.resolutions
        else 999,
        rules.preferred_providers.index(provider)
        if provider in rules.preferred_providers
        else len(rules.preferred_providers),
        rules.video_codecs.index(release.video_codec)
        if release.video_codec in rules.video_codecs
        else 999,
        codec_order.get(selected.codec, 999) if selected and selected.codec else 999,
    ]
    if rules.audio_mode in {"upgrade_later", "custom_priority"}:
        score.insert(0, dub_rank(rules, audio))
    return Evaluation(not reasons, sorted(set(reasons)), audio, score, rejected)
