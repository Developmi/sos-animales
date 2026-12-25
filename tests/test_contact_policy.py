"""Contact details: no domain that is not ours, no personal phone, no organization behind the project."""

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
LEGAL = ROOT / "app" / "shared" / "templates" / "legal"
# Built in pieces so this file does not contain the string it forbids
RETIRED_DOMAIN = "sos-animales" + "." + "org"


def _tracked_files() -> list[Path]:
    out = subprocess.run(  # noqa: S603
        ["git", "ls-files", "-z"],  # noqa: S607
        cwd=ROOT,
        capture_output=True,
        check=True,
    ).stdout.decode()
    return [ROOT / name for name in out.split("\0") if name]


def test_no_tracked_file_mentions_the_retired_domain() -> None:
    offenders = [
        str(path.relative_to(ROOT))
        for path in _tracked_files()
        if path.is_file()
        and RETIRED_DOMAIN in path.read_bytes().decode("utf-8", errors="ignore").lower()
    ]
    assert offenders == []


PHONE = re.compile(r"(?<!\d)(\+?57[ -]?)?3\d{2}[ -]?\d{3}[ -]?\d{4}(?!\d)")
POLICY = "app/shared/templates/legal/privacy_policy.html"


def test_the_phone_number_appears_once_and_only_in_the_controller_paragraph() -> None:
    holders: list[str] = []
    for path in _tracked_files():
        rel = path.relative_to(ROOT).as_posix()
        # Shared templates (legal pages, footer, emails) and the project documents;
        # form placeholders and fake numbers in tests are not published contact data
        in_scope = rel.startswith("app/shared/templates/") or (
            path.suffix == ".md" and not rel.startswith("e2e/")
        )
        if not in_scope or not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        holders += [rel] * len(PHONE.findall(text))
    assert holders == [POLICY]

    policy = (ROOT / POLICY).read_text(encoding="utf-8")
    controller = next(
        p for p in policy.split("<p ") if "<strong>Responsable:</strong>" in p
    )
    assert len(PHONE.findall(controller)) == 1
    assert "Teléfono:" in controller


@pytest.mark.parametrize(
    "name", ["privacy_policy.html", "data_processing_consent.html"]
)
def test_legal_pages_do_not_present_a_company_behind_the_project(name: str) -> None:
    text = (LEGAL / name).read_text(encoding="utf-8").lower()
    for phrase in ("razón social", "persona jurídica", "nit "):
        assert phrase not in text


def test_the_policy_names_a_person_and_the_two_contact_channels() -> None:
    text = (LEGAL / "privacy_policy.html").read_text(encoding="utf-8")
    assert "persona natural" in text
    assert "mailto:info@sosanimales.app" in text
    assert "mailto:security@sosanimales.app" in text


# Street words and numbering marks of a Colombian address, or a postal code
ADDRESS = re.compile(
    r"\b(calle|carrera|avenida|diagonal|transversal|barrio|conjunto|edificio|torre|apto|apartamento"
    r"|cra|cl|av|kr|kra)\b\.?\s*\d"
    r"|#\s*\d+\s*[-–]\s*\d+"
    r"|c[oó]digo postal",
    re.IGNORECASE,
)


@pytest.mark.parametrize(
    "name", ["privacy_policy.html", "data_processing_consent.html"]
)
def test_legal_pages_show_the_city_only_never_a_street_address(name: str) -> None:
    text = (LEGAL / name).read_text(encoding="utf-8")
    assert ADDRESS.search(text) is None


def test_the_address_pattern_catches_what_it_should() -> None:
    for sample in (
        "Calle 10 # 20-30",
        "Cra 7 No. 5",
        "Av. 68 con 26",
        "Torre 2 Apto 301",
    ):
        assert ADDRESS.search(sample), sample
    assert ADDRESS.search("domiciliado en Bogotá, Colombia") is None
