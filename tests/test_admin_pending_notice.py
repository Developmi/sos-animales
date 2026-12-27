"""The admin notice carries the key data and a button to the preview."""

from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi import BackgroundTasks

from app.config import settings
from app.domains.sources import notices
from app.domains.sources.models import Source


@pytest.mark.asyncio
async def test_the_notice_has_the_key_data_and_links_to_the_preview(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: list[tuple[Any, ...]] = []
    monkeypatch.setattr(notices, "send_email", lambda *args: sent.append(args))
    monkeypatch.setattr(settings, "ADMIN_EMAIL", "admin@sos-e2e.com")
    monkeypatch.setattr(settings, "BASE_URL", "https://sos.example-site.org")
    source = Source(
        id=7,
        name="Huellas",
        type="verified_shelter",
        municipality="bogotá d.c.",
        department="cundinamarca",
        contact_email="huellas@sos-e2e.com",
        contact_whatsapp="3001234567",
        created_at=datetime(2026, 12, 27, 15, 50, tzinfo=UTC),
    )
    tasks = BackgroundTasks()
    notices.notify_admin_of_pending(source, tasks)
    await tasks()
    to, _subject, template, context = sent[0]
    assert to == "admin@sos-e2e.com" and template == "source_pending"
    assert context["link"] == "https://sos.example-site.org/admin/sources/7/preview"

    from app.shared.email import _templates

    html = _templates.get_template("source_pending.html").render(context)
    text = _templates.get_template("source_pending.txt").render(context)
    for body in (html, text):
        for expected in ("Huellas", "huellas@sos-e2e.com", "3001234567", "27/12/2026"):
            assert expected in body, expected
        assert "Bogotá D.C." in body and "Cundinamarca" in body
