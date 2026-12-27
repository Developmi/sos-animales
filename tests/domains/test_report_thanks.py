"""The thank-you text says what really happens next, in plain neutral Spanish."""

from app.config import settings
from app.domains.community.router import templates


def _thanks() -> str:
    return templates.get_template("update_confirmation.html").render(settings=settings)


def test_it_explains_what_happens_after_the_report() -> None:
    text = _thanks()
    assert "Tu reporte quedó publicado" in text
    assert f"{settings.COMMUNITY_VOTE_THRESHOLD} personas" in text
    assert "se avisa por correo a la organización" in text
    assert "72 horas" in text


def test_it_drops_the_old_ceremonial_wording() -> None:
    text = _thanks()
    assert "Muchas gracias" not in text
    assert "ciudadanos" not in text
    assert "nosotros" not in text.lower()


def test_it_says_the_comment_waits_for_review() -> None:
    assert "cuando la administración lo revise" in _thanks()
