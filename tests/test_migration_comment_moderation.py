"""The comment-moderation migration keeps every report and is safe to run twice."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from app.config import settings

ROOT = Path(__file__).resolve().parent.parent
BEFORE = "e5a7c9d1f3b6"
SEED = """
INSERT INTO sources (name,type,status,is_active,municipality,department,contact_email,created_at)
  VALUES ('Org','verified_shelter','verified',true,'Bogotá','Cundinamarca','o@example.org',now());
INSERT INTO animal_profiles (name,species,municipality,source_id,foto_url,status,is_sterilized,created_at,expires_at)
  SELECT 'Michi','felino','Bogotá',id,'https://x/y.jpg','available',false,now(),now()+interval '30 days' FROM sources;
INSERT INTO community_updates (animal_id,update_type,note,status,votes,created_at)
  SELECT id,'wrong_info','Un comentario','pending',1,now() FROM animal_profiles;
INSERT INTO community_updates (animal_id,update_type,note,status,votes,created_at)
  SELECT id,'confirmed','   ','pending',1,now() FROM animal_profiles;
INSERT INTO community_updates (animal_id,update_type,note,status,votes,created_at)
  SELECT id,'adopted',NULL,'flagged',3,now() FROM animal_profiles;
"""


def _alembic(url: str, *args: str) -> None:
    env = os.environ | {"DATABASE_URL": url}
    subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=ROOT,
        env=env,
        check=True,
        capture_output=True,
        timeout=180,
    )


@pytest.mark.asyncio
async def test_existing_comments_become_pending_and_nothing_is_lost() -> None:
    base = make_url(settings.DATABASE_URL)
    name = "scratch_comment_moderation"
    admin = create_async_engine(
        base.set(database="postgres"), isolation_level="AUTOCOMMIT"
    )
    scratch = base.set(database=name)
    try:
        async with admin.connect() as conn:
            await conn.execute(text(f"DROP DATABASE IF EXISTS {name}"))
            await conn.execute(text(f"CREATE DATABASE {name}"))
    except Exception as error:  # no permission to create databases
        await admin.dispose()
        pytest.skip(f"cannot create a scratch database: {error}")
    engine = create_async_engine(scratch)
    try:
        url = scratch.render_as_string(hide_password=False)
        _alembic(url, "upgrade", BEFORE)
        async with engine.begin() as conn:
            for statement in filter(None, (s.strip() for s in SEED.split(";"))):
                await conn.execute(text(statement))
        _alembic(url, "upgrade", "head")
        _alembic(url, "upgrade", "head")  # twice: nothing changes
        async with engine.connect() as conn:
            rows = (
                await conn.execute(
                    text(
                        "SELECT update_type, status, note_status "
                        "FROM community_updates ORDER BY id"
                    )
                )
            ).all()
        assert [tuple(r) for r in rows] == [
            ("wrong_info", "pending", "pending"),
            ("confirmed", "pending", "none"),
            ("adopted", "flagged", "none"),
        ]
    finally:
        await engine.dispose()
        async with admin.connect() as conn:
            await conn.execute(text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))
        await admin.dispose()
