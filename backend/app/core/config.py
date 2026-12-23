from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# Resolved from this file's location (backend/app/core/config.py), so the default does not
# depend on which folder the server or a script happens to be started from.
BACKEND_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    # Values come from environment variables (GITHUB_TOKEN, MAX_ARCHIVE_BYTES, ...) or from a
    # local .env file in the backend folder. .env is git-ignored, so secrets stay out of the repo.
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Where downloaded zips (and later the extracted files) live while a repository is being
    # processed. Each job gets its own subfolder here. To move it, set WORKSPACE_DIR in .env,
    # for example WORKSPACE_DIR=D:\repolens-data
    workspace_dir: Path = BACKEND_DIR / "data" / "workspaces"

    # Optional. Without it GitHub allows about 60 API requests per hour per IP; with it, 5000.
    github_token: str | None = None
    github_timeout_seconds: float = 15.0

    # Metadata pre-check. GitHub reports repo size in KB and it includes git history,
    # so this is only an early, cheap rejection. The streaming byte cap below is the real limit.
    max_repo_size_kb: int = 500_000

    # Hard limits enforced while streaming the archive to disk.
    max_archive_bytes: int = 100 * 1024 * 1024
    max_download_seconds: float = 120.0


@lru_cache
def get_settings() -> Settings:
    return Settings()