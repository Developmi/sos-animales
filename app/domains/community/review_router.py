"""The page behind the review link.

- GET /reportes/{token} — show the report; changes nothing.
- POST /reportes/{token}/confirmar | rechazar — decide, spending the link.
"""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.domains.community.models import CommunityUpdate
from app.domains.community.review import REPORT_LABELS, report_subject
from app.domains.community.router import templates
from app.domains.community.tools import resolve_report
from app.shared.signed_links import LinkError, Purpose, consume_link, open_link

router = APIRouter(prefix="/reportes", tags=["community"])


def _comment(report: CommunityUpdate) -> dict[str, object]:
    """What the page may say about the visitor's text: its text only once approved."""
    shown = report.note_status == "approved" and report.status != "rejected"
    return {"state": report.note_status, "text": report.note if shown else None}


def _page(request: Request, status_code: int = 200, **context: object) -> HTMLResponse:
    response = templates.TemplateResponse(
        request=request,
        name="report_review.html",
        context=context,
        status_code=status_code,
    )
    # The token is in the URL, so it must not travel to other sites
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Cache-Control"] = "no-store"
    return response


@router.get("/{token}", response_class=HTMLResponse)
async def review_report(
    request: Request, token: str, db: AsyncSession = Depends(get_db)
) -> HTMLResponse:
    try:
        link = await open_link(db, token, Purpose.REPORT_REVIEW)
    except LinkError:
        return _page(request, 410, state="gone")
    report = await db.get(CommunityUpdate, link.subject_id)
    if report is None or report.status != "flagged":
        return _page(request, 410, state="gone")
    name, _ = await report_subject(db, report)
    return _page(
        request,
        state="open",
        token=token,
        name=name,
        label=REPORT_LABELS.get(report.update_type, report.update_type),
        comment=_comment(report),
        votes=report.votes,
    )


async def _decide(
    request: Request, token: str, db: AsyncSession, accept: bool
) -> HTMLResponse:
    try:
        link = await consume_link(db, token, Purpose.REPORT_REVIEW)
    except LinkError:
        return _page(request, 410, state="gone")
    if not await resolve_report(db, link.subject_id, accept=accept):
        return _page(request, 410, state="gone")
    return _page(request, state="confirmed" if accept else "rejected")


@router.post("/{token}/confirmar", response_class=HTMLResponse)
async def confirm_report(
    request: Request, token: str, db: AsyncSession = Depends(get_db)
) -> HTMLResponse:
    return await _decide(request, token, db, accept=True)


@router.post("/{token}/rechazar", response_class=HTMLResponse)
async def reject_report(
    request: Request, token: str, db: AsyncSession = Depends(get_db)
) -> HTMLResponse:
    return await _decide(request, token, db, accept=False)
