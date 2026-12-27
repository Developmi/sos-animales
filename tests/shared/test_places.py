"""One function names every municipality and department the same way."""

import pytest

from app.shared.places import place_name


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("bogotá d.c.", "Bogotá D.C."),
        ("bogotá d.c..", "Bogotá D.C."),
        ("BOGOTA D.C", "Bogota D.C."),
        ("Bogotá, D.C.", "Bogotá, D.C."),
        ("bogota dc", "Bogota D.C."),
        ("san andrés y providencia", "San Andrés y Providencia"),
        ("SAN ANDRÉS Y PROVIDENCIA", "San Andrés y Providencia"),
        ("norte de santander", "Norte de Santander"),
        ("valle   del  cauca ", "Valle del Cauca"),
        ("la guajira", "La Guajira"),
        ("el carmen de viboral", "El Carmen de Viboral"),
        ("santa rosa de cabal", "Santa Rosa de Cabal"),
        (
            "archipiélago de san andrés, providencia y santa catalina",
            "Archipiélago de San Andrés, Providencia y Santa Catalina",
        ),
        ("cúcuta", "Cúcuta"),
        ("MEDELLÍN", "Medellín"),
        ("mEdElLíN", "Medellín"),
        ("san josé de cúcuta", "San José de Cúcuta"),
        ("", ""),
        ("  ", ""),
    ],
)
def test_place_name(raw: str, expected: str) -> None:
    assert place_name(raw) == expected


def test_none_is_empty() -> None:
    assert place_name(None) == ""


def test_templates_use_the_same_function() -> None:
    from app.main import templates

    assert templates.env.filters["place"]("bogotá d.c..") == "Bogotá D.C."
