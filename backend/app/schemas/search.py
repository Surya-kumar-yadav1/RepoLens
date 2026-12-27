from pydantic import BaseModel, Field


class IndexResponse(BaseModel):
    job_id: str
    repository: str
    commit_sha: str
    embedding_model: str
    dimensions: int
    chunk_count: int
    embedded: int
    reused: int


class SearchRequest(BaseModel):
    # The pattern rejects a query that is only spaces, which would waste an API call.
    query: str = Field(..., min_length=1, max_length=2000, pattern=r"\S")
    limit: int = Field(8, ge=1, le=30)


class SearchResult(BaseModel):
    score: float
    file_path: str
    symbol_name: str | None
    symbol_type: str
    parent: str | None
    start_line: int
    end_line: int
    part: int
    total_parts: int
    content: str


class SearchResponse(BaseModel):
    results: list[SearchResult]