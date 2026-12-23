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