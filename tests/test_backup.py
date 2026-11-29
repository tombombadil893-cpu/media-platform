import json
import uuid
from pathlib import Path

import pytest
from pydantic import SecretStr
from sqlalchemy.engine import make_url
from test_downloads import download as download
from test_downloads import media as media
from test_downloads import run_direct
from test_downloads import server as server
from test_planning import setup as setup

from media_platform import SCHEMA_REVISION
from media_platform.backup import create, pg, restore_database, sql, validate
from media_platform.models import AnimeDiscovery, AnimeSearchPreference, AnimeStrategy
from media_platform.operations import Operations
from media_platform.storage import DownloadError


def config_for(d, tmp_path):
    config = tmp_path / "config.toml"
    config.write_text(
        "database_url = " + json.dumps(d.settings.database_url.get_secret_value()) + "\n"
    )
    config.chmod(0o600)
    parent = tmp_path / "backups"
    parent.mkdir(mode=0o700)
    return config, parent


async def test_private_metadata_backup_restores_fresh_db_without_media_or_automatic_work(
    download, db, tmp_path
):
    d = download
    await run_direct(d, db)
    await Operations(db, d.settings).request_scan()
    async with db.sessions.begin() as session:
        from datetime import UTC, datetime

        session.add(
            AnimeDiscovery(
                id=123,
                document={"name": "Generated metadata", "aliases": ["Generated metadata"]},
                search_text="generated metadata",
                updated_at=datetime.now(UTC),
            )
        )
        session.add(AnimeSearchPreference(profile_id=d.s.profile, provider="anidub"))
        session.add(
            AnimeStrategy(
                profile_id=d.s.profile,
                owner_id=d.s.current.user.id,
                title_id=d.s.title.id,
                mode="watch",
                sources=[],
                requested=["1:1:1"],
                episodes={"1:1:1": {"number": 1}},
                baseline={"1:1": 0},
            )
        )
    config, parent = config_for(d, tmp_path)
    receipt = create(d.settings, config, parent)
    bundle = Path(receipt["backup"])
    manifest = validate(bundle)
    assert not manifest["media_included"] and manifest["schema"] == SCHEMA_REVISION
    assert not list(bundle.rglob("*.mkv")) and "synthetic-secret" not in json.dumps(manifest)
    assert all(p.stat().st_mode & 0o077 == 0 for p in bundle.rglob("*"))
    assert any(p.name.startswith("resource-") for p in (bundle / "resources").iterdir())
    name = "restore_test_" + uuid.uuid4().hex
    pg(d.settings, "createdb", [name])
    target = d.settings.model_copy(
        update={
            "database_url": SecretStr(
                make_url(d.settings.database_url.get_secret_value())
                .set(database=name)
                .render_as_string(hide_password=False)
            )
        }
    )
    try:
        result = restore_database(bundle, target)
        assert result["counts"]["assets"] == 1 and result["counts"]["profiles"] == 1
        assert result["counts"]["runnable_jobs"] == 0
        assert sql(target, "SELECT count(*) FROM anime_discovery WHERE id=123;") == "1"
        assert (
            sql(target, "SELECT count(*) FROM anime_search_preferences WHERE provider='anidub';")
            == "1"
        )
        assert (
            sql(
                target,
                "SELECT count(*) FROM anime_strategies WHERE enabled OR requested != '[]'::jsonb;",
            )
            == "0"
        )
        assert (
            sql(
                target,
                "SELECT count(*) FROM anime_strategies WHERE error_code = 'restore_review_required' AND episodes != '{}'::jsonb;",
            )
            == "1"
        )
        assert sql(target, "SELECT count(*) FROM auth_sessions WHERE revoked_at IS NULL;") == "0"
        assert sql(target, "SELECT count(*) FROM auth_sessions;") != "0"
        assert sql(target, "SELECT password_hash FROM users ORDER BY username LIMIT 1;") == sql(
            d.settings, "SELECT password_hash FROM users ORDER BY username LIMIT 1;"
        )
        with pytest.raises(DownloadError, match="restore_target_not_empty"):
            restore_database(bundle, target)
        # Restoring never disables or changes the source application's sessions or jobs.
        assert (
            sql(d.settings, "SELECT count(*) FROM auth_sessions WHERE revoked_at IS NULL;") != "0"
        )
    finally:
        pg(d.settings, "dropdb", [name])


@pytest.mark.parametrize("damage", ["content", "path", "symlink"])
async def test_backup_validation_rejects_corruption_and_unsafe_paths(download, tmp_path, damage):
    config, parent = config_for(download, tmp_path)
    bundle = Path(create(download.settings, config, parent)["backup"])
    if damage == "content":
        path = bundle / "config.toml"
        path.write_bytes(b"X" + path.read_bytes()[1:])
    elif damage == "path":
        manifest = json.loads((bundle / "manifest.json").read_text())
        manifest["files"]["../outside"] = {"size_bytes": 0, "sha256": "a" * 64}
        (bundle / "manifest.json").write_text(json.dumps(manifest))
    else:
        path = bundle / "config.toml"
        path.unlink()
        path.symlink_to(config)
    with pytest.raises((DownloadError, OSError)):
        validate(bundle)
