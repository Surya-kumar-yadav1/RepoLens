from fastapi import APIRouter, HTTPException

from app.schemas.repository import RepositoryCreateRequest, RepositoryRefResponse
from app.services.ingestion.url_validator import InvalidRepositoryURL, validate_github_url

router = APIRouter(prefix="/api/repositories", tags=["repositories"])


@router.post("", response_model=RepositoryRefResponse)
def add_repository(payload: RepositoryCreateRequest) -> RepositoryRefResponse:
    try:
        ref = validate_github_url(payload.url)
    except InvalidRepositoryURL as exc:
        # 422 because the request was well-formed JSON but the URL value is unacceptable.
        # The validator's messages are written for users, so it is safe to return them.
        raise HTTPException(status_code=422, detail=str(exc))

    # We return the rebuilt canonical URL, never the raw input, so the frontend and
    # later pipeline stages only ever see the validated version.
    return RepositoryRefResponse(
        owner=ref.owner,
        name=ref.name,
        full_name=ref.full_name,
        canonical_url=ref.canonical_url,
    )