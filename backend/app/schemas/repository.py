from datetime import datetime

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
    # Names the folder under the workspace that holds this repository's files.
    job_id: str
    files_kept: int
    languages: dict[str, int]
    # How many paths were left out, by reason. A skipped folder counts once.
    skipped: dict[str, int]
    # True when a size or path limit left files out, so answers may miss parts of the code.
    partial: bool
    chunk_count: int
    # Files that could not be chunked at all.
    files_failed: int


class RepositorySummary(BaseModel):
    job_id: str
    repository: str
    commit_sha: str
    file_count: int
    chunk_count: int
    # False: indexing never finished, or the embedding settings changed since.
    indexed: bool
    added_at: datetime


class RepositoryListResponse(BaseModel):
    repositories: list[RepositorySummary]


class FileContentResponse(BaseModel):
    file_path: str
    language: str
    content: str