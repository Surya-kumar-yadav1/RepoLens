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