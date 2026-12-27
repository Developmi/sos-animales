"""The administrator's queue of visitor comments.

- GET  /admin/comentarios — comments waiting, with the reported record, the reason and warnings.
- POST /admin/comentarios/{id}/aprobar | rechazar — publish or hide the comment, once.
- POST /admin/comentarios/{id}/descartar — throw out the whole report.
"""

import logging

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.domains.auth.middleware import require_auth
from app.domains.community.detect import highlight, kinds
from app.domains.community.review import REPORT_LABELS, report_subject
from app.domains.community.tools import (
    count_pending_comments,
    decide_comment,
    discard_report,
    pending_comments,
)
from app.shared.origin import require_admin_origin
from app.shared.templating import site_templates

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/admin/comentarios",
    tags=["admin"],
    dependencies=[Depends(require_auth), Depends(require_admin_origin)],
)
templates = site_templates(
    directory=[
        "app/domains/community/admin_templates",
        "app/domains/auth/templates",
        "app/shared/templates",
    ]
)
templates.env.globals["settings"] = settings


@router.get("", response_class=HTMLResponse)
async def comment_queue(
    request: Request, db: AsyncSession = Depends(get_db)
) -> HTMLResponse:
    rows = []
    for report in await pending_comments(db):
        name, source = await report_subject(db, report)
        text = report.note or ""
        rows.append(
            {
                "id": report.id,
                "kind": "animal" if report.animal_id else "jornada",
                "name": name,
                "source": source.name if source else "",
                "label": REPORT_LABELS.get(report.update_type, report.update_type),
                "votes": report.votes,
                "created_at": report.created_at,
                "html": highlight(text),
                "warnings": kinds(text),
            }
        )
    return templates.TemplateResponse(
        request,
        "admin_comments.html",
        {"rows": rows, "pending_comments": len(rows)},
    )


def _back() -> Response:
    return RedirectResponse("/admin/comentarios", status_code=303)


@router.post("/{update_id}/aprobar")
async def approve(update_id: int, db: AsyncSession = Depends(get_db)) -> Response:
    await decide_comment(db, update_id, approve=True)
    return _back()


@router.post("/{update_id}/rechazar")
async def reject(
    update_id: int, reason: str = Form(""), db: AsyncSession = Depends(get_db)
) -> Response:
    await decide_comment(db, update_id, approve=False, reason=reason)
    return _back()


@router.post("/{update_id}/descartar")
async def discard(
    update_id: int, reason: str = Form(""), db: AsyncSession = Depends(get_db)
) -> Response:
    await discard_report(db, update_id, reason=reason)
    return _back()


async def pending_count(db: AsyncSession) -> int:
    """For the admin overview."""
    return await count_pending_comments(db)
