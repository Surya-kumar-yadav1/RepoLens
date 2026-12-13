# RepoLens: Progress and Implementation Handoff

**Project:** RepoLens, an AI-powered GitHub codebase assistant  
**Coverage:** Initial backend setup through GitHub URL validation and FastAPI integration  
**Last updated:** 13 December 2026  
**Purpose:** Record what has been implemented, explain how the pieces work, and provide a clear starting point for the next development step.

---

## 1. Project overview

RepoLens is intended to let a developer provide a public GitHub repository URL, index the repository's source code, and ask questions about that codebase. Answers should eventually refer to real files and line ranges from the indexed repository.

The first implementation goal is a safe repository-ingestion pipeline. The planned stages are:

1. Accept and validate a public GitHub repository URL.
2. Retrieve repository metadata from GitHub.
3. Resolve a branch/ref to a specific commit SHA.
4. Download a repository archive for that commit.
5. Extract the archive safely.
6. Filter generated, irrelevant, binary, oversized, and sensitive files.
7. Continue later with parsing, code-aware chunking, embeddings, vector search, and RAG.

This handoff covers only the initial backend foundation and the first ingestion capability: URL validation exposed through FastAPI.

## 2. Work completed so far

### Step 1: Python backend foundation

The backend environment and initial project structure were created.

Completed setup tasks:

- Created a Python virtual environment for backend dependencies.
- Installed FastAPI and the supporting libraries listed in `backend/requirements.txt`.
- Started the backend folder structure.
- Added the FastAPI application entry point at `backend/app/main.py`.
- Added pytest configuration and a `tests/` directory.

The virtual environment is a local development environment and should not be committed to Git. The `.gitignore` excludes `.venv/` and `venv/`.

### Step 2: FastAPI application and health endpoint

The FastAPI application is created in `backend/app/main.py`:

```python
from fastapi import FastAPI

app = FastAPI(
    title="RepoLens API",
    description="AI-powered GitHub codebase assistant",
    version="0.1.0",
)


@app.get("/health")
def health_check() -> dict[str, str]:
    return {"status": "ok"}
```

What this does:

- `FastAPI(...)` creates the application instance.
- `@app.get("/health")` registers a GET endpoint.
- `health_check()` returns a Python dictionary, which FastAPI serializes as JSON.
- The endpoint confirms that the API process is responding. It does not yet check GitHub, a database, or other external services.

Run the backend from the `backend/` directory:

```bash
uvicorn app.main:app --reload
```

Useful local URLs:

- Health endpoint: `http://127.0.0.1:8000/health`
- Interactive API documentation: `http://127.0.0.1:8000/docs`

### Step 3: Dependencies and pytest configuration

The initial `backend/requirements.txt` contains:

```text
fastapi>=0.115
uvicorn[standard]>=0.30
pydantic>=2.7
httpx>=0.27
pytest>=8.0
```

Purpose of the libraries:

| Library | Purpose in RepoLens |
|---|---|
| FastAPI | Defines HTTP API endpoints. |
| Uvicorn | Runs the FastAPI application as an HTTP server. |
| Pydantic | Validates and describes request/response data. |
| HTTPX | Makes HTTP requests to external services such as GitHub. |
| pytest | Runs automated tests. |

The initial `backend/pytest.ini` is:

```ini
[pytest]
pythonpath = .
testpaths = tests
```

This configures pytest to find the backend application modules and to discover tests in the `tests/` directory.

### Step 4: GitHub URL validator

A separate URL-validation service was implemented at:

`backend/app/services/ingestion/url_validator.py`

Its main public function is:

```python
validate_github_url(raw_url: str) -> GitHubRepoRef
```

It accepts a URL string and either returns a validated repository reference or raises `InvalidRepositoryURL`.

#### Main components

**Constants and patterns**

- `ALLOWED_HOSTS` accepts `github.com` and `www.github.com`.
- `MAX_URL_LENGTH` sets the validator's maximum input length to 200 characters.
- `OWNER_PATTERN` validates the GitHub owner/name format used by the implementation.
- `REPO_PATTERN` validates repository names.

**Custom exception**

```python
class InvalidRepositoryURL(ValueError):
    pass
```

This gives URL-validation failures a specific exception type that the API can catch.

**Dataclass**

```python
@dataclass(frozen=True)
class GitHubRepoRef:
    owner: str
    name: str
```

This stores validated repository information. `frozen=True` makes the fields immutable after construction.

It also exposes:

- `full_name`, for example `facebook/react`.
- `canonical_url`, for example `https://github.com/facebook/react`.

The canonical URL is rebuilt from the validated owner and repository name rather than copied from the user's raw input.

#### Validation performed

The validator checks that:

- The input is a string and is not empty after trimming whitespace.
- The URL does not exceed the validator's 200-character limit.
- Spaces, control characters, and backslashes are rejected.
- The URL uses HTTPS.
- The hostname is an allowed GitHub hostname.
- Embedded URL credentials and custom ports are rejected.
- Query strings, fragments, and URL parameters are rejected.
- The path has the expected `/owner/repository` structure.
- A trailing slash is normalized away.
- A repository suffix of `.git` is removed.
- Owner and repository names match the configured regular expressions.
- `.` and `..` repository names are rejected.

This is input-format and host validation. It does **not** establish that the repository exists, is public, or can be downloaded. Those checks belong in the GitHub integration stage.

### Step 5: Direct URL-validator tests

The initial test file is:

`backend/tests/test_url_validator.py`

It tests accepted and rejected URL cases, including:

- Standard GitHub repository URLs.
- URLs with a trailing slash or `.git` suffix.
- Leading/trailing whitespace.
- `github.com` hostname casing and `www.github.com`.
- Invalid hosts and paths.
- Non-HTTPS schemes.
- Credential, port, and host-confusion tricks.
- Query strings and fragments.
- Traversal-like and malformed paths.
- Invalid owner/repository names.
- Overlong and non-string inputs.
- Canonical URL generation.

The initial health test is:

`backend/tests/test_health.py`

It uses FastAPI's `TestClient` to call `/health` and assert that the status code is 200 and the JSON body is `{"status": "ok"}`.

### Step 6: Connecting URL validation to FastAPI

A later implementation supplied by Claude connects the existing validator to an HTTP endpoint. This adds three files/changes.

#### A. Request and response schemas

File:

`backend/app/schemas/repository.py`

Latest supplied code:

```python
from pydantic import BaseModel, Field


class RepositoryCreateRequest(BaseModel):
    # max_length is a cheap first guard; the validator enforces the real rules.
    url: str = Field(
        ...,
        max_length=500,
        examples=["https://github.com/facebook/react"],
    )


class RepositoryRefResponse(BaseModel):
    owner: str
    name: str
    full_name: str
    canonical_url: str
```

`RepositoryCreateRequest` describes the JSON body expected by the endpoint. `RepositoryRefResponse` describes the successful response.

Example request:

```json
{
  "url": "https://github.com/facebook/react"
}
```

Example successful response:

```json
{
  "owner": "facebook",
  "name": "react",
  "full_name": "facebook/react",
  "canonical_url": "https://github.com/facebook/react"
}
```

Pydantic checks the request structure and declared field constraints. The URL validator then performs the more specific GitHub URL checks.

#### B. Repository API route

File:

`backend/app/api/routes/repositories.py`

Latest supplied implementation:

```python
from fastapi import APIRouter, HTTPException

from app.schemas.repository import RepositoryCreateRequest, RepositoryRefResponse
from app.services.ingestion.url_validator import (
    InvalidRepositoryURL,
    validate_github_url,
)

router = APIRouter(
    prefix="/api/repositories",
    tags=["repositories"],
)


@router.post("", response_model=RepositoryRefResponse)
def add_repository(
    payload: RepositoryCreateRequest,
) -> RepositoryRefResponse:
    try:
        ref = validate_github_url(payload.url)
    except InvalidRepositoryURL as exc:
        raise HTTPException(
            status_code=422,
            detail=str(exc),
        ) from exc

    return RepositoryRefResponse(
        owner=ref.owner,
        name=ref.name,
        full_name=ref.full_name,
        canonical_url=ref.canonical_url,
    )
```

How the connection works:

1. The client sends a POST request with JSON.
2. FastAPI uses `RepositoryCreateRequest` to parse and validate the request body.
3. The route reads `payload.url`.
4. The route calls the existing `validate_github_url()` service function.
5. If the validator raises `InvalidRepositoryURL`, the route converts it to an HTTP 422 response.
6. If validation succeeds, the route builds a `RepositoryRefResponse` using the validated fields.
7. FastAPI serializes the response as JSON.

The endpoint returns a canonical URL generated from validated values. It does not yet save a repository record, call GitHub, download code, or start an indexing job.

#### C. Registering the router

File:

`backend/app/main.py`

Latest supplied replacement:

```python
from fastapi import FastAPI

from app.api.routes import repositories

app = FastAPI(
    title="RepoLens API",
    description="AI-powered GitHub codebase assistant",
    version="0.1.0",
)

app.include_router(repositories.router)


@app.get("/health")
def health_check() -> dict[str, str]:
    return {"status": "ok"}
```

`APIRouter` groups related endpoints in a separate file. `app.include_router(...)` registers those routes with the main FastAPI application.

#### D. API integration tests

New file supplied by Claude:

`backend/tests/test_repositories_api.py`

The tests cover:

- A valid URL returns parsed owner and repository information.
- The response contains a canonical URL rather than the raw input.
- Invalid hosts and URL forms return HTTP 422.
- A missing URL field returns HTTP 422.
- A non-string URL returns HTTP 422.
- An overlong URL returns HTTP 422.

The user reported that the updated implementation passed all 74 tests and that the live endpoint was also tested using `curl`. These results were reported by the user; the later four-file version was supplied in the conversation and was not part of the originally uploaded ZIP snapshot.

---

## 3. Current request flow

The intended flow after the API integration is:

```text
Client (curl / Swagger UI / future React frontend)
                  |
                  | POST request containing JSON {"url": "..."}
                  v
         FastAPI application
                  |
                  v
          repositories router
                  |
                  v
       RepositoryCreateRequest
             (Pydantic)
                  |
                  v
        validate_github_url()
                  |
          +-------+-------+
          |               |
      Invalid URL      Valid URL
          |               |
          v               v
     HTTP 422       GitHubRepoRef
                          |
                          v
                 RepositoryRefResponse
                          |
                          v
                    JSON response
```

At this stage, this is a validation flow, not yet a complete repository-ingestion flow.

## 4. Endpoint naming decision to keep in mind

The latest code supplied by Claude registers the URL-validation-only operation at:

```text
POST /api/repositories
```

The route function is named `add_repository`, but it currently only validates and returns parsed repository details. It does not persist or create a repository.

The longer-term project architecture reserves `POST /api/repositories` for adding a repository and initiating its indexing process. To avoid giving the current validation-only operation the meaning of repository creation, the recommended interim naming is:

```text
POST /api/repositories/validate
```

with a function name such as:

```python
def validate_repository(...):
```

Later, when actual repository creation and indexing-job creation are implemented, `POST /api/repositories` can be added for that purpose.

This is an API design recommendation, not a claim that the supplied code cannot run. Either path can technically work; the important point is to keep the endpoint's meaning clear and consistent as the API grows.

## 5. Current folder structure

Combining the original backend structure with the later files supplied for the FastAPI integration, the relevant structure should be:

```text
RepoLens/
├── .gitignore
└── backend/
    ├── app/
    │   ├── __init__.py
    │   ├── main.py
    │   ├── api/
    │   │   ├── __init__.py
    │   │   └── routes/
    │   │       ├── __init__.py
    │   │       └── repositories.py
    │   ├── schemas/
    │   │   ├── __init__.py
    │   │   └── repository.py
    │   └── services/
    │       ├── __init__.py
    │       ├── github/
    │       │   └── __init__.py
    │       └── ingestion/
    │           ├── __init__.py
    │           └── url_validator.py
    ├── tests/
    │   ├── test_health.py
    │   ├── test_url_validator.py
    │   └── test_repositories_api.py
    ├── requirements.txt
    └── pytest.ini
```

Some directories, such as `services/github/`, are currently placeholders for later implementation.

## 6. Testing and running the application

Run these commands from the `backend/` directory.

Start the server:

```bash
uvicorn app.main:app --reload
```

Run all tests:

```bash
pytest -q
```

Open Swagger UI:

```text
http://127.0.0.1:8000/docs
```

Example `curl` request for the latest Claude route (`POST /api/repositories`):

```bash
curl -X POST "http://127.0.0.1:8000/api/repositories" \
  -H "Content-Type: application/json" \
  -d '{"url":"https://github.com/facebook/react"}'
```

If the interim `/validate` path is adopted, change the URL in the command to:

```text
http://127.0.0.1:8000/api/repositories/validate
```

Expected successful response for the example repository:

```json
{
  "owner": "facebook",
  "name": "react",
  "full_name": "facebook/react",
  "canonical_url": "https://github.com/facebook/react"
}
```

Expected behavior for a URL with an unacceptable host is HTTP 422 with a readable `detail` message. A malformed request body is also rejected by FastAPI/Pydantic with HTTP 422.

### Test-count provenance

There are two test-count references in the development history:

- The originally uploaded ZIP snapshot contained the health and URL-validator tests. It was independently run during review and produced **64 passing tests**.
- After the FastAPI route and API integration tests were supplied, the user reported **74 passing tests** and a successful live `curl` test.

These refer to different snapshots of the code and should not be treated as conflicting results.

## 7. Important Python and FastAPI concepts introduced

| Concept | Where it is used | Why it matters |
|---|---|---|
| FastAPI application | `main.py` | Creates the backend HTTP application. |
| Decorators | `@app.get`, `@router.post` | Register functions as HTTP endpoint handlers. |
| APIRouter | `repositories.py` | Organizes related routes outside `main.py`. |
| `include_router()` | `main.py` | Registers a router with the FastAPI application. |
| Pydantic `BaseModel` | `repository.py` | Defines and validates JSON request/response structures. |
| Pydantic `Field` | `repository.py` | Adds field constraints and API schema examples. |
| Python imports | API route | Reuses the existing validator instead of duplicating its logic. |
| Dataclass | `url_validator.py` | Stores parsed repository information in a structured object. |
| `frozen=True` | `GitHubRepoRef` | Prevents changing validated reference fields after creation. |
| `urlparse()` | `url_validator.py` | Separates a URL into scheme, host, path, and other components. |
| Regular expressions | `url_validator.py` | Checks owner and repository name formats. |
| Custom exceptions | `InvalidRepositoryURL` | Identifies URL-validation failures clearly. |
| `HTTPException` | API route | Converts a validation failure into an HTTP error response. |
| TestClient | API tests | Tests FastAPI routes without manually starting a server. |
| pytest parametrization | Validator/API tests | Runs one test function against multiple input cases. |

## 8. What is not implemented yet

The following are still pending for Milestone 1:

### GitHub metadata retrieval

- Implement a GitHub API client in `app/services/github/`.
- Fetch repository metadata using the validated owner and name.
- Confirm that the repository exists and is public/accessible for the MVP.
- Retrieve the default branch and resolve the selected branch/ref to a commit SHA.
- Handle GitHub API errors, rate limits, and unavailable repositories.

### Repository archive download

- Request the source archive for the resolved commit SHA.
- Download it using HTTPX or another suitable HTTP client.
- Add timeouts, size limits, and clear error handling.
- Avoid building download URLs directly from unvalidated user input; use the validated reference and resolved metadata.

### Safe archive extraction

- Extract into an isolated temporary directory.
- Prevent Zip Slip/directory traversal.
- Handle symlinks safely.
- Enforce compressed/uncompressed size limits and file-count limits.
- Clean up temporary files when processing finishes or fails.

### File discovery and filtering

- Ignore directories such as `.git/`, `node_modules/`, `.venv/`, `venv/`, `__pycache__/`, `dist/`, and `build/`.
- Exclude sensitive files such as `.env` files and private keys.
- Detect binary files rather than relying only on file extensions.
- Apply per-file size limits.
- Identify supported source files for later parsing.

### Integration and end-to-end tests

Add tests for GitHub metadata retrieval, unavailable repositories, archive downloading, unsafe archives, extraction limits, and filtering behavior. Use mocks for network-dependent tests so the test suite does not depend on GitHub availability.

## 9. Recommended next implementation step

The next step should be **GitHub metadata retrieval**.

Expected flow:

```text
POST /api/repositories/validate (or current validation endpoint)
                  |
                  v
        validate_github_url()
                  |
                  v
            GitHubRepoRef
                  |
                  v
       GitHub metadata service
                  |
                  v
       HTTPX request to GitHub API
                  |
                  v
     Repository metadata response
                  |
                  v
 Owner + name + default branch + commit SHA
```

Implement this as a separate GitHub service rather than putting network code directly inside the URL validator or route. Keep the validator responsible only for validating and parsing URL input.

Once metadata retrieval is tested, continue to the archive downloader, safe extraction, and file filtering. Do not introduce Tree-sitter, embeddings, Qdrant, LangGraph, or multi-agent functionality yet; those belong to later milestones.

## 10. Reference architecture decisions

The following project decisions should remain consistent as implementation continues:

- Start with public repositories only.
- Pin each indexed repository snapshot to a commit SHA.
- Treat repository contents as untrusted input.
- Never execute arbitrary repository code.
- Validate and constrain URLs before making server-side requests.
- Keep GitHub API communication separate from URL validation.
- Enforce archive, file-count, and file-size limits.
- Keep the backend modular and test each stage independently.
- Add parsing/chunking, embeddings, Qdrant, and RAG only after ingestion works reliably.
- Add LangGraph only when multi-step workflows genuinely require it.

---

## 11. Short status summary

**Completed:**

- Python backend environment and initial structure.
- FastAPI application setup.
- `GET /health` endpoint.
- Dependency and pytest configuration.
- GitHub URL validator with structured `GitHubRepoRef` output.
- Direct tests for URL validation and health check.
- Pydantic repository request/response schemas supplied.
- FastAPI repository router supplied and registered.
- API integration tests supplied.
- User-reported result: 74 tests pass and the live endpoint was tested with `curl`.

**Next:**

Implement the GitHub metadata service, resolve the commit SHA, and then build the archive download, safe extraction, and file-filtering stages.

**Current milestone:** Milestone 1, repository ingestion. The URL-validation part is implemented; the full ingestion pipeline is not yet complete.
