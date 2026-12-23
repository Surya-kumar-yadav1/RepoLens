import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.dependencies import get_github_client
from app.main import app
from app.services.github.client import GitHubClient

SHA = "0123456789abcdef0123456789abcdef01234567"
REPO_PATH = "/repos/facebook/react"

client = TestClient(app)


def refuse_network(request):
    raise AssertionError(f"Test tried to call GitHub: {request.url}")


@pytest.fixture(autouse=True)
def fake_github():
    # Every test starts with a GitHub that fails the test if it is contacted. Tests that
    # expect a GitHub call replace state["handler"]. No test ever touches the real network.
    state = {"handler": refuse_network}

    def override():
        github = GitHubClient(
            Settings(_env_file=None),
            transport=httpx.MockTransport(lambda request: state["handler"](request)),
        )
        try:
            yield github
        finally:
            github.close()

    app.dependency_overrides[get_github_client] = override
    yield state
    app.dependency_overrides.clear()


def github_ok(request):
    if request.url.path == REPO_PATH:
        return httpx.Response(
            200,
            json={"full_name": "facebook/react", "private": False, "default_branch": "main", "size": 2048},
        )
    if request.url.path == f"{REPO_PATH}/branches/main":
        return httpx.Response(200, json={"commit": {"sha": SHA}})
    raise AssertionError(f"Unexpected request: {request.url}")


def repo_responds_with(response):
    def handler(request):
        assert request.url.path == REPO_PATH
        return response

    return handler


def test_valid_url_returns_repository_metadata(fake_github):
    fake_github["handler"] = github_ok
    response = client.post("/api/repositories", json={"url": "https://github.com/facebook/react"})
    assert response.status_code == 200
    assert response.json() == {
        "owner": "facebook",
        "name": "react",
        "full_name": "facebook/react",
        "canonical_url": "https://github.com/facebook/react",
        "default_branch": "main",
        "commit_sha": SHA,
        "is_private": False,
        "size_kb": 2048,
    }


def test_messy_url_is_normalised_before_calling_github(fake_github):
    fake_github["handler"] = github_ok
    response = client.post(
        "/api/repositories", json={"url": "  https://www.GitHub.com/facebook/react.git/  "}
    )
    assert response.status_code == 200
    assert response.json()["canonical_url"] == "https://github.com/facebook/react"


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
def test_invalid_url_returns_422_and_never_contacts_github(url):
    # The default handler raises if GitHub is contacted, so passing proves it was not.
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
    # Same error shape as every other rejected URL: a plain string message.
    assert response.json()["detail"] == "URL is too long."


@pytest.mark.parametrize(
    "github_response, expected_status",
    [
        (httpx.Response(404, json={"message": "Not Found"}), 404),
        (httpx.Response(500, json={"message": "oops"}), 502),
        (httpx.Response(200, json={"private": True, "default_branch": "main", "size": 1}), 403),
        (httpx.Response(200, json={"private": False, "default_branch": "main", "size": 900_000}), 413),
    ],
)
def test_github_problems_become_clear_http_errors(fake_github, github_response, expected_status):
    fake_github["handler"] = repo_responds_with(github_response)
    response = client.post("/api/repositories", json={"url": "https://github.com/facebook/react"})
    assert response.status_code == expected_status
    assert isinstance(response.json()["detail"], str)


def test_rate_limit_sets_retry_after_header(fake_github):
    fake_github["handler"] = repo_responds_with(
        httpx.Response(403, headers={"retry-after": "42"}, json={"message": "slow down"})
    )
    response = client.post("/api/repositories", json={"url": "https://github.com/facebook/react"})
    assert response.status_code == 429
    assert response.headers["retry-after"] == "42"


def test_empty_repository_returns_422(fake_github):
    def handler(request):
        if request.url.path == REPO_PATH:
            return httpx.Response(
                200, json={"private": False, "default_branch": "main", "size": 0}
            )
        return httpx.Response(404, json={"message": "Branch not found"})

    fake_github["handler"] = handler
    response = client.post("/api/repositories", json={"url": "https://github.com/facebook/react"})
    assert response.status_code == 422