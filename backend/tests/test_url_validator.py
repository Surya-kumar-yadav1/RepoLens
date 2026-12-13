import pytest

from app.services.ingestion.url_validator import (
    GitHubRepoRef,
    InvalidRepositoryURL,
    validate_github_url,
)


@pytest.mark.parametrize(
    "url, owner, name",
    [
        ("https://github.com/facebook/react", "facebook", "react"),
        ("https://github.com/owner/repo", "owner", "repo"),
        ("https://github.com/owner/repo/", "owner", "repo"),
        ("https://github.com/owner/repo.git", "owner", "repo"),
        ("  https://github.com/owner/repo  ", "owner", "repo"),
        ("https://GitHub.com/owner/repo", "owner", "repo"),
        ("https://www.github.com/owner/repo", "owner", "repo"),
        ("https://github.com/Surya-kumar-yadav1/my.repo_name", "Surya-kumar-yadav1", "my.repo_name"),
        ("https://github.com/a/b", "a", "b"),
    ],
)
def test_valid_urls_are_accepted(url, owner, name):
    ref = validate_github_url(url)
    assert ref == GitHubRepoRef(owner=owner, name=name)


def test_canonical_url_is_rebuilt_from_validated_parts():
    ref = validate_github_url("https://www.GitHub.com/owner/repo.git/")
    assert ref.canonical_url == "https://github.com/owner/repo"
    assert ref.full_name == "owner/repo"


@pytest.mark.parametrize(
    "url",
    [
        "https://google.com/repo",
        "https://google.com/owner/repo",
        "https://github.com/owner",
        "https://github.com/",
        "https://github.com",
        "https://github.com/owner/repo/tree/main",
        "https://github.com/owner/repo/blob/main/README.md",
        "https://github.com/owner/repo/issues",
        "",
        "   ",
        "github.com/owner/repo",
        "owner/repo",
        "not a url",
    ],
)
def test_wrong_shape_or_host_is_rejected(url):
    with pytest.raises(InvalidRepositoryURL):
        validate_github_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "http://github.com/owner/repo",
        "ftp://github.com/owner/repo",
        "file:///etc/passwd",
        "javascript:alert(1)",
        "git@github.com:owner/repo.git",
    ],
)
def test_non_https_schemes_are_rejected(url):
    with pytest.raises(InvalidRepositoryURL):
        validate_github_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com@evil.com/owner/repo",
        "https://user:pass@github.com/owner/repo",
        "https://github.com:8080/owner/repo",
        "https://github.com:443/owner/repo",
        "https://github.com.evil.com/owner/repo",
        "https://evilgithub.com/owner/repo",
        "https://github.com\\@evil.com/owner/repo",
        "https://127.0.0.1/owner/repo",
        "https://localhost/owner/repo",
        "https://169.254.169.254/latest/meta-data",
        "https://github.com:abc/owner/repo",
    ],
)
def test_ssrf_and_host_tricks_are_rejected(url):
    with pytest.raises(InvalidRepositoryURL):
        validate_github_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/owner/repo?tab=readme",
        "https://github.com/owner/repo#readme",
        "https://github.com/owner/repo;params",
        "https://github.com/owner/../repo",
        "https://github.com/owner/..",
        "https://github.com/owner/.",
        "https://github.com/../repo",
        "https://github.com/owner/%2e%2e",
        "https://github.com/owner//repo",
        "https://github.com//owner/repo",
        "https://github.com/owner/re po",
        "https://github.com/owner/re\npo",
        "https://github.com/owner/repo\x00",
        "https://github.com/owner/re\tpo",
    ],
)
def test_traversal_and_injection_are_rejected(url):
    with pytest.raises(InvalidRepositoryURL):
        validate_github_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/-owner/repo",
        "https://github.com/owner-/repo",
        "https://github.com/own--er/repo",
        "https://github.com/own_er/repo",
        "https://github.com/" + "a" * 40 + "/repo",
        "https://github.com/owner/" + "r" * 101,
        "https://github.com/owner/repo$",
        "https://github.com/owner/repo.git.git/extra",
    ],
)
def test_invalid_owner_or_repo_names_are_rejected(url):
    with pytest.raises(InvalidRepositoryURL):
        validate_github_url(url)


def test_overlong_url_is_rejected():
    with pytest.raises(InvalidRepositoryURL):
        validate_github_url("https://github.com/owner/" + "a" * 300)


def test_non_string_input_is_rejected():
    with pytest.raises(InvalidRepositoryURL):
        validate_github_url(None)  # type: ignore[arg-type]