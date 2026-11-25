import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import SecretStr

from media_platform.schemas import UserCreate

FIXTURES = Path(__file__).parent / "fixtures/catalogue"
PREFIX = "/api/v1/catalogue"


@pytest.fixture
async def logins(app, client):
    result = {}
    for name, role in (("catalogueadmin", "admin"), ("cataloguereader", "member")):
        await app.state.security.create_user(
            UserCreate(username=name, role=role, password=SecretStr("synthetic-catalogue-password"))
        )
        login = await client.post(
            "/api/v1/auth/login",
            json={"username": name, "password": "synthetic-catalogue-password"},
        )
        assert login.status_code == 200
        result[role] = {"Authorization": "Bearer " + login.json()["access_token"]}
    return result


async def test_catalogue_api_review_flow_and_permissions(client, logins):
    admin, member = logins["admin"], logins["member"]
    title_data = json.loads((FIXTURES / "title.json").read_text())
    source_data = json.loads((FIXTURES / "observation.json").read_text())
    assert (await client.get(PREFIX + "/titles")).status_code == 401
    assert (
        await client.post(PREFIX + "/titles", headers=member, json=title_data)
    ).status_code == 403
    response = await client.post(PREFIX + "/titles", headers=admin, json=title_data)
    assert response.status_code == 201, response.text
    title = response.json()
    title_path = PREFIX + "/titles/" + title["id"]
    assert (await client.get(title_path, headers=member)).json()["name"] == title_data["name"]
    assert (await client.get(PREFIX + "/titles", headers=member)).json()[0]["id"] == title["id"]
    result = await client.get(PREFIX + "/search", params={"q": "Огни тихого моря"}, headers=member)
    assert (
        result.status_code == 200 and result.json()["candidates"][0]["title"]["id"] == title["id"]
    )
    assert (
        await client.post(
            title_path + "/aliases",
            headers=admin,
            json={"text": "Quiet Sea Fixture", "language": "en"},
        )
    ).status_code == 204
    aliases = (await client.get(title_path + "/aliases", headers=member)).json()
    extra = next(a for a in aliases if a["text"] == "Quiet Sea Fixture")
    assert (
        await client.delete(title_path + "/aliases/" + extra["id"], headers=admin)
    ).status_code == 204
    part_response = await client.post(
        title_path + "/parts",
        headers=admin,
        json={"name": "Second cour", "kind": "cour", "season": 1, "number": 2},
    )
    assert part_response.status_code == 201, part_response.text
    part = part_response.json()
    part_path = PREFIX + "/parts/" + part["id"]
    episode_response = await client.post(
        part_path + "/episodes", headers=admin, json={"number": 1, "absolute_number": 13}
    )
    assert episode_response.status_code == 201, episode_response.text
    episode = episode_response.json()
    assert len((await client.get(title_path + "/parts", headers=member)).json()) == 1
    assert (await client.get(part_path + "/episodes", headers=member)).json()[0]["id"] == episode[
        "id"
    ]
    assert (
        await client.post(PREFIX + "/observations", headers=member, json=source_data)
    ).status_code == 403
    observation_response = await client.post(
        PREFIX + "/observations", headers=admin, json=source_data
    )
    assert observation_response.status_code == 201, observation_response.text
    record = observation_response.json()
    record_path = PREFIX + "/sources/" + record["record_id"]
    assert (await client.get(record_path + "/resolution", headers=admin)).json()[
        "status"
    ] == "external_id"
    assert (await client.get(PREFIX + "/sources", headers=member)).status_code == 403
    assert (await client.get(record_path + "/observations", headers=member)).status_code == 403
    mapping = {
        "state": "confirmed",
        "title_id": title["id"],
        "part_id": part["id"],
        "observation_revision": 1,
        "reason": "Reviewed fictional second cour",
    }
    assert (
        await client.put(record_path + "/mapping", headers=member, json=mapping)
    ).status_code == 403
    mapped = await client.put(record_path + "/mapping", headers=admin, json=mapping)
    assert mapped.status_code == 200, mapped.text
    assert (
        await client.put(record_path + "/mapping", headers=admin, json=mapping)
    ).status_code == 409
    ep_path = record_path + "/episodes/release-13"
    assert (await client.get(ep_path + "/resolution", headers=admin)).json()[
        "status"
    ] == "suggested"
    ep_mapping = {
        "episode_id": episode["id"],
        "observation_revision": 1,
        "mapping_version": 1,
        "reason": "Reviewed original absolute numbering",
    }
    assert (
        await client.put(ep_path + "/mapping", headers=admin, json=ep_mapping)
    ).status_code == 200
    assert (await client.get(ep_path + "/resolution", headers=admin)).json()[
        "status"
    ] == "confirmed"
    assert (await client.get(record_path + "/synopses", headers=member)).status_code == 403
    pending = (await client.get(record_path + "/synopses", headers=admin)).json()
    english = next(s for s in pending if s["language"] == "en")
    review_path = PREFIX + "/synopses/" + english["id"] + "/review"
    assert (
        await client.put(
            review_path, headers=member, json={"review": "verified_english", "version": 1}
        )
    ).status_code == 403
    reviewed = await client.put(
        review_path, headers=admin, json={"review": "verified_english", "version": 1}
    )
    assert reviewed.status_code == 200, reviewed.text
    assert (await client.get(title_path + "/synopsis", headers=member)).json()["hidden"] is True
    full = (
        await client.get(title_path + "/synopsis", headers=member, params={"reveal": True})
    ).json()
    assert full["text"] == source_data["synopses"][0]["text"] and full["language"] == "en"
    refs = (await client.get(title_path + "/identities", headers=member)).json()
    assert refs[0]["namespace"] == "fixture-anime"
    corrected = await client.put(
        PREFIX + "/identities/fixture-anime/quiet-sea",
        headers=admin,
        json={
            "title_id": title["id"],
            "part_id": part["id"],
            "version": 1,
            "reason": "Scope this provider ID to the reviewed cour",
        },
    )
    assert corrected.status_code == 200 and corrected.json()["version"] == 2
    assert len((await client.get(record_path + "/observations", headers=admin)).json()) == 1
    assert (await client.get(PREFIX + "/sources", headers=admin)).json()[0]["record_id"] == record[
        "record_id"
    ]


async def test_local_cli_creates_imports_searches_and_resolves(app):
    def invoke(*args):
        return subprocess.run(
            [sys.executable, "-c", "from media_platform.cli import app; app()", *args],
            env=os.environ,
            text=True,
            capture_output=True,
            timeout=25,
            start_new_session=True,
        )

    created = await asyncio.to_thread(invoke, "catalogue-create", str(FIXTURES / "title.json"))
    assert created.returncode == 0, created.stderr
    title = json.loads(created.stdout)
    imported = await asyncio.to_thread(
        invoke, "catalogue-import", str(FIXTURES / "observation.json")
    )
    assert imported.returncode == 0, imported.stderr
    record = json.loads(imported.stdout)
    found = await asyncio.to_thread(invoke, "catalogue-search", "静かな海の灯")
    assert found.returncode == 0, found.stderr
    assert json.loads(found.stdout)["candidates"][0]["title"]["id"] == title["id"]
    resolved = await asyncio.to_thread(invoke, "catalogue-resolve", record["record_id"])
    assert resolved.returncode == 0, resolved.stderr
    assert json.loads(resolved.stdout)["status"] == "external_id"
