"""Single-responsibility seed module for official Colombian DIVIPOLA territorial divisions.

Loads and synchronizes Colombia's 33 departments and 1,123 municipalities from
static JSON snapshots (`data/colombia/departments.json` and `data/colombia/municipalities.json`).
Safe and idempotent for production container startup (`scripts/entrypoint.sh`).
"""

import json
from pathlib import Path
from typing import cast

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import AsyncSessionLocal
from app.shared.models.location import Department, Municipality

DATA_DIR = Path(__file__).resolve().parent.parent / "data" / "colombia"


async def _load_json(filename: str) -> list[dict[str, object]]:
    """Read a static JSON dataset from `data/colombia/`; fail loudly when it is missing."""
    path = DATA_DIR / filename
    if not path.exists():
        raise RuntimeError(
            f"Missing {path}. Run scripts/fetch_colombia_data.py to regenerate it."
        )
    with open(path, encoding="utf-8") as f:
        return cast("list[dict[str, object]]", json.load(f))


async def load_departments(db: AsyncSession) -> None:
    """Upsert the departments unless the full catalog is already there. Never deletes."""
    data = await _load_json("departments.json")
    present = set(await db.scalars(select(Department.id)))
    if {d["id"] for d in data} <= present:
        print("  ↪ Official departments already present, skipping.")
        return

    insert_stmt = pg_insert(Department).values(
        [{"id": d["id"], "name": d["name"]} for d in data]
    )
    await db.execute(
        insert_stmt.on_conflict_do_update(
            index_elements=["id"], set_={"name": insert_stmt.excluded.name}
        )
    )
    await db.commit()
    print(f"  ✅ {len(data)} departments synchronized (upsert).")


async def load_municipalities(db: AsyncSession) -> None:
    """Upsert the municipalities unless the full catalog is already there. Never deletes."""
    data = await _load_json("municipalities.json")
    present = set(await db.scalars(select(Municipality.id)))
    if {m["id"] for m in data} <= present:
        print("  ↪ Official municipalities already present, skipping.")
        return

    for m in data:
        insert_stmt = pg_insert(Municipality).values(
            id=m["id"],
            name=m["name"],
            department_id=m["departmentId"],
        )
        await db.execute(
            insert_stmt.on_conflict_do_update(
                index_elements=["id"],
                set_={
                    "name": insert_stmt.excluded.name,
                    "department_id": insert_stmt.excluded.department_id,
                },
            )
        )
    await db.commit()
    print(f"  ✅ {len(data)} municipalities synchronized (upsert).")


async def seed_colombia_geo() -> None:
    """Ensure Colombia's official departments and municipalities exist in PostgreSQL."""
    async with AsyncSessionLocal() as db:
        print("📍 Synchronizing Colombian geographic reference data...")
        await load_departments(db)
        await load_municipalities(db)
        print("✅ Colombian geographic reference data is ready.")
