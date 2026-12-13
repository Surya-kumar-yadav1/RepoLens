from pydantic import BaseModel, Field


class RepositoryCreateRequest(BaseModel):
    # max_length is a cheap first guard; the validator enforces the real rules.
    url: str = Field(..., examples=["https://github.com/facebook/react"])


class RepositoryRefResponse(BaseModel):
    owner: str
    name: str
    full_name: str
    canonical_url: str