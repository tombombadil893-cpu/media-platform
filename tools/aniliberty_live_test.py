"""Operator-driven household test. Media acquisition is exclusively queued through the API.

Run as media-platform with MEDIA_CONFIG set, using the installed wheel. All credentials
and receipts stay in the service's private Linux directory. No fixture data is installed.
"""

import argparse
import asyncio
import hashlib
import json
import os
import secrets
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pydantic import SecretStr
from sqlalchemy import select

from media_platform.config import load_settings
from media_platform.db import Database
from media_platform.models import TorrentResource
from media_platform.schemas import UserCreate
from media_platform.security import Security

PRIVATE = Path("/var/lib/media-platform/live-test")
EPISODE = "95c2e70a-789e-11ec-ae92-0242ac120002"
SELECTION = {
    "release_id": 7264,
    "torrent_id": 5404,
    "episode_id": EPISODE,
    "ordinal": 1,
    "info_hash": "c37c5f78b7194b036d984565902ddfefe3583581",
    "file_index": 6,
    "file_name": "Miira_no_kaikata_[01]_[AniLibria_TV]_[HDTVRip_720p].mkv",
    "size_bytes": 295290777,
}
REVIEW = "User-authorized household test; official AniLiberty API and household-viewing publication reviewed 2026-11-24. No access restrictions bypassed."


def save(path, value):
    temporary = path.with_suffix(".new")
    with temporary.open("w", encoding="utf-8") as f:
        json.dump(value, f, ensure_ascii=True, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(temporary, path)


async def credentials():
    path = PRIVATE / "credentials.json"
    if path.exists():
        return json.loads(path.read_text())
    values = {"username": "household", "password": secrets.token_urlsafe(36)}
    db = Database(load_settings())
    try:
        await Security(db, load_settings()).create_user(
            UserCreate(
                username=values["username"], password=SecretStr(values["password"]), role="admin"
            ),
            bootstrap=True,
        )
        save(path, values)
        return values
    finally:
        await db.close()


class Client:
    def __init__(self, credentials):
        # WSL may cold-start the distro between operator invocations. Wait before
        # login; never blindly retry a mutation whose response was interrupted.
        deadline = time.monotonic() + 45
        while True:
            try:
                with urllib.request.urlopen(
                    "http://127.0.0.1:8765/health/ready", timeout=2
                ) as response:
                    if response.status == 200:
                        break
            except OSError:
                pass
            if time.monotonic() >= deadline:
                raise RuntimeError("Application readiness timed out")
            time.sleep(1)
        self.token = None
        self.token = self.call("POST", "/auth/login", credentials)["access_token"]

    def call(self, method, path, data=None):
        headers = {"Content-Type": "application/json"}
        if path == "/planning/plans" and method == "POST":
            headers["Idempotency-Key"] = (
                "live-" + hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
            )
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        request = urllib.request.Request(
            "http://127.0.0.1:8765/api/v1" + path,
            data=json.dumps(data).encode() if data is not None else None,
            headers=headers,
            method=method,
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                body = response.read(2097152)
                return json.loads(body) if body else None
        except urllib.error.HTTPError as error:
            # Only report the application's fixed error code, never request data/tokens.
            try:
                value = json.load(error)
                code = value.get("error", {}).get("code", "request_rejected")
            except Exception:
                code = "request_rejected"
            raise RuntimeError(f"API {method} {path}: {error.code} {code}") from None


async def resource(candidate):
    import uuid

    db = Database(load_settings())
    try:
        async with db.sessions() as session:
            row = await session.scalar(
                select(TorrentResource)
                .where(
                    TorrentResource.candidate_id == uuid.UUID(candidate),
                    TorrentResource.retired.is_(False),
                )
                .order_by(TorrentResource.expires_at.desc())
            )
            return str(row.id) if row else None
    finally:
        await db.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "action", choices=["configure", "map", "queue", "status", "resume", "finalize"]
    )
    args = parser.parse_args()
    os.umask(0o077)
    PRIVATE.mkdir(mode=0o700, exist_ok=True)
    state_path = PRIVATE / "receipt.json"
    state = json.loads(state_path.read_text()) if state_path.exists() else {}
    client = Client(asyncio.run(credentials()))

    def remember(key, value):
        state[key] = value
        save(state_path, state)
        return value

    try:
        if args.action == "configure":
            if "profile" not in state:
                remember(
                    "profile",
                    client.call(
                        "POST", "/profiles", {"name": "Household", "anime_audio_language": "ru"}
                    )["id"],
                )
            if "title" not in state:
                remember(
                    "title",
                    client.call(
                        "POST",
                        "/catalogue/titles",
                        {
                            "name": "How to Keep a Mummy",
                            "kind": "anime",
                            "format": "series",
                            "year": 2018,
                            "aliases": [
                                {"text": "Miira no Kaikata", "language": "ja-Latn"},
                                {"text": "Как вырастить мумию", "language": "ru"},
                            ],
                        },
                    )["id"],
                )
            if "part" not in state:
                remember(
                    "part",
                    client.call(
                        "POST",
                        f"/catalogue/titles/{state['title']}/parts",
                        {"kind": "season", "season": 1, "number": 1, "name": "Season 1"},
                    )["id"],
                )
            if "episode" not in state:
                remember(
                    "episode",
                    client.call(
                        "POST", f"/catalogue/parts/{state['part']}/episodes", {"number": 1}
                    )["id"],
                )
            if "source" not in state:
                remember(
                    "source",
                    client.call(
                        "POST",
                        "/catalogue/observations",
                        {
                            "provider": "aniliberty",
                            "source_id": "7264",
                            "observed_at": datetime.now(UTC).isoformat(),
                            "titles": [{"text": "Miira no Kaikata", "language": "und"}],
                            "kind": "anime",
                            "format": "series",
                            "year": 2018,
                        },
                    )["record_id"],
                )
            if "permission" not in state:
                client.call(
                    "PUT", "/planning/sources/aniliberty", {"allow_torrent": True, "reason": REVIEW}
                )
                remember("permission", True)
            if "policy" not in state:
                client.call(
                    "PUT",
                    f"/planning/profiles/{state['profile']}/policies/anime",
                    {
                        "rules": {
                            "audio_mode": "any_voice",
                            "audio_language": "ru",
                            "resolutions": [720],
                            "hdr": "allow",
                            "protocols": ["torrent"],
                            "allowed_providers": ["aniliberty"],
                            "allow_deferred_probe": True,
                        }
                    },
                )
                remember("policy", True)
            if "feed" not in state:
                now = datetime.now(UTC)
                feed = client.call(
                    "PUT",
                    "/tracking/feeds",
                    {
                        "record_id": state["source"],
                        "adapter": "aniliberty_v1",
                        "anime_selection": SELECTION,
                        "endpoint": "https://api.anilibria.app/api/v1/anime/releases/7264",
                        "interval_seconds": 60,
                        "permission_basis": "provider_permission",
                        "permission_reason": REVIEW,
                        "permission_reference": "https://aniliberty.top/rules",
                        "reviewed_at": now.isoformat(),
                        "permission_expires_at": (now + timedelta(days=30)).isoformat(),
                        "trust_release_metadata": True,
                    },
                )
                remember("feed", feed["id"])
            print(
                json.dumps(
                    {
                        "status": "configured",
                        "profile_id": state["profile"],
                        "feed_id": state["feed"],
                        "title": "How to Keep a Mummy",
                        "episode": 1,
                    }
                )
            )
        elif args.action == "map":
            feed = next(
                f for f in client.call("GET", "/tracking/feeds") if f["id"] == state["feed"]
            )
            if not feed["last_success_at"] or feed["error_code"]:
                raise RuntimeError(
                    "Provider has no healthy live observation: " + str(feed["error_code"])
                )
            observation = client.call("GET", f"/catalogue/sources/{state['source']}/observations")[
                0
            ]
            if not any(
                e["source_episode_id"] == EPISODE and e["number"] == "1"
                for e in observation["payload"]["episodes"]
            ):
                raise RuntimeError("Live episode identity differs from reviewed selection")
            if not state.get("mapped"):
                mapping = client.call(
                    "PUT",
                    f"/catalogue/sources/{state['source']}/mapping",
                    {
                        "state": "confirmed",
                        "title_id": state["title"],
                        "part_id": state["part"],
                        "observation_revision": observation["revision"],
                        "reason": "Reviewed official release 7264: Miira no Kaikata, 2018 TV series, season 1.",
                    },
                )
                client.call(
                    "PUT",
                    f"/catalogue/sources/{state['source']}/episodes/{EPISODE}/mapping",
                    {
                        "episode_id": state["episode"],
                        "mapping_version": mapping["version"],
                        "observation_revision": observation["revision"],
                        "reason": "Reviewed provider episode ordinal 1 and metainfo file index 6 with exact episode-01 filename and size.",
                    },
                )
                remember("mapped", True)
            print(json.dumps({"status": "mapped", "observation_revision": observation["revision"]}))
        elif args.action == "queue":
            if state.get("transfer"):
                print(json.dumps({"status": "already_queued", "transfer_id": state["transfer"]}))
                return
            preview = client.call(
                "GET", f"/planning/profiles/{state['profile']}/episodes/{state['episode']}/preview"
            )
            save(PRIVATE / "preview.json", preview)
            choices = preview.get("candidates", preview.get("choices", []))
            eligible = [c for c in choices if c.get("eligible")]
            if len(eligible) != 1:
                raise RuntimeError(
                    "Expected one eligible live candidate; review private preview.json"
                )
            candidate = eligible[0]["candidate_id"]
            resource_id = asyncio.run(resource(candidate))
            if not resource_id:
                raise RuntimeError("Provider has not registered a torrent resource")
            plan = client.call(
                "POST",
                "/planning/plans",
                {
                    "profile_id": state["profile"],
                    "episode_id": state["episode"],
                    "mode": "manual",
                    "candidate_id": candidate,
                },
            )
            challenge = client.call(
                "POST", f"/planning/plans/{plan['id']}/challenge", {"version": plan["version"]}
            )
            confirmed = client.call(
                "POST",
                f"/planning/plans/{plan['id']}/confirm",
                {"version": challenge["version"], "token": challenge["token"]},
            )
            transfer = client.call(
                "POST",
                "/downloads/execute",
                {
                    "plan_id": plan["id"],
                    "version": confirmed["version"],
                    "resource_id": resource_id,
                },
            )
            remember("transfer", transfer["id"])
            print(
                json.dumps(
                    {
                        "status": transfer["state"],
                        "transfer_id": transfer["id"],
                        "size_bytes": transfer["size_bytes"],
                    }
                )
            )
        elif args.action == "finalize":
            transfer = client.call("GET", f"/downloads/{state['transfer']}")
            if transfer["state"] != "completed":
                raise RuntimeError("Finish the live import before changing the test policy")
            if not state.get("group"):
                group = client.call("POST", "/planning/dub-groups", {"name": "AniLiberty"})
                remember("group", group["id"])
            if not state.get("group_alias"):
                client.call(
                    "PUT",
                    "/planning/dub-aliases",
                    {
                        "provider": "aniliberty",
                        "label": "AniLiberty",
                        "group_id": state["group"],
                        "reason": "Reviewed official publisher identity and Russian voice credits for the selected release.",
                    },
                )
                remember("group_alias", True)
            if not state.get("title_policy"):
                base = client.call("GET", f"/planning/profiles/{state['profile']}/policies/anime")
                target = client.call(
                    "GET", f"/planning/profiles/{state['profile']}/policies/title:{state['title']}"
                )
                client.call(
                    "PUT",
                    f"/planning/profiles/{state['profile']}/policies/title:{state['title']}",
                    {"version": target["version"], "rules": base["stored_rules"]},
                )
                client.call(
                    "PUT",
                    f"/planning/profiles/{state['profile']}/policies/anime",
                    {"version": base["version"], "rules": {"audio_mode": "any_voice"}},
                )
                remember("title_policy", True)
            if not state.get("polling_finalized"):
                feed = next(
                    f for f in client.call("GET", "/tracking/feeds") if f["id"] == state["feed"]
                )
                keys = [
                    "record_id",
                    "version",
                    "enabled",
                    "permission_basis",
                    "permission_reason",
                    "permission_reference",
                    "reviewed_at",
                    "permission_expires_at",
                    "trust_release_metadata",
                ]
                values = {k: feed[k] for k in keys}
                values.update(
                    adapter="aniliberty_v1",
                    anime_selection=SELECTION,
                    endpoint="https://api.anilibria.app/api/v1/anime/releases/7264",
                    interval_seconds=3600,
                )
                client.call("PUT", "/tracking/feeds", values)
                remember("polling_finalized", True)
            print(
                json.dumps(
                    {
                        "state": "completed",
                        "canonical_dub_group": "AniLiberty",
                        "quality_override": "this_title_only",
                        "provider_interval_seconds": 3600,
                        "automatic_downloads": False,
                    }
                )
            )
        elif args.action == "resume":
            transfer = client.call("GET", f"/downloads/{state['transfer']}")
            result = client.call(
                "POST",
                f"/downloads/{state['transfer']}/actions",
                {"action": "resume", "version": transfer["version"]},
            )
            print(json.dumps({"state": result["state"], "transfer_id": result["id"]}))
        else:
            result = {
                "feed": next(
                    (
                        f
                        for f in client.call("GET", "/tracking/feeds")
                        if f["id"] == state.get("feed")
                    ),
                    None,
                )
            }
            if state.get("transfer"):
                result["transfer"] = client.call("GET", f"/downloads/{state['transfer']}")
                result["torrent"] = client.call("GET", f"/downloads/{state['transfer']}/torrent")
                if result["transfer"]["state"] == "completed":
                    result["asset"] = client.call("GET", f"/downloads/{state['transfer']}/asset")
            save(PRIVATE / "status.json", result)
            print(json.dumps(result, indent=2))
    finally:
        client.call("POST", "/auth/logout")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(
            json.dumps(
                {"error": str(error) if isinstance(error, RuntimeError) else type(error).__name__}
            )
        )
        raise SystemExit(1) from None
