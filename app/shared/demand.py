"""Count what people look for, one row per day, metric and dimension."""

import logging
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.shared.models.demand import DemandDaily
from app.shared.models.location import Municipality

logger = logging.getLogger(__name__)

# Colombia has no daylight saving time
BOGOTA = timezone(timedelta(hours=-5))
SPECIES = {
    "": "todas",
    "canino": "canino",
    "perro": "canino",
    "perros": "canino",
    "felino": "felino",
    "gato": "felino",
    "gatos": "felino",
}


def today() -> date:
    return datetime.now(BOGOTA).date()


async def record(db: AsyncSession, metric: str, dimension: str = "") -> None:
    """Add one and commit. A failure is logged and never reaches the visitor."""
    try:
        # A savepoint keeps the objects already loaded for the page usable
        async with db.begin_nested():
            statement = insert(DemandDaily).values(
                day=today(), metric=metric, dimension=dimension, count=1
            )
            await db.execute(
                statement.on_conflict_do_update(
                    index_elements=["day", "metric", "dimension"],
                    set_={"count": DemandDaily.count + 1},
                )
            )
        await db.commit()
    except Exception:
        logger.warning("Could not count %s", metric, exc_info=True)


async def search_dimension(
    db: AsyncSession, municipality: str | None, species: str | None
) -> str:
    """Only known values are stored, so typed text never reaches the table."""
    wanted = (municipality or "").strip()
    name = "todos"
    if wanted:
        known = await db.scalar(
            select(Municipality.name)
            .where(func.lower(Municipality.name) == wanted.lower())
            .limit(1)
        )
        name = known or "otro"
    return f"{name}|{SPECIES.get((species or '').strip().lower(), 'otra')}"
