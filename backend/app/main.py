from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.api.routes import chat, repositories, search
from app.services.github.client import GitHubError, GitHubRateLimited
from app.services.ingestion.archive import ArchiveError, ArchiveTooLarge
from app.services.ingestion.embedder import EmbeddingError
from app.services.ingestion.indexer import IndexingError
from app.services.rag.llm import LLMError
from app.services.retrieval.vector_store import VectorStoreError
from app.api.routes import chat, repositories, search
from app.services.rag.llm import LLMError

app = FastAPI(
    title="RepoLens API",
    description="AI-powered GitHub codebase assistant",
    version="0.1.0",
)

app.include_router(repositories.router)
app.include_router(search.router)
app.include_router(chat.router)
app.include_router(chat.router)

@app.exception_handler(GitHubError)
def handle_github_error(request: Request, exc: GitHubError) -> JSONResponse:
    # Same {"detail": "<message>"} shape as the URL validation errors.
    headers = {}
    if isinstance(exc, GitHubRateLimited) and exc.retry_after is not None:
        headers["Retry-After"] = str(exc.retry_after)
    return JSONResponse(status_code=exc.http_status, content={"detail": str(exc)}, headers=headers)


@app.exception_handler(ArchiveError)
def handle_archive_error(request: Request, exc: ArchiveError) -> JSONResponse:
    # The server is fine; it is this repository's contents that we will not process.
    status = 413 if isinstance(exc, ArchiveTooLarge) else 422
    return JSONResponse(status_code=status, content={"detail": str(exc)})


@app.exception_handler(EmbeddingError)
@app.exception_handler(IndexingError)
@app.exception_handler(VectorStoreError)
@app.exception_handler(LLMError)
def handle_search_error(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(status_code=exc.http_status, content={"detail": str(exc)})


@app.get("/health")
def health_check() -> dict[str, str]:
    return {"status": "ok"}