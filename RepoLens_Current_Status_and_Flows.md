# RepoLens: Current Progress Guide

This guide explains the work currently present in the RepoLens backend, how its parts fit together, and how to try them locally. It distinguishes code that is implemented from code that is connected to the API.

## 1. What RepoLens is

RepoLens is planned as an assistant for understanding GitHub codebases. The longer-term goal is to let a user provide a repository, have RepoLens index its source code, then ask questions and receive answers linked to files and line numbers.

The current work is the beginning of that system: a FastAPI backend, GitHub URL validation, a GitHub API client, and commit-pinned archive downloading.

## 2. Current status at a glance

| Capability | Current status |
|---|---|
| FastAPI application and health endpoint | Implemented |
| Validate and normalize GitHub repository URLs | Implemented |
| Fetch repository metadata and latest commit SHA from GitHub | Implemented in `GitHubClient` |
| Download a ZIP pinned to a commit SHA | Implemented in `GitHubClient` and the `scripts.try_download` helper |
| API endpoint returns GitHub metadata | **Not connected in the current route file**; the route currently returns parsed URL fields only |
| Safe archive extraction and file filtering | Not implemented; related ingestion files are empty placeholders |
| Code parsing, embeddings, search, and chat | Not implemented |

The GitHub client can be called directly by the development script, but the current `POST /api/repositories` route does not call it. This is important when reading the diagrams below.

## 3. Current API flow

The endpoint currently checks the submitted URL's form, then returns its owner and repository name. It does not verify existence with GitHub through this endpoint.

```mermaid
flowchart TD
    A[Client submits POST /api/repositories] --> B[FastAPI parses JSON request]
    B --> C[RepositoryCreateRequest validates the url field]
    C --> D[validate_github_url checks host, scheme, path and characters]
    D -->|Invalid| E[HTTP 422 with a readable detail]
    D -->|Valid| F[GitHubRepoRef: owner and repository]
    F --> G[Build canonical GitHub URL]
    G --> H[Return owner, name, full_name and canonical_url]
```

The route is in `backend/app/api/routes/repositories.py`; request and response models are in `backend/app/schemas/repository.py`.

Example request:

```json
{
  "url": "https://github.com/octocat/Hello-World"
}
```

Current successful response:

```json
{
  "owner": "octocat",
  "name": "Hello-World",
  "full_name": "octocat/Hello-World",
  "canonical_url": "https://github.com/octocat/Hello-World"
}
```

## 4. URL validation

`backend/app/services/ingestion/url_validator.py` contains `validate_github_url()`. It returns an immutable `GitHubRepoRef` or raises `InvalidRepositoryURL`.

The validator checks that the input:

- Is a non-empty string and no longer than 200 characters.
- Uses HTTPS and the `github.com` or `www.github.com` host.
- Does not contain credentials, a custom port, query, fragment, whitespace, control characters, or backslashes.
- Has exactly an owner and repository path, with optional trailing slash or `.git` suffix.
- Has owner and repository names that match the accepted character rules.

The canonical URL is rebuilt from the validated owner and repository name, rather than copied from the user's original text.

Simplified example:

```python
ref = validate_github_url("https://www.github.com/octocat/Hello-World.git/")
print(ref.owner)         # octocat
print(ref.name)          # Hello-World
print(ref.canonical_url) # https://github.com/octocat/Hello-World
```

URL validation checks the shape and destination host. By itself it does not prove the repository exists.

## 5. GitHub metadata client

`backend/app/services/github/client.py` defines `GitHubClient`. It uses HTTPX to call GitHub's API with fixed GitHub API host settings. It:

1. Requests the repository record using the validated owner and name.
2. Rejects private or disabled repositories for the current public-repository scope.
3. Reads the default branch and repository size.
4. Requests the branch record and validates its 40-character commit SHA.
5. Uses GitHub's casing for the owner and repository when available.

The resulting `RepositoryMetadata` contains the owner, name, default branch, commit SHA, public/private flag, and repository size.

```mermaid
sequenceDiagram
    participant Caller as Script or service
    participant Client as GitHubClient
    participant API as api.github.com
    Caller->>Client: get_repository_metadata(ref)
    Client->>API: GET /repos/{owner}/{repo}
    API-->>Client: default branch, size, visibility, canonical casing
    Client->>API: GET /repos/{owner}/{repo}/branches/{encoded branch}
    API-->>Client: branch commit SHA
    Client-->>Caller: RepositoryMetadata
```

GitHub errors are mapped into clear internal exceptions. The API exception handler maps them to HTTP errors when raised during an API request; rate-limit responses can include a `Retry-After` header.

## 6. Commit-pinned ZIP download

`GitHubClient.download_archive()` downloads the source for a specific full commit SHA. A branch name can move over time; the SHA identifies a particular snapshot.

```mermaid
flowchart TD
    A[Validated repo ref + full commit SHA] --> B[Request GitHub zipball endpoint]
    B --> C{Redirect points to approved HTTPS codeload host?}
    C -->|No| D[Reject redirect]
    C -->|Yes| E[Stream archive without forwarding GitHub token]
    E --> F{Within byte and time limits?}
    F -->|No or download fails| G[Delete partial .part file]
    F -->|Yes| H[Rename repo.zip.part to repo.zip]
    H --> I[Return archive path, byte count and commit SHA]
```

The client uses a byte cap while streaming, an overall download deadline, and a temporary `.part` file so a failed download is not mistaken for a complete ZIP. The redirect is checked before following it, and the GitHub API token is not sent to the archive host.

The current command-line helper in `backend/scripts/try_download.py` performs the metadata lookup and then downloads the archive:

```powershell
python -m scripts.try_download https://github.com/octocat/Hello-World
```

Run it from the `backend` directory. It prints the resolved commit and the saved archive path. It uses a temporary folder under the system temp location.

## 7. API error handling and settings

`backend/app/main.py` registers the FastAPI app, `/health`, the repositories router, and a handler for `GitHubError` exceptions.

`backend/app/core/config.py` contains settings for:

- Optional `GITHUB_TOKEN`.
- GitHub request timeout.
- Repository metadata size pre-check.
- Maximum downloaded archive bytes.
- Maximum overall download time.

`backend/app/core/dependencies.py` creates a `GitHubClient` for API dependency injection and closes it after the request. The current repository route does not yet use this dependency.

## 8. Tests

The tests are under `backend/tests/`. The GitHub client tests use HTTPX's mock transport and a `FakeGitHub`, so they can verify requests and responses without contacting the real internet. The tests cover metadata, authentication headers, GitHub error mapping, redirect validation, download limits, interrupted downloads, and branch URL encoding. The URL validator, health endpoint, and API route have their own tests as well.

The project notes report a passing test run after the latest branch-encoding assertion was updated. That is a reported result; this document-writing pass did not rerun the suite.

Run the tests from `backend`:

```powershell
python -m pytest -v
```

## 9. Run and manually check the API

From the `backend` folder, with the virtual environment active:

```powershell
python -m uvicorn app.main:app --reload
```

Then open:

- Health check: `http://127.0.0.1:8000/health`
- Interactive API docs: `http://127.0.0.1:8000/docs`

Use **POST `/api/repositories`** in the docs to check URL parsing and normalization. In the current route, a well-formed but nonexistent repository can still return a successful response because this endpoint does not call GitHub yet.

Use the separate `scripts.try_download` command to test the actual GitHub API and archive download from your machine.

## 10. Current file map

```text
backend/
├── app/
│   ├── main.py                         FastAPI app, health check, GitHub errors
│   ├── api/routes/repositories.py      URL-validation endpoint
│   ├── schemas/repository.py           Request and response models
│   ├── core/config.py                  GitHub and download settings
│   ├── core/dependencies.py            GitHub client dependency
│   └── services/
│       ├── github/client.py            Metadata lookup and ZIP download
│       └── ingestion/
│           ├── url_validator.py        GitHub URL validation and parsing
│           ├── archive.py              Empty placeholder
│           ├── downloader.py           Empty placeholder
│           ├── file_filter.py          Empty placeholder
│           └── pipeline.py             Empty placeholder
├── scripts/try_download.py             Local real-GitHub smoke-test helper
├── tests/                              Validator, API, health and client tests
├── requirements.txt                    Backend dependencies
└── pytest.ini                          Pytest discovery configuration
```

## 11. What remains

The next concrete integration task is to connect the existing GitHub client to `POST /api/repositories` so that the endpoint actually verifies the repository and returns GitHub metadata. After that, continue the ingestion path:

1. Extract the ZIP safely, rejecting traversal paths and unsafe entries.
2. Filter generated, binary, oversized, and sensitive files.
3. Parse source code and preserve file paths and line numbers.
4. Create code-aware chunks and embeddings.
5. Store searchable chunks and build grounded repository chat with validated citations.

No extraction, file filtering, code parsing, embeddings, vector search, or chat is implemented in the current checkout.
