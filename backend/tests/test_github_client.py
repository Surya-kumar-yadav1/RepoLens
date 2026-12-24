import time

import httpx
import pytest

from app.core.config import Settings
from app.services.github.client import (
    EmptyRepository,
    GitHubClient,
    GitHubError,
    GitHubRateLimited,
    GitHubUnavailable,
    RepositoryMetadata,
    RepositoryNotFound,
    RepositoryNotPublic,
    RepositoryTooLarge,
)
from app.services.ingestion.url_validator import GitHubRepoRef

SHA = "0123456789abcdef0123456789abcdef01234567"
REF = GitHubRepoRef(owner="octocat", name="Hello-World")
API = "api.github.com"
CODELOAD = "codeload.github.com"
REPO_PATH = "/repos/octocat/Hello-World"
BRANCH_PATH = f"{REPO_PATH}/branches/main"
ZIPBALL_PATH = f"{REPO_PATH}/zipball/{SHA}"
ARCHIVE_PATH = f"/octocat/Hello-World/legacy.zip/{SHA}"
ARCHIVE_URL = f"https://{CODELOAD}{ARCHIVE_PATH}"


class FakeGitHub:
    # A tiny stand-in for GitHub. Routes are keyed by (host, path). A request to anything
    # not listed raises, so a test fails loudly if the client contacts an unexpected host.
    def __init__(self, routes):
        self.routes = routes
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        key = (request.url.host, request.url.path)
        if key not in self.routes:
            raise AssertionError(f"Unexpected request to {request.url}")
        return self.routes[key]


def make_client(fake, token=None, **settings_overrides) -> GitHubClient:
    # _env_file=None keeps a developer's real .env or GITHUB_TOKEN out of the tests.
    settings = Settings(_env_file=None, github_token=token, **settings_overrides)
    return GitHubClient(settings, transport=httpx.MockTransport(fake))


def metadata_routes(repo=None, branch=None, repo_status=200, branch_status=200):
    repo_body = {
        "full_name": "octocat/Hello-World",
        "private": False,
        "disabled": False,
        "default_branch": "main",
        "size": 120,
    }
    repo_body.update(repo or {})
    branch_body = {"name": "main", "commit": {"sha": SHA}}
    branch_body.update(branch or {})
    return {
        (API, REPO_PATH): httpx.Response(repo_status, json=repo_body),
        (API, BRANCH_PATH): httpx.Response(branch_status, json=branch_body),
    }


def download_routes(archive_response, location=ARCHIVE_URL):
    return {
        (API, ZIPBALL_PATH): httpx.Response(302, headers={"location": location}),
        (CODELOAD, ARCHIVE_PATH): archive_response,
    }


# ---------------------------------------------------------------- metadata


def test_metadata_happy_path():
    fake = FakeGitHub(metadata_routes())
    with make_client(fake) as client:
        meta = client.get_repository_metadata(REF)

    assert meta == RepositoryMetadata(
        owner="octocat",
        name="Hello-World",
        default_branch="main",
        commit_sha=SHA,
        is_private=False,
        size_kb=120,
    )
    assert meta.full_name == "octocat/Hello-World"
    assert meta.canonical_url == "https://github.com/octocat/Hello-World"

    first = fake.requests[0]
    assert first.headers["accept"] == "application/vnd.github+json"
    assert first.headers["x-github-api-version"] == "2022-11-28"
    assert first.headers["user-agent"] == "RepoLens"
    assert "authorization" not in first.headers


def test_token_is_sent_as_bearer_header():
    fake = FakeGitHub(metadata_routes())
    with make_client(fake, token="ghp_test") as client:
        client.get_repository_metadata(REF)
    assert all(r.headers["authorization"] == "Bearer ghp_test" for r in fake.requests)


def test_empty_token_sends_no_authorization_header():
    fake = FakeGitHub(metadata_routes())
    with make_client(fake, token="") as client:
        client.get_repository_metadata(REF)
    assert all("authorization" not in r.headers for r in fake.requests)


def test_uses_githubs_casing_for_owner_and_name():
    ref = GitHubRepoRef(owner="OCTOCAT", name="hello-world")
    routes = {
        (API, "/repos/OCTOCAT/hello-world"): httpx.Response(
            200,
            json={"full_name": "octocat/Hello-World", "private": False, "default_branch": "main", "size": 1},
        ),
        (API, "/repos/OCTOCAT/hello-world/branches/main"): httpx.Response(
            200, json={"commit": {"sha": SHA}}
        ),
    }
    with make_client(FakeGitHub(routes)) as client:
        meta = client.get_repository_metadata(ref)
    assert (meta.owner, meta.name) == ("octocat", "Hello-World")


def test_ignores_full_name_that_does_not_match_the_request():
    fake = FakeGitHub(metadata_routes(repo={"full_name": "someone/else"}))
    with make_client(fake) as client:
        meta = client.get_repository_metadata(REF)
    assert (meta.owner, meta.name) == ("octocat", "Hello-World")


@pytest.mark.parametrize(
    "branch_name, encoded",
    [
        ("release/2026", b"release%2F2026"),
        ("feature/new thing", b"feature%2Fnew%20thing"),
        ("a/b/c", b"a%2Fb%2Fc"),
        ("v1.0#beta", b"v1.0%23beta"),
    ],
)
def test_branch_name_is_fully_url_encoded_including_slashes(branch_name, encoded):
    # FakeGitHub routes match on the decoded path, so the route key uses the plain name.
    # The raw request path is what actually goes over the wire, so that is what we assert on.
    routes = {
        (API, REPO_PATH): httpx.Response(
            200,
            json={"full_name": "octocat/Hello-World", "private": False, "default_branch": branch_name, "size": 1},
        ),
        (API, f"{REPO_PATH}/branches/{branch_name}"): httpx.Response(
            200, json={"commit": {"sha": SHA}}
        ),
    }
    fake = FakeGitHub(routes)
    with make_client(fake) as client:
        meta = client.get_repository_metadata(REF)
    assert meta.default_branch == branch_name
    assert fake.requests[1].url.raw_path == REPO_PATH.encode() + b"/branches/" + encoded


@pytest.mark.parametrize(
    "status, expected",
    [
        (404, RepositoryNotFound),
        (451, RepositoryNotFound),
        (403, RepositoryNotPublic),
        (500, GitHubUnavailable),
        (503, GitHubUnavailable),
        (418, GitHubError),
    ],
)
def test_error_statuses_map_to_specific_errors(status, expected):
    fake = FakeGitHub({(API, REPO_PATH): httpx.Response(status, json={"message": "nope"})})
    with make_client(fake) as client:
        with pytest.raises(GitHubError) as info:
            client.get_repository_metadata(REF)
    # `is`, not isinstance: we want the exact class, not just any subclass of GitHubError.
    assert type(info.value) is expected


def test_rate_limit_with_reset_header():
    reset = str(int(time.time()) + 60)
    response = httpx.Response(
        403,
        headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": reset},
        json={"message": "API rate limit exceeded"},
    )
    with make_client(FakeGitHub({(API, REPO_PATH): response})) as client:
        with pytest.raises(GitHubRateLimited) as info:
            client.get_repository_metadata(REF)
    assert 0 < info.value.retry_after <= 60
    assert info.value.http_status == 429


def test_secondary_rate_limit_with_retry_after_header():
    response = httpx.Response(403, headers={"retry-after": "30"}, json={"message": "slow down"})
    with make_client(FakeGitHub({(API, REPO_PATH): response})) as client:
        with pytest.raises(GitHubRateLimited) as info:
            client.get_repository_metadata(REF)
    assert info.value.retry_after == 30


def test_rate_limit_detected_from_message_alone():
    response = httpx.Response(403, json={"message": "You have exceeded a secondary rate limit."})
    with make_client(FakeGitHub({(API, REPO_PATH): response})) as client:
        with pytest.raises(GitHubRateLimited) as info:
            client.get_repository_metadata(REF)
    assert info.value.retry_after is None


def test_http_429_is_rate_limited():
    response = httpx.Response(429, json={"message": "Too many requests"})
    with make_client(FakeGitHub({(API, REPO_PATH): response})) as client:
        with pytest.raises(GitHubRateLimited):
            client.get_repository_metadata(REF)


def test_network_failure_becomes_github_unavailable():
    def handler(request):
        raise httpx.ConnectTimeout("timed out")

    with make_client(handler) as client:
        with pytest.raises(GitHubUnavailable):
            client.get_repository_metadata(REF)


@pytest.mark.parametrize("private_value", [True, None, "yes"])
def test_non_public_repositories_are_rejected(private_value):
    fake = FakeGitHub(metadata_routes(repo={"private": private_value}))
    with make_client(fake) as client:
        with pytest.raises(RepositoryNotPublic):
            client.get_repository_metadata(REF)
    assert len(fake.requests) == 1


def test_disabled_repository_is_rejected():
    fake = FakeGitHub(metadata_routes(repo={"disabled": True}))
    with make_client(fake) as client:
        with pytest.raises(RepositoryNotFound):
            client.get_repository_metadata(REF)


@pytest.mark.parametrize("branch_value", ["", None, 5])
def test_missing_default_branch_is_an_error(branch_value):
    fake = FakeGitHub(metadata_routes(repo={"default_branch": branch_value}))
    with make_client(fake) as client:
        with pytest.raises(GitHubError):
            client.get_repository_metadata(REF)


def test_repository_over_size_limit_is_rejected_before_any_branch_lookup():
    fake = FakeGitHub(metadata_routes(repo={"size": 600_000}))
    with make_client(fake, max_repo_size_kb=500_000) as client:
        with pytest.raises(RepositoryTooLarge):
            client.get_repository_metadata(REF)
    assert len(fake.requests) == 1


@pytest.mark.parametrize("branch_status", [404, 409])
def test_empty_repository_is_reported_clearly(branch_status):
    fake = FakeGitHub(metadata_routes(branch_status=branch_status))
    with make_client(fake) as client:
        with pytest.raises(EmptyRepository):
            client.get_repository_metadata(REF)


@pytest.mark.parametrize("bad_sha", ["xyz", "A" * 40, "a" * 39, "a" * 41, "", None, 123])
def test_invalid_commit_sha_from_github_is_rejected(bad_sha):
    fake = FakeGitHub(metadata_routes(branch={"commit": {"sha": bad_sha}}))
    with make_client(fake) as client:
        with pytest.raises(GitHubError):
            client.get_repository_metadata(REF)


def test_missing_commit_object_is_rejected():
    fake = FakeGitHub(metadata_routes(branch={"commit": None}))
    with make_client(fake) as client:
        with pytest.raises(GitHubError):
            client.get_repository_metadata(REF)


def test_renamed_repository_redirect_is_not_followed():
    response = httpx.Response(301, headers={"location": "https://api.github.com/repositories/1"})
    fake = FakeGitHub({(API, REPO_PATH): response})
    with make_client(fake) as client:
        with pytest.raises(GitHubError, match="moved"):
            client.get_repository_metadata(REF)
    assert len(fake.requests) == 1


@pytest.mark.parametrize("response", [httpx.Response(200, content=b"not json"), httpx.Response(200, json=[1, 2])])
def test_unreadable_or_unexpected_json_is_an_error(response):
    with make_client(FakeGitHub({(API, REPO_PATH): response})) as client:
        with pytest.raises(GitHubError):
            client.get_repository_metadata(REF)


# ---------------------------------------------------------------- download


def test_download_writes_zip_and_never_sends_token_to_codeload(tmp_path):
    body = b"PK\x03\x04" + b"x" * 1000
    fake = FakeGitHub(download_routes(httpx.Response(200, content=body)))
    dest = tmp_path / "job1"

    with make_client(fake, token="ghp_secret") as client:
        result = client.download_archive(REF, SHA, dest)

    assert result.path == dest / "repo.zip"
    assert result.path.read_bytes() == body
    assert result.size_bytes == len(body)
    assert result.commit_sha == SHA
    assert not (dest / "repo.zip.part").exists()

    api_request, archive_request = fake.requests
    assert api_request.url.path == ZIPBALL_PATH
    assert api_request.headers["authorization"] == "Bearer ghp_secret"
    assert archive_request.url.host == CODELOAD
    assert "authorization" not in archive_request.headers


@pytest.mark.parametrize(
    "location",
    [
        "https://evil.com/x.zip",
        "http://codeload.github.com/x.zip",
        "https://codeload.github.com@evil.com/x.zip",
        "https://codeload.github.com.evil.com/x.zip",
        "https://user:pw@codeload.github.com/x.zip",
        "https://codeload.github.com:8443/x.zip",
        "https://codeload.github.com:abc/x.zip",
        "file:///etc/passwd",
        "https://169.254.169.254/latest/meta-data",
        "",
    ],
)
def test_unapproved_redirect_target_is_refused(location, tmp_path):
    # Only the API route exists, so any request to another host would raise in FakeGitHub.
    routes = {(API, ZIPBALL_PATH): httpx.Response(302, headers={"location": location})}
    fake = FakeGitHub(routes)
    with make_client(fake) as client:
        with pytest.raises(GitHubError):
            client.download_archive(REF, SHA, tmp_path / "job")
    assert len(fake.requests) == 1


@pytest.mark.parametrize("bad_sha", ["main", "abc", "A" * 40, "../../etc", "a" * 41, ""])
def test_download_rejects_invalid_sha_before_any_request(bad_sha, tmp_path):
    fake = FakeGitHub({})
    with make_client(fake) as client:
        with pytest.raises(ValueError):
            client.download_archive(REF, bad_sha, tmp_path / "job")
    assert fake.requests == []


def test_download_missing_commit_is_not_found(tmp_path):
    fake = FakeGitHub({(API, ZIPBALL_PATH): httpx.Response(404, json={"message": "Not Found"})})
    with make_client(fake) as client:
        with pytest.raises(RepositoryNotFound):
            client.download_archive(REF, SHA, tmp_path / "job")


def test_download_when_api_does_not_redirect_is_an_error(tmp_path):
    fake = FakeGitHub({(API, ZIPBALL_PATH): httpx.Response(200, content=b"surprise")})
    with make_client(fake) as client:
        with pytest.raises(GitHubError):
            client.download_archive(REF, SHA, tmp_path / "job")


def test_declared_content_length_over_limit_is_refused_early(tmp_path):
    response = httpx.Response(200, headers={"content-length": "1000"}, content=b"x" * 1000)
    dest = tmp_path / "job"
    with make_client(FakeGitHub(download_routes(response)), max_archive_bytes=500) as client:
        with pytest.raises(RepositoryTooLarge):
            client.download_archive(REF, SHA, dest)
    assert list(dest.iterdir()) == []


def test_streamed_bytes_over_limit_are_cut_off_and_cleaned_up(tmp_path):
    def body():
        # No Content-Length for a generator body, so only the byte counter can stop this.
        for _ in range(5):
            yield b"x" * 100

    dest = tmp_path / "job"
    response = httpx.Response(200, content=body())
    with make_client(FakeGitHub(download_routes(response)), max_archive_bytes=250) as client:
        with pytest.raises(RepositoryTooLarge):
            client.download_archive(REF, SHA, dest)
    assert list(dest.iterdir()) == []


def test_interrupted_download_leaves_no_partial_file(tmp_path):
    def body():
        yield b"abc"
        raise httpx.ReadError("connection reset")

    dest = tmp_path / "job"
    response = httpx.Response(200, content=body())
    with make_client(FakeGitHub(download_routes(response))) as client:
        with pytest.raises(GitHubUnavailable):
            client.download_archive(REF, SHA, dest)
    assert list(dest.iterdir()) == []


def test_download_deadline_is_enforced(tmp_path):
    dest = tmp_path / "job"
    response = httpx.Response(200, content=b"x" * 100)
    # A deadline of 0 seconds means the first chunk is already too late.
    with make_client(FakeGitHub(download_routes(response)), max_download_seconds=0) as client:
        with pytest.raises(GitHubUnavailable, match="too long"):
            client.download_archive(REF, SHA, dest)
    assert list(dest.iterdir()) == []


def test_codeload_error_status_is_reported(tmp_path):
    fake = FakeGitHub(download_routes(httpx.Response(500, content=b"boom")))
    with make_client(fake) as client:
        with pytest.raises(GitHubUnavailable):
            client.download_archive(REF, SHA, tmp_path / "job")