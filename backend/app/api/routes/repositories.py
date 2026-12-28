from collections import Counter
from dataclasses import asdict

from fastapi import APIRouter, Depends, HTTPException, Query

from app.core.config import Settings, get_settings
from app.core.dependencies import get_github_client
from app.schemas.repository import (
    FileContentResponse,
    RepositoryCreateRequest,
    RepositoryListResponse,
    RepositoryResponse,
    RepositorySummary,
)
from app.services.github.client import GitHubClient
from app.services.ingestion.indexer import job_folder
from app.services.ingestion.library import SourceFileNotFound, list_jobs, read_job_file
from app.services.ingestion.pipeline import ingest_repository
from app.services.ingestion.url_validator import InvalidRepositoryURL, validate_github_url
from app.services.retrieval.vector_store import collection_name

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


@router.get("", response_model=RepositoryListResponse)
def list_repositories(settings: Settings = Depends(get_settings)) -> RepositoryListResponse:
    collection = collection_name(settings.embedding_model, settings.embedding_dimensions)
    jobs = list_jobs(settings.workspace_dir, collection)
    return RepositoryListResponse(repositories=[RepositorySummary(**asdict(j)) for j in jobs])


# The path is a query parameter, so slashes inside it need no special routing.
@router.get("/{job_id}/files", response_model=FileContentResponse)
def get_file(
    job_id: str,
    path: str = Query(..., min_length=1, max_length=1000),
    settings: Settings = Depends(get_settings),
) -> FileContentResponse:
    try:
        file = read_job_file(job_folder(settings.workspace_dir, job_id), path)
    except SourceFileNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return FileContentResponse(**asdict(file))