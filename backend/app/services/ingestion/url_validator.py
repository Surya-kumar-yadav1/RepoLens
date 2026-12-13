import re
from dataclasses import dataclass
from urllib.parse import urlparse

ALLOWED_HOSTS = {"github.com", "www.github.com"}
MAX_URL_LENGTH = 200

# GitHub usernames: 1-39 chars, alphanumeric or single hyphens, cannot start or end with a hyphen.
OWNER_PATTERN = re.compile(r"^(?!-)(?!.*--)[A-Za-z0-9-]{1,39}(?<!-)$")

# Repo names allow dots, underscores and hyphens, up to 100 chars.
REPO_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,100}$")


class InvalidRepositoryURL(ValueError):
    pass


@dataclass(frozen=True)
class GitHubRepoRef:
    owner: str
    name: str

    @property
    def full_name(self) -> str:
        return f"{self.owner}/{self.name}"

    @property
    def canonical_url(self) -> str:
        # We rebuild the URL from validated parts instead of echoing user input,
        # so nothing the user typed can leak into a later server-side request.
        return f"https://github.com/{self.owner}/{self.name}"


def validate_github_url(raw_url: str) -> GitHubRepoRef:
    if not isinstance(raw_url, str):
        raise InvalidRepositoryURL("URL must be a string.")

    url = raw_url.strip()

    if not url:
        raise InvalidRepositoryURL("URL is empty.")

    if len(url) > MAX_URL_LENGTH:
        raise InvalidRepositoryURL("URL is too long.")

    # Control characters, spaces and backslashes are used in parser-confusion tricks
    # (e.g. "https://github.com\@evil.com"), so we refuse them outright.
    if any(ch.isspace() or ord(ch) < 32 or ch == "\\" for ch in url):
        raise InvalidRepositoryURL("URL contains illegal characters.")

    try:
        parsed = urlparse(url)
        port = parsed.port
    except ValueError:
        raise InvalidRepositoryURL("URL is malformed.")

    if parsed.scheme != "https":
        raise InvalidRepositoryURL("Only https URLs are allowed.")

    # hostname is lowercased and stripped of userinfo/port by urlparse, so we compare
    # against it, not against netloc. This blocks "https://github.com@evil.com/x/y".
    if parsed.hostname not in ALLOWED_HOSTS:
        raise InvalidRepositoryURL("Only github.com repositories are allowed.")

    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise InvalidRepositoryURL("Credentials in the URL are not allowed.")

    if port is not None:
        raise InvalidRepositoryURL("Custom ports are not allowed.")

    if parsed.query or parsed.fragment or parsed.params:
        raise InvalidRepositoryURL("Query strings and fragments are not allowed.")

    path = parsed.path
    if path.endswith("/"):
        path = path[:-1]

    parts = path.split("/")
    # A valid path looks like "/owner/repo", which splits into ["", "owner", "repo"].
    if len(parts) != 3 or parts[0] != "":
        raise InvalidRepositoryURL(
            "URL must look like https://github.com/<owner>/<repo>."
        )

    owner, repo = parts[1], parts[2]

    if repo.endswith(".git"):
        repo = repo[: -len(".git")]

    if not OWNER_PATTERN.fullmatch(owner):
        raise InvalidRepositoryURL("Invalid repository owner.")

    # "." and ".." would be path traversal if a name ever reached the filesystem.
    if repo in {".", ".."} or not REPO_PATTERN.fullmatch(repo):
        raise InvalidRepositoryURL("Invalid repository name.")

    return GitHubRepoRef(owner=owner, name=repo)