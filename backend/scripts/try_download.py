import sys
import tempfile
from pathlib import Path

from app.core.config import get_settings
from app.services.github.client import GitHubClient, GitHubError
from app.services.ingestion.url_validator import InvalidRepositoryURL, validate_github_url


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: python -m scripts.try_download https://github.com/owner/repo")
        return 2

    settings = get_settings()

    try:
        ref = validate_github_url(sys.argv[1])
        with GitHubClient(settings) as github:
            meta = github.get_repository_metadata(ref)
            print(f"{meta.full_name} @ {meta.default_branch} -> {meta.commit_sha} ({meta.size_kb} KB)")

            # A fresh folder per run under the configured workspace, so downloads never mix.
            settings.workspace_dir.mkdir(parents=True, exist_ok=True)
            dest = Path(tempfile.mkdtemp(prefix=f"{meta.name}-", dir=settings.workspace_dir))
            archive = github.download_archive(ref, meta.commit_sha, dest)
            print(f"Saved {archive.size_bytes} bytes to {archive.path}")
    except (InvalidRepositoryURL, GitHubError) as exc:
        print(f"Error: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())