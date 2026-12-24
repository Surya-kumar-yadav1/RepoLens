# RepoLens handoff (as of 24 December 2026)

This file is for another AI or a new chat. It records what has been built, the decisions behind it, what is unverified and what comes next. The full source is at the end.

## 1. Project

RepoLens is an AI-powered GitHub codebase assistant. Planned stack: Python and FastAPI backend, React, TypeScript and MUI frontend, Gemini, Tree-sitter, Qdrant, PostgreSQL. The source of truth is `RepoLens_Project_Architecture.md` with `RepoLens_AI_Handoff_Context.md` (attach both along with this file).

Build in small, testable milestones. No LangGraph or other extra complexity until basic retrieval and RAG work. The first test repository is the LifeCare Hospital Management System.

Dev machine: Windows, Python 3.14. Project at `C:\Users\surya\OneDrive\Desktop\GitProjects\RepoLens\`, venv in the RepoLens root.

## 2. How to work with me

- Keep replies terse and focused on the problem.
- Explain why, along with the code. Comment the code to say why.
- Plain prose, no em dashes.
- Give each file inline with its path so I can copy and paste it. No zip.

## 3. Milestone 1 status: public repository ingestion

| Step | Status |
|---|---|
| FastAPI app and `/health` | Done |
| GitHub URL validator | Done |
| `POST /api/repositories` (validate URL, fetch metadata) | Done |
| GitHub client: metadata and commit-pinned zip download | Done, never run against real GitHub from the AI sandbox |
| Safe zip extraction | Done, reviewed twice |
| File filtering (`file_filter.py`) | **Next, not started** |
| Pipeline (`pipeline.py`) and its endpoint | Not started |

Download and extraction run only through `scripts/try_download.py` and `scripts/try_extract.py`. The API endpoint returns metadata only.

## 4. Changes, in order

1. **Setup:** FastAPI app, `/health`, `requirements.txt`, `.gitignore`, `pytest.ini`. A missing `pytest.ini` had caused `ModuleNotFoundError: No module named 'app'`.
2. **URL validator:** https only, host `github.com` or `www.github.com`, exactly `/owner/repo`, optional `.git` and trailing slash. No credentials, port, query or fragment.
3. **Route and schemas:** `RepositoryCreateRequest` and `RepositoryResponse` (replaces the old `RepositoryRefResponse`).
4. **GitHub client:** metadata, default branch SHA, streaming download with size cap and deadline, error classes mapped to HTTP statuses. Fixed a bug where a branch name containing `/` was not encoded.
5. **Config:** `WORKSPACE_DIR` can be set in `backend\.env`.
6. **Safe extraction, first version:** two phases (plan, then write), Zip Slip refusal, symlink skip, Windows-unsafe name skip, zip bomb limits, cleanup on failure.
7. **First review fixes:** read `orig_filename` so Windows and Linux behave the same, null bytes refused, corrupt archives become `InvalidArchive`, more unsupported flags skipped, macOS symlinks skipped, name and UTF-16 path limits, stricter wrapper folder match, destination restored on failure.
8. **Second review fixes (the reviewer's code, recommended over the previous one):**
   - Only STORED and DEFLATED entries are accepted. A tiny bzip2 bomb made the earlier version use 2,065 MB on Python 3.12.3.
   - Bad header offsets raise `InvalidArchive` instead of a raw `OSError`.
   - Empty entry names are recorded in `skipped`.
   - Tests now simulate both POSIX and Windows `zipfile`.
   - `try_extract.py` shows how many more entries were skipped after the first 20.
   - The exact length limit test uses a shorter 255 byte name and checks the 255 character limit in planning, so it does not exceed Windows MAX_PATH in deep temp folders.

## 5. Design decisions to keep

- GitHub requests are built only from the validated owner and repo. Never download a user-supplied URL.
- Redirects are followed by hand. Only `https://codeload.github.com` is accepted, and the token is never sent there.
- Downloads are pinned to a commit SHA, not a moving branch.
- Zip Slip refuses the whole archive. Odd but harmless entries are skipped.
- Keep `.env` and GitHub tokens out of git and logs.

## 6. Verification state

- The code in section 9 passes **324 tests** on Linux with Python 3.13. On Windows expect 322 passed and 2 skipped (a POSIX permission-bits test, run twice).
- **Which `archive.py` is on my machine is unconfirmed.** Section 9 has the recommended version (step 8). I have not reported whether I copied `archive.py`, `try_extract.py` and `test_archive.py` or run `pytest` since.
- A reviewer's copy of the project lacked `tests/test_config.py`. Check that it exists.
- Not verified: a real GitHub call, the `%2F` branch encoding against real GitHub, and behavior on my Python 3.14.

## 7. Open setup items

- Set a short workspace path outside OneDrive, for example `WORKSPACE_DIR=C:\RepoLensData`. I had proposed `backend\RepoData`. If I keep that, add `backend/RepoData/` to `.gitignore`.
- Why it matters: `archive.py` still skips any file whose full path is over 240 characters (`max_path_chars`), so a long workspace path loses deep repository files.
- Consider moving the project and `.venv` out of OneDrive.
- Check that `.env` is ignored: `git check-ignore -v backend/.env`.
- Add `desktop.ini` to `.gitignore`.

## 8. Next step: `file_filter.py`

Walk the extracted folder and keep or skip each file.

- Skip folders: `.git`, `node_modules`, `.venv`, `venv`, `__pycache__`, `dist`, `build`, `coverage`, `.next`, `.cache`, `vendor`.
- Skip secrets (`.env`, `.env.*`, `*.pem`, `*.key`, `*.p12`, `*.pfx`, `*.keystore`), lock files, binaries, and large or generated files.
- Keep and tag with path, language and size: `.py`, `.js .jsx .mjs .cjs`, `.ts .tsx`, `.java`, `.c .h`, `.cpp .cc .cxx .hpp .hh .hxx`, `.go`, `.sql`, `.md .mdx`, selected `.json`.

Then `pipeline.py` (validate, metadata, download, extract, filter, cleanup, one workspace per job) behind an endpoint. Milestone 2 is Tree-sitter parsing and chunking.

Run the server from `backend` with `uvicorn app.main:app --reload` and the tests with `pytest`.

## 9. Source code

The `__init__.py` files in the package folders are empty. `.env` is deliberately left out.

### `.gitignore`

```
.venv/
venv/
__pycache__/
*.pyc
.pytest_cache/
.env
.env.*
backend/data/
node_modules/
dist/
build/
.DS_Store
.idea/
.vscode/
```

### `backend/requirements.txt`

```
fastapi>=0.115
uvicorn[standard]>=0.30
pydantic>=2.7
pydantic-settings>=2.3
httpx>=0.27
pytest>=8.0
```

### `backend/pytest.ini`

```
[pytest]
pythonpath = .
testpaths = tests
```

### `backend/app/main.py`

```python
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.api.routes import repositories
from app.services.github.client import GitHubError, GitHubRateLimited

app = FastAPI(
    title="RepoLens API",
    description="AI-powered GitHub codebase assistant",
    version="0.1.0",
)

app.include_router(repositories.router)


@app.exception_handler(GitHubError)
def handle_github_error(request: Request, exc: GitHubError) -> JSONResponse:
    # Same {"detail": "<message>"} shape as the URL validation errors.
    headers = {}
    if isinstance(exc, GitHubRateLimited) and exc.retry_after is not None:
        headers["Retry-After"] = str(exc.retry_after)
    return JSONResponse(status_code=exc.http_status, content={"detail": str(exc)}, headers=headers)


@app.get("/health")
def health_check() -> dict[str, str]:
    return {"status": "ok"}
```

### `backend/app/core/config.py`

```python
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# Resolved from this file's location (backend/app/core/config.py), so the default does not
# depend on which folder the server or a script happens to be started from.
BACKEND_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    # Values come from environment variables (GITHUB_TOKEN, MAX_ARCHIVE_BYTES, ...) or from a
    # local .env file in the backend folder. .env is git-ignored, so secrets stay out of the repo.
    model_config = SettingsConfigDict(env_file=BACKEND_DIR / ".env", extra="ignore")

    # Where downloaded zips (and later the extracted files) live while a repository is being
    # processed. Each job gets its own subfolder here. To move it, set WORKSPACE_DIR in .env,
    # for example WORKSPACE_DIR=D:\repolens-data
    workspace_dir: Path = BACKEND_DIR / "data" / "workspaces"

    # Optional. Without it GitHub allows about 60 API requests per hour per IP; with it, 5000.
    github_token: str | None = None
    github_timeout_seconds: float = 15.0

    # Metadata pre-check. GitHub reports repo size in KB and it includes git history,
    # so this is only an early, cheap rejection. The streaming byte cap below is the real limit.
    max_repo_size_kb: int = 500_000

    # Hard limits enforced while streaming the archive to disk.
    max_archive_bytes: int = 100 * 1024 * 1024
    max_download_seconds: float = 120.0


@lru_cache
def get_settings() -> Settings:
    return Settings()
```

### `backend/app/core/dependencies.py`

```python
from collections.abc import Iterator

from app.core.config import get_settings
from app.services.github.client import GitHubClient


def get_github_client() -> Iterator[GitHubClient]:
    client = GitHubClient(get_settings())
    try:
        yield client
    finally:
        # Closing releases the HTTP connection pool once the request is finished.
        client.close()
```

### `backend/app/schemas/repository.py`

```python
from pydantic import BaseModel, Field


class RepositoryCreateRequest(BaseModel):
    # No max_length here on purpose: the validator already enforces the length limit,
    # and a second limit in Pydantic would return a different error shape (a list).
    url: str = Field(..., examples=["https://github.com/facebook/react"])


class RepositoryResponse(BaseModel):
    owner: str
    name: str
    full_name: str
    canonical_url: str
    default_branch: str
    commit_sha: str
    is_private: bool
    size_kb: int
```

### `backend/app/api/routes/repositories.py`

```python
from fastapi import APIRouter, Depends, HTTPException

from app.core.dependencies import get_github_client
from app.schemas.repository import RepositoryCreateRequest, RepositoryResponse
from app.services.github.client import GitHubClient
from app.services.ingestion.url_validator import InvalidRepositoryURL, validate_github_url

router = APIRouter(prefix="/api/repositories", tags=["repositories"])


@router.post("", response_model=RepositoryResponse)
def add_repository(
    payload: RepositoryCreateRequest,
    github: GitHubClient = Depends(get_github_client),
) -> RepositoryResponse:
    try:
        ref = validate_github_url(payload.url)
    except InvalidRepositoryURL as exc:
        # 422 because the request was well-formed JSON but the URL value is unacceptable.
        raise HTTPException(status_code=422, detail=str(exc))

    # Only the validated owner/name reaches the GitHub client. GitHub errors (not found,
    # private, rate limited, ...) are turned into HTTP responses by the handler in main.py.
    metadata = github.get_repository_metadata(ref)

    return RepositoryResponse(
        owner=metadata.owner,
        name=metadata.name,
        full_name=metadata.full_name,
        canonical_url=metadata.canonical_url,
        default_branch=metadata.default_branch,
        commit_sha=metadata.commit_sha,
        is_private=metadata.is_private,
        size_kb=metadata.size_kb,
    )
```

### `backend/app/services/ingestion/url_validator.py`

```python
import re
from dataclasses import dataclass
from urllib.parse import urlparse

ALLOWED_HOSTS = {"github.com", "www.github.com"}
MAX_URL_LENGTH = 200

# GitHub usernames: 1-39 chars, alphanumeric or single hyphens, cannot start or end with a hyphen.
OWNER_PATTERN = re.compile(r"^(?!-)(?!.*--)[A-Za-z0-9-]{1,39}(?<!-)$")

# Repo names allow dots, underscores and hyphens, up to 100 chars.
REPO_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,100}$")


class InvalidRepositoryURL(ValueError):
    pass


@dataclass(frozen=True)
class GitHubRepoRef:
    owner: str
    name: str

    @property
    def full_name(self) -> str:
        return f"{self.owner}/{self.name}"

    @property
    def canonical_url(self) -> str:
        # We rebuild the URL from validated parts instead of echoing user input,
        # so nothing the user typed can leak into a later server-side request.
        return f"https://github.com/{self.owner}/{self.name}"


def validate_github_url(raw_url: str) -> GitHubRepoRef:
    if not isinstance(raw_url, str):
        raise InvalidRepositoryURL("URL must be a string.")

    url = raw_url.strip()

    if not url:
        raise InvalidRepositoryURL("URL is empty.")

    if len(url) > MAX_URL_LENGTH:
        raise InvalidRepositoryURL("URL is too long.")

    # Control characters, spaces and backslashes are used in parser-confusion tricks
    # (e.g. "https://github.com\@evil.com"), so we refuse them outright.
    if any(ch.isspace() or ord(ch) < 32 or ch == "\\" for ch in url):
        raise InvalidRepositoryURL("URL contains illegal characters.")

    try:
        parsed = urlparse(url)
        port = parsed.port
    except ValueError:
        raise InvalidRepositoryURL("URL is malformed.")

    if parsed.scheme != "https":
        raise InvalidRepositoryURL("Only https URLs are allowed.")

    # hostname is lowercased and stripped of userinfo/port by urlparse, so we compare
    # against it, not against netloc. This blocks "https://github.com@evil.com/x/y".
    if parsed.hostname not in ALLOWED_HOSTS:
        raise InvalidRepositoryURL("Only github.com repositories are allowed.")

    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise InvalidRepositoryURL("Credentials in the URL are not allowed.")

    if port is not None:
        raise InvalidRepositoryURL("Custom ports are not allowed.")

    if parsed.query or parsed.fragment or parsed.params:
        raise InvalidRepositoryURL("Query strings and fragments are not allowed.")

    path = parsed.path
    if path.endswith("/"):
        path = path[:-1]

    parts = path.split("/")
    # A valid path looks like "/owner/repo", which splits into ["", "owner", "repo"].
    if len(parts) != 3 or parts[0] != "":
        raise InvalidRepositoryURL(
            "URL must look like https://github.com/<owner>/<repo>."
        )

    owner, repo = parts[1], parts[2]

    if repo.endswith(".git"):
        repo = repo[: -len(".git")]

    if not OWNER_PATTERN.fullmatch(owner):
        raise InvalidRepositoryURL("Invalid repository owner.")

    # "." and ".." would be path traversal if a name ever reached the filesystem.
    if repo in {".", ".."} or not REPO_PATTERN.fullmatch(repo):
        raise InvalidRepositoryURL("Invalid repository name.")

    return GitHubRepoRef(owner=owner, name=repo)
```

### `backend/app/services/github/client.py`

```python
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
        # response can never silently send us (or our token) to a host we did not approve.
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
        # safe="" encodes "/" as %2F too, so "release/2026" stays one path segment instead of
        # being read as two.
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
```

### `backend/app/services/ingestion/archive.py`

```python
import re
import shutil
import stat
import sys
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path
CHUNK_SIZE = 64 * 1024
# Characters Windows does not allow in file names (backslash and control characters included).
# We apply this rule on every OS, so one archive is treated the same way everywhere. RepoLens
# is developed on Windows and will likely run on Linux, and a file we cannot create on one of
# them should not silently exist on the other.
_INVALID_NAME_CHARS = re.compile(r'[<>:"|?*\\\x00-\x1f]')
_RESERVED_NAMES = {"con", "prn", "aux", "nul"}
_RESERVED_NAMES |= {f"com{i}" for i in range(1, 10)}
_RESERVED_NAMES |= {f"lpt{i}" for i in range(1, 10)}
_DRIVE_PREFIX = re.compile(r"^[A-Za-z]:")
# GitHub names the one top-level folder of a download "<owner>-<repo>-<short commit sha>".
# Only a folder that looks like that is treated as a wrapper and removed.
_GITHUB_WRAPPER = re.compile(r"^[^/\\]+-[0-9a-f]{7,40}$")
# Entry flags we refuse to extract. Bit 0: encrypted. Bit 5: "compressed patched data".
# Bit 6: strong encryption. Python cannot read any of them, so we skip the entry instead of
# letting it fail the whole archive.
_UNSUPPORTED_FLAGS = 0x1 | 0x20 | 0x40
# Python's ZipFile bounds per-read decompressed output only for STORED and DEFLATED. Other
# stdlib decompressors (bzip2, lzma, zstd) allocate a whole uncompressed block in RAM before
# enforcing entry file_size, allowing a tiny forged archive to exhaust memory. GitHub archives
# only use STORED and DEFLATED.
_SUPPORTED_COMPRESSION = {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}
# Longest single file or folder name: 255 bytes on Linux (UTF-8), 255 characters on Windows.
MAX_NAME_LENGTH = 255
# A destination folder that leaves less room than this for the paths inside the repository
# could not hold most real projects, so we refuse it up front instead of skipping every file.
MIN_RELATIVE_ROOM = 60
_CORRUPT_ARCHIVE_ERRORS = (
    zipfile.BadZipFile,
    zlib.error,
    EOFError,
    # A file name flagged as UTF-8 whose bytes are not valid UTF-8.
    UnicodeDecodeError,
    # Unsupported zip versions/flags/compression methods and similar.
    NotImplementedError,
    RuntimeError,
)
class ArchiveError(Exception):
    pass
class UnsafeArchive(ArchiveError):
    # The archive tried something only an attacker (or a broken tool) does, such as a path
    # that climbs out of the destination folder. We refuse the whole archive.
    pass
class ArchiveTooLarge(ArchiveError):
    pass
class InvalidArchive(ArchiveError):
    pass
@dataclass(frozen=True)
class ExtractionLimits:
    max_entries: int = 50_000
    # Larger files are skipped, not fatal: a big video in a repo should not block indexing.
    max_file_bytes: int = 25 * 1024 * 1024
    # Everything we would write, added up. This is what stops a zip bomb.
    max_total_bytes: int = 500 * 1024 * 1024
    # Full length of the path we would create. Windows stops working near 260 characters.
    max_path_chars: int = 240
@dataclass(frozen=True)
class SkippedEntry:
    path: str
    reason: str
@dataclass(frozen=True)
class ExtractionResult:
    root: Path
    wrapper_dir: str | None
    files_extracted: int
    bytes_extracted: int
    skipped: tuple[SkippedEntry, ...]
def extract_archive(
    zip_path: Path, dest_dir: Path, limits: ExtractionLimits | None = None
) -> ExtractionResult:
    limits = limits or ExtractionLimits()
    root = Path(dest_dir).resolve()
    # Both of these are programming or configuration errors, not bad archives, so ValueError.
    if _utf16_len(str(root)) + 1 + MIN_RELATIVE_ROOM > limits.max_path_chars:
        raise ValueError("dest_dir is too long to hold repository paths. Use a shorter folder.")
    # Extracting into a folder that already has content could mix old and new files, or
    # overwrite something, so we insist on a fresh or empty destination.
    existed_before = root.exists()
    if existed_before and (not root.is_dir() or any(root.iterdir())):
        raise ValueError("dest_dir must not exist yet, or must be an empty folder.")
    try:
        archive_size = Path(zip_path).stat().st_size
        with zipfile.ZipFile(zip_path) as archive:
            # Phase 1: look at every entry and decide what to do. Nothing is written yet, so a
            # hostile or corrupt archive is refused before it has touched the disk.
            plan, skipped, wrapper = _make_plan(
                archive.infolist(), root, limits, archive_size=archive_size
            )
            # Phase 2: write the files we approved.
            root.mkdir(parents=True, exist_ok=True)
            try:
                bytes_written = _write_files(archive, plan, root, limits)
            except BaseException:
                # Whatever happens, dest_dir ends up as we found it: absent, or empty.
                _undo_extraction(root, existed_before)
                raise
    except _CORRUPT_ARCHIVE_ERRORS as exc:
        raise InvalidArchive("The archive is damaged or uses an unsupported format.") from exc
    return ExtractionResult(
        root=root,
        wrapper_dir=wrapper,
        files_extracted=len(plan),
        bytes_extracted=bytes_written,
        skipped=tuple(skipped),
    )
def _undo_extraction(root: Path, existed_before: bool) -> None:
    if not existed_before:
        shutil.rmtree(root, ignore_errors=True)
        return
    # The caller created this (empty) folder, so it stays, as empty as we found it.
    try:
        for child in root.iterdir():
            if child.is_dir() and not child.is_symlink():
                shutil.rmtree(child, ignore_errors=True)
            else:
                child.unlink(missing_ok=True)
    except OSError:
        pass
# ------------------------------------------------------------------ planning
def _make_plan(
    entries, root: Path, limits: ExtractionLimits, *, archive_size: int | None = None
):
    # Millions of tiny entries can exhaust a disk's file slots long before the byte limits trip.
    if len(entries) > limits.max_entries:
        raise ArchiveTooLarge(
            f"Archive has too many entries ({len(entries)}). The limit is {limits.max_entries}."
        )
    # We always read info.orig_filename, the name exactly as stored in the archive. Python's
    # info.filename is a "cleaned" copy that differs by OS: on Windows it turns "\" into "/",
    # and on every OS it silently cuts the name at a null byte. Those are the very tricks we
    # need to see, and we want the same decision on every OS.
    # This raises UnsafeArchive for any entry that tries to escape, even a skipped-looking one.
    named = [(info, _safe_parts(info.orig_filename)) for info in entries]
    wrapper = _find_wrapper(named)
    accepted = []
    skipped: list[SkippedEntry] = []
    seen: set[tuple[str, ...]] = set()
    for info, parts in named:
        # Folders are created on demand when a file needs them, so folder entries are ignored.
        if _is_dir(info):
            continue
        rel = parts[1:] if wrapper else parts
        if not rel:
            skipped.append(SkippedEntry("", "empty or '.' path component"))
            continue
        label = "/".join(rel)
        reason = _skip_reason(info, rel, label, root, limits)
        # Windows treats "README.md" and "readme.md" as the same file, so we do too, on every OS.
        key = tuple(part.lower() for part in rel)
        if reason is None and key in seen:
            reason = "duplicate path (names that differ only by case collide on Windows)"
        if reason:
            skipped.append(SkippedEntry(label, reason))
            continue
        seen.add(key)
        accepted.append((info, rel))
    # A name cannot be a file and a folder at once ("a" and "a/b.txt"). The folder wins.
    folders = {
        tuple(part.lower() for part in rel[:depth])
        for _, rel in accepted
        for depth in range(1, len(rel))
    }
    plan = []
    for info, rel in accepted:
        if tuple(part.lower() for part in rel) in folders:
            skipped.append(SkippedEntry("/".join(rel), "path is used as both a file and a folder"))
        else:
            plan.append((info, rel))
    # Verify entry offsets and compression methods before writing anything, so malformed ZIP64
    # offsets cannot leak raw ValueError/OSError on seek and unsupported codecs cannot OOM RAM.
    for info, _ in plan:
        if info.compress_type not in _SUPPORTED_COMPRESSION:
            raise InvalidArchive("The archive is damaged or uses an unsupported format.")
        if (
            info.header_offset < 0
            or info.header_offset > sys.maxsize
            or (archive_size is not None and info.header_offset >= archive_size)
        ):
            raise InvalidArchive("The archive is damaged or uses an unsupported format.")
    # Cheap early rejection based on what the archive claims. The real protection is the byte
    # counter while writing, because these numbers come from the (untrusted) archive.
    declared_total = sum(info.file_size for info, _ in plan)
    if declared_total > limits.max_total_bytes:
        raise ArchiveTooLarge(
            f"Archive would expand to {declared_total // (1024 * 1024)} MB. "
            f"The limit is {limits.max_total_bytes // (1024 * 1024)} MB."
        )
    return plan, skipped, wrapper
def _is_dir(info) -> bool:
    # Not info.is_dir(): that looks at the cleaned name, and on Windows "dir\" becomes "dir/".
    return info.orig_filename.endswith("/")
def _safe_parts(name: str) -> tuple[str, ...]:
    # Checks the dangerous things and raises. Anything merely odd is handled by _skip_reason.
    # Python cuts file names at a null byte, but other programs may not, so a name containing
    # one is a deliberate trick and the archive is refused.
    if "\x00" in name:
        raise UnsafeArchive(f"Archive contains an invalid path: {name!r}")
    # Some Windows tools write "\" as the separator. We look at both kinds before deciding.
    normalized = name.replace("\\", "/")
    if normalized.startswith("/") or _DRIVE_PREFIX.match(normalized):
        raise UnsafeArchive(f"Archive contains an absolute path: {name!r}")
    if ".." in normalized.split("/"):
        raise UnsafeArchive(f"Archive contains a path that leaves its folder: {name!r}")
    trimmed = name[:-1] if name.endswith("/") else name
    return tuple(trimmed.split("/")) if trimmed else ()
def _find_wrapper(named) -> str | None:
    # GitHub puts everything inside one folder named like "owner-repo-<sha>". Removing it makes
    # paths look like the repository ("src/app.py"), not like the download. We only strip a
    # folder that looks like that, so an archive whose files simply live in "src/" keeps it.
    first_parts = set()
    has_top_level_file = False
    for info, parts in named:
        if not parts:
            continue
        first_parts.add(parts[0])
        if len(parts) == 1 and not _is_dir(info):
            has_top_level_file = True
    if len(first_parts) == 1 and not has_top_level_file:
        candidate = next(iter(first_parts))
        if _GITHUB_WRAPPER.match(candidate):
            return candidate
    return None
def _skip_reason(info, rel, label: str, root: Path, limits: ExtractionLimits) -> str | None:
    if info.flag_bits & _UNSUPPORTED_FLAGS:
        return "encrypted or specially packed entry"
    special = _special_file_reason(info)
    if special:
        return special
    unportable = _unportable_reason(rel)
    if unportable:
        return unportable
    # Measured in UTF-16 units, which is what Windows counts (an emoji is two of them).
    if _utf16_len(str(root)) + 1 + _utf16_len(label) > limits.max_path_chars:
        return "path too long for Windows"
    if info.file_size > limits.max_file_bytes:
        return "file too large"
    return None
def _special_file_reason(info) -> str | None:
    # Unix file type lives in the top 16 bits of external_attr. It is only meaningful for
    # archives made on Unix (create_system 3) or macOS (19). We never create links or special
    # files, we only write plain files, so a symlink in the archive cannot be used to write
    # outside the folder later. Skipping them also keeps link text out of the index.
    if info.create_system not in (3, 19):
        return None
    kind = stat.S_IFMT(info.external_attr >> 16)
    if kind in (0, stat.S_IFREG):
        return None
    if kind == stat.S_IFLNK:
        return "symlink"
    return "special file (not a regular file)"
def _unportable_reason(parts) -> str | None:
    for part in parts:
        if part in ("", "."):
            return "empty or '.' path component"
        if _INVALID_NAME_CHARS.search(part):
            return "name has characters Windows does not allow"
        if part.endswith((" ", ".")):
            return "name ends with a space or a dot"
        if part.split(".")[0].lower() in _RESERVED_NAMES:
            return "reserved Windows device name"
        if _utf8_len(part) > MAX_NAME_LENGTH or _utf16_len(part) > MAX_NAME_LENGTH:
            return "file or folder name too long"
    return None
def _utf8_len(text: str) -> int:
    return len(text.encode("utf-8", "surrogatepass"))
def _utf16_len(text: str) -> int:
    return len(text.encode("utf-16-le", "surrogatepass")) // 2
# ------------------------------------------------------------------- writing
def _write_files(archive: zipfile.ZipFile, plan, root: Path, limits: ExtractionLimits) -> int:
    total = 0
    for info, rel in plan:
        target = root.joinpath(*rel)
        # Last line of defense. The checks above already rule out "..", absolute paths and
        # drive letters, but this costs almost nothing and would catch a mistake in them.
        if not target.resolve().is_relative_to(root):
            raise UnsafeArchive(f"Entry would be written outside the folder: {info.orig_filename!r}")
        target.parent.mkdir(parents=True, exist_ok=True)
        written = 0
        # "xb" creates the file and fails if it already exists, so nothing is ever overwritten.
        # We also never copy permission bits: files come out as plain, non-executable files.
        with archive.open(info) as source, target.open("xb") as out:
            while chunk := source.read(CHUNK_SIZE):
                written += len(chunk)
                total += len(chunk)
                # Counted as we write, not trusted from the header. Zip bombs lie about sizes.
                if written > limits.max_file_bytes or total > limits.max_total_bytes:
                    raise ArchiveTooLarge("Archive expands to more data than allowed.")
                out.write(chunk)
    return total
```

### `backend/scripts/try_download.py`

```python
import sys
import tempfile
from pathlib import Path

from app.core.config import get_settings
from app.services.github.client import GitHubClient, GitHubError
from app.services.ingestion.url_validator import InvalidRepositoryURL, validate_github_url


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: python -m scripts.try_download https://github.com/owner/repo")
        return 2

    settings = get_settings()

    try:
        ref = validate_github_url(sys.argv[1])
        with GitHubClient(settings) as github:
            meta = github.get_repository_metadata(ref)
            print(f"{meta.full_name} @ {meta.default_branch} -> {meta.commit_sha} ({meta.size_kb} KB)")

            # A fresh folder per run under the configured workspace, so downloads never mix.
            settings.workspace_dir.mkdir(parents=True, exist_ok=True)
            dest = Path(tempfile.mkdtemp(prefix=f"{meta.name}-", dir=settings.workspace_dir))
            archive = github.download_archive(ref, meta.commit_sha, dest)
            print(f"Saved {archive.size_bytes} bytes to {archive.path}")
    except (InvalidRepositoryURL, GitHubError) as exc:
        print(f"Error: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
```

### `backend/scripts/try_extract.py`

```python
import sys
from pathlib import Path
from app.services.ingestion.archive import ArchiveError, extract_archive
def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: python -m scripts.try_extract path\\to\\repo.zip")
        return 2
    zip_path = Path(sys.argv[1])
    if not zip_path.is_file():
        print(f"Error: {zip_path} is not a file.")
        return 2
    # The files go into an "extracted" folder next to the zip.
    dest = zip_path.parent / "extracted"
    try:
        result = extract_archive(zip_path, dest)
    except ValueError as exc:
        # Bad destination: it already has files in it, or its path is too long.
        print(f"Error: {exc} ({dest})")
        return 1
    except ArchiveError as exc:
        print(f"Error: {exc}")
        return 1
    print(f"Extracted {result.files_extracted} files ({result.bytes_extracted:,} bytes) into {result.root}")
    if result.wrapper_dir:
        print(f"Removed GitHub's wrapper folder: {result.wrapper_dir}")
    print(f"Skipped {len(result.skipped)} entries")
    for entry in result.skipped[:20]:
        print(f"  {entry.path}: {entry.reason}")
    if len(result.skipped) > 20:
        print(f"  ... and {len(result.skipped) - 20} more")
    return 0
if __name__ == "__main__":
    sys.exit(main())
```

### `backend/tests/test_health.py`

```python
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health_check_returns_ok():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
```

### `backend/tests/test_config.py`

```python
from pathlib import Path

from app.core.config import Settings


def test_default_workspace_is_an_absolute_path_under_backend_data(monkeypatch):
    # A developer's own WORKSPACE_DIR must not change what the default test checks.
    monkeypatch.delenv("WORKSPACE_DIR", raising=False)
    settings = Settings(_env_file=None)
    assert settings.workspace_dir.is_absolute()
    assert settings.workspace_dir.parts[-2:] == ("data", "workspaces")


def test_workspace_dir_can_be_changed_with_an_environment_variable(monkeypatch, tmp_path):
    monkeypatch.setenv("WORKSPACE_DIR", str(tmp_path / "custom"))
    settings = Settings(_env_file=None)
    assert settings.workspace_dir == Path(tmp_path / "custom")


def test_workspace_dir_can_be_passed_directly(tmp_path):
    settings = Settings(_env_file=None, workspace_dir=tmp_path)
    assert settings.workspace_dir == tmp_path
```

### `backend/tests/test_url_validator.py`

```python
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
```

### `backend/tests/test_repositories_api.py`

```python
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
```

### `backend/tests/test_github_client.py`

```python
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
```

### `backend/tests/test_archive.py`

```python
import errno
import os
import stat
import struct
import zipfile
from pathlib import Path
import pytest
from app.services.ingestion import archive as archive_module
from app.services.ingestion.archive import (
    ArchiveError,
    ArchiveTooLarge,
    ExtractionLimits,
    InvalidArchive,
    UnsafeArchive,
    extract_archive,
)
WRAPPER = "owner-repo-abc1234"
class FakePosixOS:
    # Forces zipfile to behave as on POSIX even when tests run on Windows.
    sep = "/"
    altsep = None
    def __getattr__(self, name):
        return getattr(os, name)
class FakeWindowsOS:
    # Stands in for the `os` module inside zipfile only. On Windows, Python's zipfile rewrites
    # "\" to "/" in every name it reads, before our code sees it. Running each test with both
    # fakes proves our decisions do not depend on which OS the code runs on.
    sep = "\\"
    altsep = "/"
    def __getattr__(self, name):
        return getattr(os, name)
@pytest.fixture(autouse=True, params=["posix-zipfile", "windows-zipfile"])
def zipfile_flavour(request, monkeypatch):
    fake_os = FakePosixOS() if request.param == "posix-zipfile" else FakeWindowsOS()
    monkeypatch.setattr(zipfile, "os", fake_os)
def add(archive, name, data=b"", mode=None, compress=zipfile.ZIP_DEFLATED, create_system=3):
    # Build the entry by hand and set the name afterwards. ZipInfo rewrites "\" to "/" on
    # Windows when you pass the name to its constructor, which would hide the very cases
    # (backslash paths) we want to test, and make tests behave differently per OS.
    info = zipfile.ZipInfo("placeholder", date_time=(2020, 1, 1, 0, 0, 0))
    info.filename = name
    info.compress_type = compress
    info.create_system = create_system
    if mode is not None:
        info.external_attr = mode << 16
    archive.writestr(info, data)
def build_zip(path, entries, compress=zipfile.ZIP_DEFLATED):
    # entries: list of (name, data) or (name, data, mode)
    with zipfile.ZipFile(path, "w") as archive:
        for entry in entries:
            name, data, *rest = entry
            add(archive, name, data, rest[0] if rest else None, compress)
    return path
def central_directory_offsets(raw: bytes) -> list[int]:
    offsets, start = [], 0
    while (index := raw.find(b"PK\x01\x02", start)) != -1:
        offsets.append(index)
        start = index + 4
    return offsets
def everything_under(path):
    return sorted(str(p.relative_to(path)) for p in path.rglob("*"))
# ------------------------------------------------------------- normal archives
def test_extracts_files_and_removes_the_wrapper_folder(tmp_path):
    zip_path = build_zip(
        tmp_path / "repo.zip",
        [
            (f"{WRAPPER}/", b""),
            (f"{WRAPPER}/README.md", b"# Hello"),
            (f"{WRAPPER}/src/app.py", b"print(1)"),
            (f"{WRAPPER}/src/utils/helpers.py", b"x = 2"),
        ],
    )
    dest = tmp_path / "job" / "extracted"
    result = extract_archive(zip_path, dest)
    assert (dest / "README.md").read_text() == "# Hello"
    assert (dest / "src" / "app.py").read_text() == "print(1)"
    assert (dest / "src" / "utils" / "helpers.py").read_text() == "x = 2"
    assert not (dest / WRAPPER).exists()
    assert result.root == dest.resolve()
    assert result.wrapper_dir == WRAPPER
    assert result.files_extracted == 3
    assert result.bytes_extracted == len(b"# Hello") + len(b"print(1)") + len(b"x = 2")
    assert result.skipped == ()
def test_wrapper_is_kept_when_the_archive_has_top_level_files(tmp_path):
    zip_path = build_zip(tmp_path / "repo.zip", [("a.py", b"1"), ("src/b.py", b"2")])
    result = extract_archive(zip_path, tmp_path / "out")
    assert result.wrapper_dir is None
    assert (tmp_path / "out" / "a.py").exists()
    assert (tmp_path / "out" / "src" / "b.py").exists()
@pytest.mark.parametrize(
    "wrapper",
    [
        "facebook-react-0123abc",
        "Surya-kumar-yadav1-LifeCare-Hospital-0123456789abcdef0123456789abcdef01234567",
    ],
)
def test_github_style_wrapper_folders_are_removed(wrapper, tmp_path):
    zip_path = build_zip(tmp_path / "repo.zip", [(f"{wrapper}/src/a.py", b"1")])
    result = extract_archive(zip_path, tmp_path / "out")
    assert result.wrapper_dir == wrapper
    assert (tmp_path / "out" / "src" / "a.py").exists()
@pytest.mark.parametrize("folder", ["src", "owner-repo", "owner-repo-xyz1234", "owner-repo-abc12"])
def test_an_ordinary_single_folder_is_not_mistaken_for_the_wrapper(folder, tmp_path):
    zip_path = build_zip(
        tmp_path / "repo.zip", [(f"{folder}/app.py", b"1"), (f"{folder}/util.py", b"2")]
    )
    result = extract_archive(zip_path, tmp_path / "out")
    assert result.wrapper_dir is None
    assert (tmp_path / "out" / folder / "app.py").exists()
def test_dot_slash_prefix_is_not_treated_as_a_wrapper(tmp_path):
    zip_path = build_zip(tmp_path / "repo.zip", [("./a.py", b"1"), ("./b.py", b"2")])
    result = extract_archive(zip_path, tmp_path / "out")
    assert result.wrapper_dir is None
    assert result.files_extracted == 0
    assert len(result.skipped) == 2
def test_archive_with_only_a_wrapper_folder_extracts_nothing(tmp_path):
    zip_path = build_zip(tmp_path / "repo.zip", [(f"{WRAPPER}/", b"")])
    result = extract_archive(zip_path, tmp_path / "out")
    assert result.files_extracted == 0
def test_existing_empty_destination_is_accepted(tmp_path):
    zip_path = build_zip(tmp_path / "repo.zip", [(f"{WRAPPER}/a.py", b"1")])
    dest = tmp_path / "out"
    dest.mkdir()
    extract_archive(zip_path, dest)
    assert (dest / "a.py").exists()
def test_non_empty_destination_is_refused_and_left_alone(tmp_path):
    zip_path = build_zip(tmp_path / "repo.zip", [(f"{WRAPPER}/a.py", b"1")])
    dest = tmp_path / "out"
    dest.mkdir()
    (dest / "keep.txt").write_text("mine")
    with pytest.raises(ValueError):
        extract_archive(zip_path, dest)
    assert (dest / "keep.txt").read_text() == "mine"
def test_destination_that_is_a_file_is_refused(tmp_path):
    zip_path = build_zip(tmp_path / "repo.zip", [(f"{WRAPPER}/a.py", b"1")])
    dest = tmp_path / "out"
    dest.write_text("i am a file")
    with pytest.raises(ValueError):
        extract_archive(zip_path, dest)
def test_destination_path_that_leaves_no_room_for_repository_paths_is_refused(tmp_path):
    zip_path = build_zip(tmp_path / "repo.zip", [(f"{WRAPPER}/a.py", b"1")])
    dest = tmp_path / "out"
    limits = ExtractionLimits(max_path_chars=len(str(dest.resolve())) + 20)
    # A clear error up front, instead of quietly skipping every single file.
    with pytest.raises(ValueError, match="too long"):
        extract_archive(zip_path, dest, limits)
    assert not dest.exists()
def test_dots_inside_names_are_not_mistaken_for_traversal(tmp_path):
    zip_path = build_zip(
        tmp_path / "repo.zip",
        [(f"{WRAPPER}/v1..2/notes.txt", b"a"), (f"{WRAPPER}/..hidden.txt", b"b")],
    )
    result = extract_archive(zip_path, tmp_path / "out")
    assert result.files_extracted == 2
    assert result.skipped == ()
@pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits")
def test_extracted_files_never_get_executable_or_setuid_bits(tmp_path):
    zip_path = build_zip(
        tmp_path / "repo.zip",
        [(f"{WRAPPER}/run.sh", b"#!/bin/sh", stat.S_IFREG | 0o4755)],
    )
    extract_archive(zip_path, tmp_path / "out")
    mode = (tmp_path / "out" / "run.sh").stat().st_mode
    forbidden = stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH | stat.S_ISUID | stat.S_ISGID
    assert mode & forbidden == 0
# ------------------------------------------------------------------- Zip Slip
@pytest.mark.parametrize(
    "evil_name",
    [
        "../evil.txt",
        f"{WRAPPER}/../evil.txt",
        f"{WRAPPER}/../../evil.txt",
        f"{WRAPPER}/sub/../../../evil.txt",
        "..\\evil.txt",
        f"{WRAPPER}\\..\\..\\evil.txt",
        "/etc/evil.txt",
        "\\evil.txt",
        "C:\\evil.txt",
        "C:/evil.txt",
        "c:evil.txt",
        "../",
        f"{WRAPPER}/..",
        # Python cuts a name at the first null byte, hiding everything after it. Other tools
        # do not, so a null byte is treated as an attack no matter what follows it.
        f"{WRAPPER}/ok.txt\x00../../evil.txt",
        f"{WRAPPER}/a\x00b.txt",
    ],
)
def test_paths_that_escape_the_folder_are_refused_before_anything_is_written(evil_name, tmp_path):
    zip_path = build_zip(
        tmp_path / "repo.zip",
        [(f"{WRAPPER}/ok.txt", b"fine"), (evil_name, b"gotcha")],
    )
    dest = tmp_path / "job" / "extracted"
    with pytest.raises(UnsafeArchive):
        extract_archive(zip_path, dest)
    # Nothing was created: not the destination, not the good file, not anything outside.
    assert not dest.exists()
    assert not (tmp_path / "job" / "evil.txt").exists()
    assert not (tmp_path / "evil.txt").exists()
    assert everything_under(tmp_path) == ["repo.zip"]
# ------------------------------------------------------- symlinks, special files
def test_symlinks_are_skipped_and_cannot_be_used_to_write_outside(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    zip_path = build_zip(
        tmp_path / "repo.zip",
        [
            # A symlink named "link" pointing at a folder outside the destination...
            (f"{WRAPPER}/link", str(outside).encode(), stat.S_IFLNK | 0o777),
            # ...followed by a file "inside" it. A naive extractor would write into `outside`.
            (f"{WRAPPER}/link/evil.txt", b"gotcha"),
            (f"{WRAPPER}/ok.txt", b"fine"),
        ],
    )
    dest = tmp_path / "out"
    result = extract_archive(zip_path, dest)
    assert list(outside.iterdir()) == []
    assert [s.path for s in result.skipped] == ["link"]
    assert result.skipped[0].reason == "symlink"
    assert not (dest / "link").is_symlink()
    # The file lands inside the destination, in a normal folder named "link".
    assert (dest / "link" / "evil.txt").read_bytes() == b"gotcha"
    assert (dest / "ok.txt").exists()
def test_symlinks_made_on_macos_are_skipped_too(tmp_path):
    zip_path = tmp_path / "repo.zip"
    with zipfile.ZipFile(zip_path, "w") as archive:
        # Info-ZIP on macOS reports create_system 19 instead of 3.
        add(archive, f"{WRAPPER}/link", b"/etc/passwd", stat.S_IFLNK | 0o777, create_system=19)
        add(archive, f"{WRAPPER}/ok.txt", b"fine")
    result = extract_archive(zip_path, tmp_path / "out")
    assert [(s.path, s.reason) for s in result.skipped] == [("link", "symlink")]
    assert not (tmp_path / "out" / "link").exists()
def test_unix_mode_bits_are_ignored_for_archives_from_other_systems(tmp_path):
    zip_path = tmp_path / "repo.zip"
    with zipfile.ZipFile(zip_path, "w") as archive:
        # create_system 0 is DOS/Windows, where those bits mean nothing and may be garbage.
        add(archive, f"{WRAPPER}/a.txt", b"fine", stat.S_IFLNK | 0o777, create_system=0)
    result = extract_archive(zip_path, tmp_path / "out")
    assert result.files_extracted == 1
    assert result.skipped == ()
def test_special_files_are_skipped(tmp_path):
    zip_path = build_zip(
        tmp_path / "repo.zip",
        [
            (f"{WRAPPER}/pipe", b"", stat.S_IFIFO | 0o644),
            (f"{WRAPPER}/device", b"", stat.S_IFCHR | 0o644),
            (f"{WRAPPER}/ok.txt", b"fine"),
        ],
    )
    result = extract_archive(zip_path, tmp_path / "out")
    assert {s.path for s in result.skipped} == {"pipe", "device"}
    assert all("special file" in s.reason for s in result.skipped)
    assert result.files_extracted == 1
# --------------------------------------------------- names Windows cannot hold
@pytest.mark.parametrize(
    "bad_name",
    [
        "aux.txt",
        "CON",
        "nul.py",
        "com1.c",
        "LPT9.md",
        "file:stream.txt",
        "a<b.py",
        "a>b.py",
        'a"b.py',
        "a|b.py",
        "a?b.py",
        "a*b.py",
        "trailing.",
        "trailing ",
        "dir /file.py",
        "line\nbreak.py",
        "tab\there.py",
        "back\\slash.py",
        "dir\\",
    ],
)
def test_names_that_are_unsafe_on_windows_are_skipped_not_fatal(bad_name, tmp_path):
    zip_path = build_zip(
        tmp_path / "repo.zip",
        [(f"{WRAPPER}/{bad_name}", b"x"), (f"{WRAPPER}/ok.txt", b"fine")],
    )
    result = extract_archive(zip_path, tmp_path / "out")
    assert result.files_extracted == 1
    assert len(result.skipped) == 1
    assert (tmp_path / "out" / "ok.txt").exists()
def test_odd_path_components_are_skipped(tmp_path):
    zip_path = build_zip(
        tmp_path / "repo.zip",
        [
            (f"{WRAPPER}/a//b.txt", b"x"),
            (f"{WRAPPER}/./c.txt", b"x"),
            (f"{WRAPPER}/ok.txt", b"fine"),
        ],
    )
    result = extract_archive(zip_path, tmp_path / "out")
    assert result.files_extracted == 1
    assert len(result.skipped) == 2
def test_empty_entry_name_is_recorded_as_skipped(tmp_path):
    zip_path = build_zip(tmp_path / "repo.zip", [("", b"x"), ("ok.txt", b"fine")])
    result = extract_archive(zip_path, tmp_path / "out")
    assert result.files_extracted == 1
    assert [(s.path, s.reason) for s in result.skipped] == [("", "empty or '.' path component")]
@pytest.mark.parametrize(
    "long_name",
    [
        "a" * 300 + ".py",
        # 3 bytes each in UTF-8: short in characters, too long in bytes (Linux counts bytes).
        "\u20ac" * 90 + ".py",
        "\u00e9" * 128,
    ],
    ids=["ascii", "euro-signs", "e-acute"],
)
def test_names_longer_than_a_single_file_name_may_be_are_skipped(long_name, tmp_path):
    zip_path = build_zip(
        tmp_path / "repo.zip",
        [(f"{WRAPPER}/{long_name}", b"x"), (f"{WRAPPER}/ok.txt", b"fine")],
    )
    result = extract_archive(zip_path, tmp_path / "out")
    assert result.files_extracted == 1
    assert result.skipped[0].reason == "file or folder name too long"
def test_names_exactly_at_the_length_limit_are_kept(tmp_path):
    # 84 * 3 + 3 = 255 bytes in UTF-8, while only 87 UTF-16 units so it fits inside Windows MAX_PATH
    # even when tmp_path lives in a long directory.
    name = "\u20ac" * 84 + ".py"
    zip_path = build_zip(tmp_path / "repo.zip", [(f"{WRAPPER}/{name}", b"x")])
    dest = tmp_path / "out"
    result = extract_archive(zip_path, dest)
    assert result.files_extracted == 1
    assert (dest / name).exists()
def test_255_char_name_limit_in_planning():
    # A 255-char ASCII component cannot fit inside a real 240-char Windows dest path on disk,
    # so verify the exact 255-unit / 256-unit boundary directly in planning.
    assert archive_module._unportable_reason(("a" * 255,)) is None
    assert archive_module._unportable_reason(("a" * 256,)) == "file or folder name too long"
    assert archive_module._unportable_reason(("\u00e9" * 126 + ".py",)) is None
    assert archive_module._unportable_reason(("\u00e9" * 127 + ".py",)) == "file or folder name too long"
# ------------------------------------------------------------ collisions, length
def test_names_that_differ_only_by_case_do_not_overwrite_each_other(tmp_path):
    zip_path = build_zip(
        tmp_path / "repo.zip",
        [(f"{WRAPPER}/README.md", b"first"), (f"{WRAPPER}/readme.md", b"second")],
    )
    result = extract_archive(zip_path, tmp_path / "out")
    assert result.files_extracted == 1
    assert result.skipped[0].path == "readme.md"
    assert "duplicate" in result.skipped[0].reason
    assert (tmp_path / "out" / "README.md").read_bytes() == b"first"
@pytest.mark.filterwarnings("ignore:Duplicate name")
def test_repeated_identical_entry_is_extracted_once(tmp_path):
    zip_path = tmp_path / "repo.zip"
    with zipfile.ZipFile(zip_path, "w") as archive:
        add(archive, f"{WRAPPER}/a.txt", b"first")
        add(archive, f"{WRAPPER}/a.txt", b"second")
    result = extract_archive(zip_path, tmp_path / "out")
    assert result.files_extracted == 1
    assert (tmp_path / "out" / "a.txt").read_bytes() == b"first"
def test_a_name_cannot_be_both_a_file_and_a_folder(tmp_path):
    zip_path = build_zip(
        tmp_path / "repo.zip",
        [(f"{WRAPPER}/a", b"i am a file"), (f"{WRAPPER}/a/b.txt", b"i am inside a")],
    )
    result = extract_archive(zip_path, tmp_path / "out")
    assert (tmp_path / "out" / "a" / "b.txt").exists()
    assert [s.path for s in result.skipped] == ["a"]
def test_paths_that_would_be_too_long_are_skipped(tmp_path):
    dest = tmp_path / "out"
    # Room for 70 characters of repository path inside the destination.
    limits = ExtractionLimits(max_path_chars=len(str(dest.resolve())) + 71)
    zip_path = build_zip(
        tmp_path / "repo.zip",
        [(f"{WRAPPER}/" + "d" * 80 + "/file.py", b"x"), (f"{WRAPPER}/short.py", b"y")],
    )
    result = extract_archive(zip_path, dest, limits)
    assert result.files_extracted == 1
    assert "too long" in result.skipped[0].reason
def test_path_length_is_counted_the_way_windows_counts_it(tmp_path):
    dest = tmp_path / "out"
    limits = ExtractionLimits(max_path_chars=len(str(dest.resolve())) + 71)
    # 43 characters, which would fit in 70. But each emoji is two UTF-16 units on Windows,
    # so the path is really 83 long and does not fit.
    emoji_name = "\U0001f600" * 40 + ".py"
    zip_path = build_zip(
        tmp_path / "repo.zip",
        [(f"{WRAPPER}/{emoji_name}", b"x"), (f"{WRAPPER}/short.py", b"y")],
    )
    result = extract_archive(zip_path, dest, limits)
    assert result.files_extracted == 1
    assert result.skipped[0].reason == "path too long for Windows"
# ------------------------------------------------------------------ size limits
def test_oversized_file_is_skipped_and_the_rest_extracted(tmp_path):
    zip_path = build_zip(
        tmp_path / "repo.zip",
        [(f"{WRAPPER}/big.bin", b"x" * 500), (f"{WRAPPER}/small.txt", b"ok")],
    )
    result = extract_archive(zip_path, tmp_path / "out", ExtractionLimits(max_file_bytes=100))
    assert result.files_extracted == 1
    assert result.skipped[0].path == "big.bin"
    assert result.skipped[0].reason == "file too large"
    assert not (tmp_path / "out" / "big.bin").exists()
def test_too_many_entries_is_refused_before_writing(tmp_path):
    zip_path = build_zip(
        tmp_path / "repo.zip", [(f"{WRAPPER}/f{i}.txt", b"x") for i in range(10)]
    )
    dest = tmp_path / "out"
    with pytest.raises(ArchiveTooLarge):
        extract_archive(zip_path, dest, ExtractionLimits(max_entries=5))
    assert not dest.exists()
def refuse_to_write(monkeypatch):
    # Swaps the writer for one that fails the test if it is ever reached, proving the archive
    # was rejected during planning, before a single file was created.
    def fail(*args, **kwargs):
        raise AssertionError("files were being written")
    monkeypatch.setattr(archive_module, "_write_files", fail)
def test_declared_total_over_limit_is_refused_before_writing(tmp_path, monkeypatch):
    refuse_to_write(monkeypatch)
    zip_path = build_zip(
        tmp_path / "repo.zip", [(f"{WRAPPER}/f{i}.bin", b"x" * 500) for i in range(3)]
    )
    dest = tmp_path / "out"
    with pytest.raises(ArchiveTooLarge):
        extract_archive(zip_path, dest, ExtractionLimits(max_total_bytes=1000))
    assert not dest.exists()
def test_highly_compressed_zip_bomb_is_refused(tmp_path, monkeypatch):
    refuse_to_write(monkeypatch)
    # 20 MB of zeros squeezes into a few KB. The download limit would never notice it.
    zip_path = build_zip(tmp_path / "bomb.zip", [(f"{WRAPPER}/zeros.bin", b"\0" * (20 * 1024 * 1024))])
    assert zip_path.stat().st_size < 100 * 1024
    dest = tmp_path / "out"
    with pytest.raises(ArchiveTooLarge):
        extract_archive(zip_path, dest, ExtractionLimits(max_total_bytes=5 * 1024 * 1024))
    assert not dest.exists()
@pytest.mark.parametrize(
    "tight_limits",
    [
        ExtractionLimits(max_file_bytes=100, max_total_bytes=10_000),
        ExtractionLimits(max_file_bytes=10_000, max_total_bytes=100),
    ],
    ids=["per-file cap", "total cap"],
)
def test_byte_counter_stops_writing_even_if_planning_let_the_archive_through(tmp_path, tight_limits):
    # Sizes inside an archive are only claims. This runs the writer directly, with a plan that
    # passed planning under generous limits, to prove the counter itself enforces the caps.
    zip_path = build_zip(
        tmp_path / "repo.zip",
        [(f"{WRAPPER}/a.bin", b"x" * 80), (f"{WRAPPER}/b.bin", b"y" * 150)],
    )
    root = (tmp_path / "out").resolve()
    root.mkdir()
    with zipfile.ZipFile(zip_path) as archive:
        plan, _, _ = archive_module._make_plan(archive.infolist(), root, ExtractionLimits())
        with pytest.raises(ArchiveTooLarge):
            archive_module._write_files(archive, plan, root, tight_limits)
def test_bomb_made_of_many_files_that_individually_pass_is_refused(tmp_path):
    zip_path = build_zip(
        tmp_path / "bomb.zip",
        [(f"{WRAPPER}/part{i}.bin", b"\0" * 1_000_000) for i in range(10)],
    )
    with pytest.raises(ArchiveTooLarge):
        extract_archive(zip_path, tmp_path / "out", ExtractionLimits(max_total_bytes=5_000_000))
# --------------------------------------------- broken, lying and encrypted archives
def test_file_that_is_not_a_zip_is_reported_clearly(tmp_path):
    bad = tmp_path / "repo.zip"
    bad.write_bytes(b"this is not a zip file")
    with pytest.raises(InvalidArchive):
        extract_archive(bad, tmp_path / "out")
    assert not (tmp_path / "out").exists()
def make_zip_with_lying_header(tmp_path, compress):
    zip_path = build_zip(
        tmp_path / "repo.zip",
        [(f"{WRAPPER}/a.txt", b"first file is fine"), (f"{WRAPPER}/b.txt", b"b" * 1000)],
        compress=compress,
    )
    raw = bytearray(zip_path.read_bytes())
    second_entry = central_directory_offsets(bytes(raw))[1]
    # The central directory says b.txt is 10 bytes, but 1000 bytes are actually stored.
    struct.pack_into("<I", raw, second_entry + 24, 10)
    zip_path.write_bytes(bytes(raw))
    return zip_path
@pytest.mark.parametrize("compress", [zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED], ids=["stored", "deflated"])
@pytest.mark.parametrize("pre_created", [False, True], ids=["dest-absent", "dest-pre-created"])
def test_header_that_lies_about_size_is_caught_and_destination_restored(tmp_path, compress, pre_created):
    zip_path = make_zip_with_lying_header(tmp_path, compress)
    dest = tmp_path / "out"
    if pre_created:
        dest.mkdir()
    with pytest.raises(InvalidArchive):
        extract_archive(zip_path, dest)
    # a.txt was already written when b.txt failed, so this proves the cleanup ran. The
    # destination ends up exactly as it was found: absent, or an empty folder.
    assert dest.exists() == pre_created
    if pre_created:
        assert list(dest.iterdir()) == []
def test_a_name_flagged_as_utf8_that_is_not_valid_utf8_is_reported_as_damaged(tmp_path):
    zip_path = build_zip(tmp_path / "repo.zip", [(f"{WRAPPER}/\u00e9.py", b"x")])
    raw = zip_path.read_bytes()
    assert "\u00e9".encode() in raw
    zip_path.write_bytes(raw.replace("\u00e9".encode(), b"\xff\xfe"))
    with pytest.raises(InvalidArchive) as info:
        extract_archive(zip_path, tmp_path / "out")
    assert isinstance(info.value.__cause__, UnicodeDecodeError)
def test_corrupt_deflated_data_is_reported_as_damaged_and_cleaned_up(tmp_path):
    zip_path = build_zip(
        tmp_path / "repo.zip",
        [(f"{WRAPPER}/a.txt", b"first file"), (f"{WRAPPER}/b.txt", b"hello world " * 500)],
        compress=zipfile.ZIP_DEFLATED,
    )
    with zipfile.ZipFile(zip_path) as archive:
        entry = archive.infolist()[1]
        offset = entry.header_offset + 30 + len(entry.orig_filename)
    raw = bytearray(zip_path.read_bytes())
    raw[offset + 10] ^= 0xFF
    raw[offset + 11] ^= 0xFF
    zip_path.write_bytes(bytes(raw))
    dest = tmp_path / "out"
    with pytest.raises(InvalidArchive):
        extract_archive(zip_path, dest)
    assert not dest.exists()
@pytest.mark.parametrize(
    "compress",
    [
        zipfile.ZIP_BZIP2,
        zipfile.ZIP_LZMA,
        *([zipfile.ZIP_ZSTANDARD] if hasattr(zipfile, "ZIP_ZSTANDARD") else []),
    ],
)
def test_unbounded_compression_methods_are_rejected_before_writing(compress, tmp_path, monkeypatch):
    refuse_to_write(monkeypatch)
    zip_path = build_zip(
        tmp_path / "repo.zip",
        [(f"{WRAPPER}/a.txt", b"hello world " * 200)],
        compress=compress,
    )
    dest = tmp_path / "out"
    with pytest.raises(InvalidArchive):
        extract_archive(zip_path, dest)
    assert not dest.exists()
def test_negative_header_offset_from_crafted_eocd_is_rejected_before_writing(tmp_path, monkeypatch):
    refuse_to_write(monkeypatch)
    zip_path = build_zip(tmp_path / "repo.zip", [(f"{WRAPPER}/a.txt", b"hello")])
    raw = bytearray(zip_path.read_bytes())
    eocd = raw.rfind(b"PK\x05\x06")
    struct.pack_into("<I", raw, eocd + 16, 5000)
    zip_path.write_bytes(bytes(raw))
    dest = tmp_path / "out"
    with pytest.raises(InvalidArchive):
        extract_archive(zip_path, dest)
    assert not dest.exists()
def test_oversized_zip64_header_offset_is_rejected_before_writing(tmp_path, monkeypatch):
    refuse_to_write(monkeypatch)
    zip_path = build_zip(tmp_path / "repo.zip", [(f"{WRAPPER}/a.txt", b"hello")])
    raw = bytearray(zip_path.read_bytes())
    cd = raw.find(b"PK\x01\x02")
    eocd = raw.rfind(b"PK\x05\x06")
    cd_bytes = bytearray(raw[cd:eocd])
    struct.pack_into("<I", cd_bytes, 42, 0xFFFFFFFF)
    extra = struct.pack("<HHQ", 0x0001, 8, 0xFFFFFFFFFFFFFFFF)
    fn_len, ex_len, _ = struct.unpack_from("<HHH", cd_bytes, 28)
    struct.pack_into("<H", cd_bytes, 30, ex_len + len(extra))
    insert_at = 46 + fn_len + ex_len
    new_cd = bytes(cd_bytes[:insert_at]) + extra + bytes(cd_bytes[insert_at:])
    new_eocd = bytearray(raw[eocd:])
    struct.pack_into("<I", new_eocd, 12, len(new_cd))
    zip_path.write_bytes(bytes(raw[:cd]) + new_cd + bytes(new_eocd))
    dest = tmp_path / "out"
    with pytest.raises(InvalidArchive):
        extract_archive(zip_path, dest)
    assert not dest.exists()
def test_disk_errors_while_writing_are_not_blamed_on_the_archive(tmp_path, monkeypatch):
    zip_path = build_zip(tmp_path / "repo.zip", [(f"{WRAPPER}/a.txt", b"hello")])
    class FullDisk:
        def __enter__(self):
            return self
        def __exit__(self, *exc_info):
            return False
        def write(self, data):
            raise OSError(errno.ENOSPC, "No space left on device")
    real_open = Path.open
    def fake_open(self, mode="r", *args, **kwargs):
        if mode == "xb":
            return FullDisk()
        return real_open(self, mode, *args, **kwargs)
    monkeypatch.setattr(Path, "open", fake_open)
    dest = tmp_path / "out"
    with pytest.raises(OSError) as info:
        extract_archive(zip_path, dest)
    assert not isinstance(info.value, ArchiveError)
    assert info.value.errno == errno.ENOSPC
    assert not dest.exists()
@pytest.mark.parametrize("flag", [0x1, 0x20, 0x40], ids=["encrypted", "patched-data", "strong-encryption"])
def test_entries_python_cannot_read_are_skipped_not_fatal(tmp_path, flag):
    zip_path = build_zip(
        tmp_path / "repo.zip",
        [(f"{WRAPPER}/secret.txt", b"hidden"), (f"{WRAPPER}/ok.txt", b"fine")],
    )
    raw = bytearray(zip_path.read_bytes())
    first_entry = central_directory_offsets(bytes(raw))[0]
    (flags,) = struct.unpack_from("<H", raw, first_entry + 8)
    struct.pack_into("<H", raw, first_entry + 8, flags | flag)
    zip_path.write_bytes(bytes(raw))
    result = extract_archive(zip_path, tmp_path / "out")
    assert [(s.path, s.reason) for s in result.skipped] == [
        ("secret.txt", "encrypted or specially packed entry")
    ]
    assert result.files_extracted == 1
    assert (tmp_path / "out" / "ok.txt").exists()
```
