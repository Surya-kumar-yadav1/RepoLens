import pytest
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_valid_url_returns_parsed_repository():
    response = client.post("/api/repositories", json={"url": "https://github.com/facebook/react"})
    assert response.status_code == 200
    assert response.json() == {
        "owner": "facebook",
        "name": "react",
        "full_name": "facebook/react",
        "canonical_url": "https://github.com/facebook/react",
    }


def test_response_uses_canonical_url_not_raw_input():
    response = client.post(
        "/api/repositories", json={"url": "  https://www.GitHub.com/owner/repo.git/  "}
    )
    assert response.status_code == 200
    assert response.json()["canonical_url"] == "https://github.com/owner/repo"


@pytest.mark.parametrize(
    "url",
    [
        "https://google.com/repo",
        "https://github.com/owner",
        "https://github.com/owner/repo/tree/main",
        "https://github.com@evil.com/owner/repo",
        "http://github.com/owner/repo",
    ],
)
def test_invalid_url_returns_422_with_message(url):
    response = client.post("/api/repositories", json={"url": url})
    assert response.status_code == 422
    assert isinstance(response.json()["detail"], str)


def test_missing_url_field_returns_422():
    response = client.post("/api/repositories", json={})
    assert response.status_code == 422


def test_non_string_url_returns_422():
    response = client.post("/api/repositories", json={"url": 123})
    assert response.status_code == 422


def test_overlong_url_returns_422():
    response = client.post("/api/repositories", json={"url": "https://github.com/o/" + "a" * 600})
    assert response.status_code == 422