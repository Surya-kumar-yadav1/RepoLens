from collections.abc import Iterator

from app.core.config import get_settings
from app.services.github.client import GitHubClient


def get_github_client() -> Iterator[GitHubClient]:
    client = GitHubClient(get_settings())
    try:
        yield client
    finally:
        # Closing releases the HTTP connection pool once the request is finished.
        client.close()