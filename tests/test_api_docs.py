"""The interactive API documentation is a development tool, not a public page."""

from fastapi import FastAPI

from app.main import api_docs_urls


def test_docs_are_hidden_in_production() -> None:
    assert api_docs_urls("production") == {
        "docs_url": None,
        "redoc_url": None,
        "openapi_url": None,
    }


def test_docs_stay_available_in_development() -> None:
    assert api_docs_urls("development") == {}


def test_hidden_docs_answer_404() -> None:
    from fastapi.testclient import TestClient

    app = FastAPI(**api_docs_urls("production"))  # type: ignore[arg-type]
    client = TestClient(app)
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404
