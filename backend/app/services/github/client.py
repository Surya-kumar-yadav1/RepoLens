import re
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote, urlparse

import httpx

from app.core.config import Settings
from app.services.ingestion.url_validator import GitHubRepoRef

# These are constants, not settings, on purpose. Nobody (user, config file, GitHub response)
# can point the client at a different host.
GITHUB_API_BASE = "https://api.github.com"
ARCHIVE_HOST = "codeload.github.com"

# GitHub commit SHAs are 40 lowercase hex characters. We check this before a SHA is ever
# placed into a URL, even though the value came from GitHub.
SHA_PATTERN = re.compile(r"^[0-9a-f]{40}$")

CHUNK_SIZE = 64 * 1024


class GitHubError(Exception):
    # Each error carries the HTTP status the API should answer with, so the route layer
    # does not need a big if/elif chain.
    http_status = 502


class RepositoryNotFound(GitHubError):
    http_status = 404


class RepositoryNotPublic(GitHubError):
    http_status = 403


class EmptyRepository(GitHubError):
    http_status = 422


class RepositoryTooLarge(GitHubError):
    http_status = 413


class GitHubRateLimited(GitHubError):
    http_status = 429

    def __init__(self, message: str, retry_after: int | None = None):
        super().__init__(message)
        self.retry_after = retry_after


class GitHubUnavailable(GitHubError):
    http_status = 502


@dataclass(frozen=True)
class RepositoryMetadata:
    owner: str
    name: str
    default_branch: str
    commit_sha: str
    is_private: bool
    size_kb: int

    @property
    def full_name(self) -> str:
        return f"{self.owner}/{self.name}"

    @property
    def canonical_url(self) -> str:
        return f"https://github.com/{self.owner}/{self.name}"


@dataclass(frozen=True)
class DownloadedArchive:
    path: Path
    size_bytes: int
    commit_sha: str


class GitHubClient:
    def __init__(self, settings: Settings, transport: httpx.BaseTransport | None = None):
        self._token = settings.github_token or None
        self._max_repo_size_kb = settings.max_repo_size_kb
        self._max_archive_bytes = settings.max_archive_bytes
        self._max_download_seconds = settings.max_download_seconds
        # follow_redirects stays off. Every redirect is handled by hand below, so a GitHub
        # response can never silently send us (o
        # 
        # 
        # 
        # r our token) to a host we did not approve.
        # `transport` exists so tests can plug in a fake GitHub without any network.
        self._http = httpx.Client(
            timeout=httpx.Timeout(settings.github_timeout_seconds, connect=5.0),
            follow_redirects=False,
            transport=transport,
        )

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "GitHubClient":
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    # ---------------------------------------------------------------- metadata

    def get_repository_metadata(self, ref: GitHubRepoRef) -> RepositoryMetadata:
        repo = self._get_json(
            f"/repos/{ref.owner}/{ref.name}",
            not_found=RepositoryNotFound("Repository not found, or it is private."),
        )

        # An unauthenticated request cannot see private repos at all (they look like 404),
        # but a token can. Either way, only public repositories are supported for now.
        if repo.get("private") is not False:
            raise RepositoryNotPublic("Only public repositories are supported right now.")
        if repo.get("disabled"):
            raise RepositoryNotFound("This repository is disabled on GitHub.")

        default_branch = repo.get("default_branch")
        if not isinstance(default_branch, str) or not default_branch:
            raise GitHubError("GitHub did not report a default branch for this repository.")

        size_kb = repo.get("size")
        size_kb = size_kb if isinstance(size_kb, int) else 0
        if size_kb > self._max_repo_size_kb:
            raise RepositoryTooLarge(
                f"Repository is too large ({size_kb // 1024} MB). "
                f"The limit is {self._max_repo_size_kb // 1024} MB."
            )

        # We ask the branches endpoint, not /commits/{name}. A tag and a branch can share a
        # name, and /commits would be free to resolve the tag. The branch is what we want.
        branch = self._get_json(
            f"/repos/{ref.owner}/{ref.name}/branches/{quote(default_branch, safe='')}",
            not_found=EmptyRepository("The default branch has no commits. Is the repository empty?"),
        )
        commit = branch.get("commit")
        sha = commit.get("sha") if isinstance(commit, dict) else None
        if not isinstance(sha, str) or not SHA_PATTERN.fullmatch(sha):
            raise GitHubError("GitHub returned an invalid commit SHA.")

        owner, name = ref.owner, ref.name
        # GitHub treats names case-insensitively. We store GitHub's own casing so the same
        # repository added as "Facebook/React" and "facebook/react" is recognised as one.
        full_name = repo.get("full_name")
        if isinstance(full_name, str) and full_name.count("/") == 1:
            api_owner, api_name = full_name.split("/")
            if api_owner.lower() == owner.lower() and api_name.lower() == name.lower():
                owner, name = api_owner, api_name

        return RepositoryMetadata(
            owner=owner,
            name=name,
            default_branch=default_branch,
            commit_sha=sha,
            is_private=False,
            size_kb=size_kb,
        )

    # ---------------------------------------------------------------- download

    def download_archive(
        self, ref: GitHubRepoRef, commit_sha: str, dest_dir: Path
    ) -> DownloadedArchive:
        # A programming error, not a user error, so ValueError instead of GitHubError.
        if not SHA_PATTERN.fullmatch(commit_sha):
            raise ValueError("commit_sha must be a full 40-character lowercase hex SHA.")

        # Step 1: ask the API for the zipball of this exact commit. GitHub answers with a
        # 302 pointing at codeload.github.com, a short-lived URL that serves the file.
        response = self._api_get(f"/repos/{ref.owner}/{ref.name}/zipball/{commit_sha}")
        self._raise_for_status(
            response, not_found=RepositoryNotFound("Repository or commit not found.")
        )
        if response.status_code != 302:
            raise GitHubError(f"Unexpected response from GitHub (HTTP {response.status_code}).")
        archive_url = _approved_archive_url(response.headers.get("location"))

        dest_dir.mkdir(parents=True, exist_ok=True)
        final_path = dest_dir / "repo.zip"
        part_path = dest_dir / "repo.zip.part"
        written = 0
        started = time.monotonic()

        try:
            # Step 2: stream the file to disk. No Authorization header here, on purpose: the
            # codeload URL carries its own temporary access, and our GitHub token must never
            # leave api.github.com.
            with self._http.stream(
                "GET", archive_url, headers={"User-Agent": "RepoLens"}
            ) as archive:
                self._raise_for_status(
                    archive, not_found=RepositoryNotFound("Repository archive not found.")
                )
                if archive.status_code != 200:
                    raise GitHubError(
                        f"Unexpected response from GitHub (HTTP {archive.status_code})."
                    )

                # Content-Length lets us refuse early, but it can be missing or wrong,
                # so the byte counter in the loop below is the real protection.
                declared = archive.headers.get("content-length")
                if declared and declared.isdigit() and int(declared) > self._max_archive_bytes:
                    raise self._too_large_error()

                with part_path.open("wb") as out:
                    for chunk in archive.iter_bytes(CHUNK_SIZE):
                        written += len(chunk)
                        if written > self._max_archive_bytes:
                            raise self._too_large_error()
                        # httpx timeouts apply per read, so a server dripping one byte at a
                        # time would never trip them. This overall deadline catches that.
                        if time.monotonic() - started >= self._max_download_seconds:
                            raise GitHubUnavailable("The download took too long. Please try again.")
                        out.write(chunk)

            # Rename only after the whole file arrived, so final_path is never half-written.
            part_path.replace(final_path)
        except httpx.HTTPError as exc:
            raise GitHubUnavailable(
                "The download from GitHub was interrupted. Please try again."
            ) from exc
        finally:
            # After a successful rename the .part file is gone, so this only cleans up failures.
            part_path.unlink(missing_ok=True)

        return DownloadedArchive(path=final_path, size_bytes=written, commit_sha=commit_sha)

    # ----------------------------------------------------------------- helpers

    def _too_large_error(self) -> RepositoryTooLarge:
        return RepositoryTooLarge(
            f"Repository archive is larger than the {self._max_archive_bytes // (1024 * 1024)} MB limit."
        )

    def _api_headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            # GitHub rejects requests without a User-Agent.
            "User-Agent": "RepoLens",
        }
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        return headers

    def _api_get(self, path: str) -> httpx.Response:
        # `path` is built only from validated owner/name, a validated SHA, or a branch name
        # GitHub itself reported (URL-encoded). The host is the GITHUB_API_BASE constant.
        try:
            return self._http.get(f"{GITHUB_API_BASE}{path}", headers=self._api_headers())
        except httpx.HTTPError as exc:
            raise GitHubUnavailable("Could not reach GitHub. Please try again.") from exc

    def _get_json(self, path: str, *, not_found: GitHubError) -> dict:
        response = self._api_get(path)
        self._raise_for_status(response, not_found=not_found)
        if 300 <= response.status_code < 400:
            # GitHub answers 301 for renamed or transferred repos. We do not follow it.
            raise GitHubError("This repository has moved or been renamed. Please use its current URL.")
        if response.status_code != 200:
            raise GitHubError(f"Unexpected response from GitHub (HTTP {response.status_code}).")
        try:
            data = response.json()
        except ValueError as exc:
            raise GitHubError("GitHub returned an unreadable response.") from exc
        if not isinstance(data, dict):
            raise GitHubError("GitHub returned an unexpected response.")
        return data

    @staticmethod
    def _raise_for_status(response: httpx.Response, *, not_found: GitHubError) -> None:
        if response.status_code < 400:
            return
        # Streamed responses must be read before .text is available. Error bodies are tiny.
        response.read()

        status = response.status_code
        if status == 429 or (status == 403 and _is_rate_limited(response)):
            raise GitHubRateLimited(
                "GitHub rate limit reached. Please try again later.",
                retry_after=_retry_after_seconds(response),
            )
        if status == 404:
            raise not_found
        if status == 409:
            raise EmptyRepository("The repository is empty.")
        if status == 451:
            raise RepositoryNotFound("This repository is unavailable for legal reasons.")
        if status == 403:
            raise RepositoryNotPublic("GitHub denied access to this repository.")
        if status >= 500:
            raise GitHubUnavailable("GitHub is having problems. Please try again shortly.")
        raise GitHubError(f"Unexpected response from GitHub (HTTP {status}).")


def _is_rate_limited(response: httpx.Response) -> bool:
    if response.headers.get("x-ratelimit-remaining") == "0":
        return True
    if "retry-after" in response.headers:
        return True
    # GitHub's "secondary" rate limits come without those headers and only say so in the message.
    return "rate limit" in response.text.lower()


def _retry_after_seconds(response: httpx.Response) -> int | None:
    retry_after = response.headers.get("retry-after", "")
    if retry_after.isdigit():
        return int(retry_after)
    reset = response.headers.get("x-ratelimit-reset", "")
    if reset.isdigit():
        return max(0, int(reset) - int(time.time()))
    return None


def _approved_archive_url(location: str | None) -> str:
    unapproved = GitHubError("GitHub redirected the download to an unapproved location.")
    if not location:
        raise GitHubError("GitHub did not provide a download location.")
    try:
        parsed = urlparse(location)
        port = parsed.port
    except ValueError:
        raise unapproved
    # Compare .hostname, not the raw string, so tricks like
    # "https://codeload.github.com@evil.com/..." and "codeload.github.com.evil.com" fail.
    if (
        parsed.scheme != "https"
        or parsed.hostname != ARCHIVE_HOST
        or parsed.username is not None
        or parsed.password is not None
        or port is not None
    ):
        raise unapproved
    return location