"""Pure business logic functions for the sources domain.

- register_source: registers an organization that still has to confirm its email.
- verify_source: promotes status to verified upon veterinary audit completion.
- list_sources: active sources filtered by municipality.
- get_source: retrieves source by primary key ID.
"""

from datetime import UTC, datetime, timedelta

from sqlalchemy import ColumnElement, Select, and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.sources.models import Source
from app.domains.sources.schemas import SourceRegisterIn


def is_public_source() -> ColumnElement[bool]:
    """The only rule for what the public may see: verified and active."""
    return and_(Source.status == "verified", Source.is_active.is_(True))


def public_sources_query() -> Select[Source]:
    return select(Source).where(is_public_source())


async def get_public_source(db: AsyncSession, source_id: int) -> Source | None:
    result = await db.execute(public_sources_query().where(Source.id == source_id))
    return result.scalar_one_or_none()


# How long the email confirmation link lasts
CONFIRMATION_TTL = timedelta(hours=48)


async def register_source(db: AsyncSession, data: SourceRegisterIn) -> Source:
    existing = await db.execute(
        select(Source).where(
            Source.name == data.name,
            Source.municipality == data.municipality,
        )
    )
    source = existing.scalar_one_or_none()
    now = datetime.now(UTC)
    if source is None:
        source = Source(name=data.name, municipality=data.municipality)
    elif source.status != "unconfirmed" or source.created_at > now - CONFIRMATION_TTL:
        raise ValueError("Ya existe una fuente con ese nombre y municipio")

    # A registration whose link expired is taken over, so a typo does not block
    source.type = data.type
    source.status = "unconfirmed"
    source.created_at = now
    source.department = data.department
    source.contact_email = data.contact_email
    source.contact_whatsapp = data.contact_whatsapp
    source.contact_url = str(data.contact_url) if data.contact_url else None
    db.add(source)
    await db.commit()
    await db.refresh(source)
    return source


async def release_registration(db: AsyncSession, source: Source) -> None:
    """Let an unconfirmed registration be done again right away."""
    source.created_at = datetime.now(UTC) - CONFIRMATION_TTL
    await db.commit()


async def get_source(db: AsyncSession, source_id: int) -> Source | None:
    """Find a source by its primary key ID."""
    result = await db.execute(select(Source).where(Source.id == source_id))
    return result.scalar_one_or_none()


async def list_sources(
    db: AsyncSession,
    municipality: str | None = None,
    limit: int = 50,
) -> list[Source]:
    """List public sources, optionally filtered by municipality.

    ponytail: ilike, upgrade to tsvector if search counts exceed 5k rows.
    """
    # ponytail: ilike for substring match
    stmt = public_sources_query()
    if municipality:
        stmt = stmt.where(Source.municipality.ilike(f"%{municipality}%"))
    stmt = stmt.order_by(Source.name).limit(limit)
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def verify_source(db: AsyncSession, source_id: int) -> Source | None:
    """Promote source status to 'verified' and record verification timestamp."""
    result = await db.execute(select(Source).where(Source.id == source_id))
    source = result.scalar_one_or_none()
    if source:
        source.status = "verified"
        source.verified_at = datetime.now(UTC).replace(tzinfo=None)
        await db.commit()
        await db.refresh(source)
    return source
