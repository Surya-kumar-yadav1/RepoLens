from collections import Counter

from fastapi import APIRouter, Depends, HTTPException

from app.core.config import Settings, get_settings
from app.core.dependencies import get_github_client
from app.schemas.repository import RepositoryCreateRequest, RepositoryResponse
from app.services.github.client import GitHubClient
from app.services.ingestion.pipeline import ingest_repository
from app.services.ingestion.url_validator import InvalidRepositoryURL, validate_github_url

router = APIRouter(prefix="/api/repositories", tags=["repositories"])


# A plain "def", not "async def": FastAPI runs it in a worker thread, so a slow download
# does not freeze the rest of the server.
@router.post("", response_model=RepositoryResponse)
def add_repository(
    payload: RepositoryCreateRequest,
    github: GitHubClient = Depends(get_github_client),
    settings: Settings = Depends(get_settings),
) -> RepositoryResponse:
    try:
        ref = validate_github_url(payload.url)
    except InvalidRepositoryURL as exc:
        # 422 because the request was well-formed JSON but the URL value is unacceptable.
        raise HTTPException(status_code=422, detail=str(exc))

    # GitHub and archive errors are turned into HTTP responses by the handlers in main.py.
    result = ingest_repository(ref, github, settings.workspace_dir)
    metadata = result.metadata

    return RepositoryResponse(
        owner=metadata.owner,
        name=metadata.name,
        full_name=metadata.full_name,
        canonical_url=metadata.canonical_url,
        default_branch=metadata.default_branch,
        commit_sha=metadata.commit_sha,
        is_private=metadata.is_private,
        size_kb=metadata.size_kb,
        job_id=result.job_id,
        files_kept=len(result.filtered.files),
        languages=Counter(f.language for f in result.filtered.files),
        skipped=Counter(entry.reason for entry in result.skipped),
        partial=result.is_partial,
        chunk_count=len(result.chunking.chunks),
        files_failed=len(result.chunking.failed),
    )