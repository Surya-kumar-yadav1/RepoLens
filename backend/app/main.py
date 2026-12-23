from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.api.routes import repositories
from app.services.github.client import GitHubError, GitHubRateLimited

app = FastAPI(
    title="RepoLens API",
    description="AI-powered GitHub codebase assistant",
    version="0.1.0",
)

app.include_router(repositories.router)


@app.exception_handler(GitHubError)
def handle_github_error(request: Request, exc: GitHubError) -> JSONResponse:
    # Same {"detail": "<message>"} shape as the URL validation errors.
    headers = {}
    if isinstance(exc, GitHubRateLimited) and exc.retry_after is not None:
        headers["Retry-After"] = str(exc.retry_after)
    return JSONResponse(status_code=exc.http_status, content={"detail": str(exc)}, headers=headers)


@app.get("/health")
def health_check() -> dict[str, str]:
    return {"status": "ok"}