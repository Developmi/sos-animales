"""Add an audit row; the caller commits it together with the change."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.panel.models import PanelAudit


def record(
    db: AsyncSession, source_id: int, action: str, entity_type: str, entity_id: int
) -> None:
    db.add(
        PanelAudit(
            source_id=source_id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
        )
    )
