from fastapi import FastAPI

from app.api.routes import repositories

app = FastAPI(
    title="RepoLens API",
    description="AI-powered GitHub codebase assistant",
    version="0.1.0",
)

app.include_router(repositories.router)


@app.get("/health")
def health_check() -> dict[str, str]:
    return {"status": "ok"}