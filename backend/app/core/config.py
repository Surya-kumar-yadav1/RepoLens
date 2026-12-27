from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# Resolved from this file's location, so defaults do not depend on the start folder.
BACKEND_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    # Values come from environment variables or backend/.env, which is git-ignored.
    model_config = SettingsConfigDict(env_file=BACKEND_DIR / ".env", extra="ignore")

    workspace_dir: Path = BACKEND_DIR / "data" / "workspaces"

    github_token: str | None = None
    github_timeout_seconds: float = 15.0
    max_repo_size_kb: int = 500_000
    max_archive_bytes: int = 100 * 1024 * 1024
    max_download_seconds: float = 120.0

    # SecretStr prints as ******, so the key cannot slip into a log or traceback.
    gemini_api_key: SecretStr | None = None
    # Vectors from different models or sizes cannot be compared. Changing either of these
    # creates a new collection, and repositories must be indexed again.
    embedding_model: str = "gemini-embedding-2"
    embedding_dimensions: int = 768
    embedding_batch_size: int = 50

    # Empty means Qdrant runs inside this process and saves to qdrant_path (no Docker needed).
    # Set QDRANT_URL=http://localhost:6333 to use a Qdrant server instead.
    qdrant_url: str | None = None
    qdrant_path: Path = BACKEND_DIR / "data" / "qdrant"
        # The model that writes answers. Changing it needs no re-indexing.
    llm_model: str = "gemini-3.8-flash"
    # How many chunks to retrieve, and how much code (in characters) to send with a question.
    chat_search_limit: int = 8
    max_context_chars: int = 30_000

@lru_cache
def get_settings() -> Settings:
    return Settings()