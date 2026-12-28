import errno
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path

# Everything this module keeps gets parsed, embedded and shown to Gemini. So it works as an
# allowlist: a file is kept only if we know its type and nothing about it looks wrong.

# Dependencies, build output and caches. They are not the project's own code, and they are
# usually far bigger than it. We never walk into them.
_EXCLUDED_DIRS = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    "dist",
    "build",
    "coverage",
    ".next",
    ".cache",
    "vendor",
}

_LANGUAGES = {
    ".py": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".java": "java",
    ".c": "c",
    ".h": "c",
    ".cpp": "cpp",
    ".cc": "cpp",
    ".cxx": "cpp",
    ".hpp": "cpp",
    ".hh": "cpp",
    ".hxx": "cpp",
    ".go": "go",
    ".sql": "sql",
    ".md": "markdown",
    ".mdx": "markdown",
}

# Most JSON in a repository is data or tool output. Only these describe how the project is built.
# appsettings.json and friends are left out on purpose: they often hold passwords.
_KEPT_JSON = {
    "package.json",
    "jsconfig.json",
    "composer.json",
    "angular.json",
    "nest-cli.json",
    "vercel.json",
}
_TSCONFIG = re.compile(r"^tsconfig(\.[\w-]+)?\.json$")

# Files that hold credentials by convention. All names are compared in lower case.
_SECRET_NAMES = {
    ".env",
    ".npmrc",
    ".pypirc",
    ".netrc",
    "id_rsa",
    "id_dsa",
    "id_ecdsa",
    "id_ed25519",
    "credentials.json",
    "secrets.json",
}
_SECRET_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".keystore", ".jks")
_SERVICE_ACCOUNT = re.compile(r"^service[-_]?account.*\.json$")

# A file with an innocent name can still have a key pasted into it. These patterns are narrow
# on purpose, so ordinary code is not thrown away. This is a safety net, not a secret scanner:
# it will not notice a plain database password.
_SECRET_CONTENT = (
    # A private key header followed by optional armor headers (e.g. "Proc-Type: 4,ENCRYPTED",
    # "Version: GnuPG") and key material (also the "\n" escaped form used in JSON).
    re.compile(
        r"-----BEGIN (?:[A-Z]+ )*PRIVATE KEY(?: BLOCK)?-----"
        r"(?:(?:\\[rn]|\r?\n)+[A-Za-z][A-Za-z0-9-]*:[^\r\n\\]{0,200}){0,10}"
        r"(?:\\[rn]|\s)+[A-Za-z0-9+/]{30,}"
    ),
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),  # AWS access key id
    re.compile(r"\bAIza[0-9A-Za-z_\-]{35}"),  # Google API key
    re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{40,})"),  # GitHub
)

# Written by package managers. Huge, and they say nothing about how the code works.
_LOCK_FILES = {
    "package-lock.json",
    "npm-shrinkwrap.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "poetry.lock",
    "pipfile.lock",
    "cargo.lock",
    "go.sum",
    "composer.lock",
    "gemfile.lock",
}

_GENERATED_NAME = re.compile(r"(\.min\.[a-z]+|\.bundle\.js|_pb2\.py|_pb2_grpc\.py|\.pb\.go)$")
# Tools put these near the top of files they write. Case-sensitive, so that an ordinary
# comment such as "do not edit this by hand" does not count.
_GENERATED_MARKERS = ("@generated", "DO NOT EDIT")
_MARKER_LINES = 5
# Minified code is a few enormous lines. People do not write files that average this.
_MAX_AVERAGE_LINE = 500
# Control bytes (excluding \t, \n, \f, \r) almost never appear in source code, but commonly
# appear in binary data that happens to lack zero bytes.
_BINARY_CONTROL = re.compile(r"[\x00-\x08\x0b\x0e-\x1f\x7f]")
# \x1a (DOS end-of-file) and \x1b (colour codes) do appear in real source, so they are not listed.
_BINARY_CONTROL = re.compile(r"[\x00-\x08\x0b\x0e-\x19\x1c-\x1f\x7f]")

@dataclass(frozen=True)
class FilterLimits:
    # Hand-written source files this big are very rare. They are usually data or generated.
    max_file_bytes: int = 512 * 1024
    # Caps across the kept output so a huge repo of tiny files cannot blow up indexing cost.
    max_files: int = 10_000
    max_total_bytes: int = 100 * 1024 * 1024


@dataclass(frozen=True)
class SourceFile:
    path: str  # relative to the repository root, always with "/"
    language: str
    size_bytes: int
    # How to decode the file. Later steps must use this instead of assuming UTF-8.
    encoding: str


@dataclass(frozen=True)
class SkippedPath:
    path: str  # folders end with "/"
    reason: str


@dataclass(frozen=True)
class FilterResult:
    root: Path
    files: tuple[SourceFile, ...]
    skipped: tuple[SkippedPath, ...]


def filter_files(root: Path, limits: FilterLimits | None = None) -> FilterResult:
    limits = limits or FilterLimits()
    root = Path(root)
    # os.walk says nothing about a folder that does not exist, which would look like an empty
    # repository. That is a bug in the caller, so say so.
    if not root.is_dir():
        raise ValueError("root must be an existing folder.")

    files: list[SourceFile] = []
    skipped: list[SkippedPath] = []
    total_bytes = 0

    # onerror: by default os.walk silently drops folders it cannot read.
    for current, dir_names, file_names in os.walk(root, onerror=_raise, followlinks=False):
        folder = Path(current)

        # Editing dir_names in place is how os.walk is told what not to descend into.
        # Sorting makes the result the same on every run and every OS.
        walk_into = []
        for name in sorted(dir_names):
            child = folder / name
            label = child.relative_to(root).as_posix() + "/"
            if child.is_symlink():
                skipped.append(SkippedPath(label, "symlink"))
            elif _is_junction(child):
                # Python's os.walk(followlinks=False) still descends into Windows junctions.
                skipped.append(SkippedPath(label, "junction"))
            elif name.lower() in _EXCLUDED_DIRS:
                skipped.append(SkippedPath(label, "excluded folder"))
            else:
                walk_into.append(name)
        dir_names[:] = walk_into

        for name in sorted(file_names):
            path = folder / name
            label = path.relative_to(root).as_posix()
            kept, reason = _inspect(path, label, limits)
            if kept is None:
                skipped.append(SkippedPath(label, reason))
            elif len(files) >= limits.max_files:
                skipped.append(SkippedPath(label, "too many files"))
            elif total_bytes + kept.size_bytes > limits.max_total_bytes:
                skipped.append(SkippedPath(label, "total size limit reached"))
            else:
                files.append(kept)
                total_bytes += kept.size_bytes

    return FilterResult(root=root, files=tuple(files), skipped=tuple(skipped))


def _raise(error: OSError) -> None:
    raise error


def _is_junction(path: Path) -> bool:
    return hasattr(path, "is_junction") and path.is_junction()


def _inspect(path: Path, label: str, limits: FilterLimits) -> tuple[SourceFile | None, str]:
    # lstat does not follow symlinks or open the file, so a secret is never opened.
    st = path.lstat()
    if stat.S_ISLNK(st.st_mode):
        return None, "symlink"
    if not stat.S_ISREG(st.st_mode):
        return None, "special file"

    name = path.name.lower()
    if _is_secret_name(name):
        return None, "secret file"
    if name in _LOCK_FILES:
        return None, "lock file"
    if _GENERATED_NAME.search(name):
        return None, "minified or generated"

    language = _language_for(name)
    if language is None:
        return None, "unsupported file type"

    if st.st_size == 0:
        return None, "empty file"
    if st.st_size > limits.max_file_bytes:
        return None, "file too large"

    try:
        data = _read_bounded(path, limits.max_file_bytes)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            return None, "symlink"
        raise
    if data is None:
        return None, "file too large"
    if not data:
        return None, "empty file"

    decoded = _decode(data)
    if decoded is None:
        return None, "binary or unreadable text"
    text, encoding = decoded

    if any(pattern.search(text) for pattern in _SECRET_CONTENT):
        return None, "looks like it contains a secret"

    # Markdown is prose, where one long line per paragraph is normal.
    # Whitelisted JSON files describe project configuration and are often compacted onto
    # one long line. Do not treat those configs as generated code based on line length.
    if language not in {"markdown", "json"} and _looks_generated(text):
        return None, "minified or generated"

    return SourceFile(path=label, language=language, size_bytes=len(data), encoding=encoding), ""

def read_source_text(path: Path, max_bytes: int) -> str | None:
    # Decodes a file the same way the filter did, with the same line endings the chunker
    # saw, so that cited line numbers still match.
    data = _read_bounded(path, max_bytes)
    decoded = None if data is None else _decode(data)
    if decoded is None:
        return None
    return decoded[0].replace("\r\n", "\n").replace("\r", "\n")

def _read_bounded(path: Path, max_bytes: int) -> bytes | None:
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    with os.fdopen(fd, "rb") as handle:
        data = handle.read(max_bytes + 1)
    return None if len(data) > max_bytes else data


def _is_secret_name(name: str) -> bool:
    return (
        name in _SECRET_NAMES
        or name.startswith(".env.")
        or name.endswith(_SECRET_SUFFIXES)
        or bool(_SERVICE_ACCOUNT.match(name))
    )


def _language_for(name: str) -> str | None:
    if name.endswith(".json"):
        return "json" if name in _KEPT_JSON or _TSCONFIG.match(name) else None
    return _LANGUAGES.get(os.path.splitext(name)[1])


def _decode(data: bytes) -> tuple[str, str] | None:
    # Check UTF-32 BOMs before UTF-16: UTF-32 LE (FF FE 00 00) starts with the UTF-16 LE BOM.
    # Reject NUL and binary control characters after decoding so binary data starting with a
    # BOM cannot slip through or break secret regexes.
    if data.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
        return _decode_bom(data, "utf-32")
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return _decode_bom(data, "utf-16")

    # Text files do not contain zero bytes. Compiled or binary files almost always do.
    if b"\x00" in data:
        return None

    if data.startswith(b"\xef\xbb\xbf"):
        return _decode_bom(data, "utf-8-sig")

    # cp1252 is the usual encoding of older Windows source files. It maps 251 of 256 byte values,
    # so we also reject C0/DEL control bytes to avoid accepting non-NUL binary data.
    for encoding in ("utf-8", "cp1252"):
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            continue
        if _BINARY_CONTROL.search(text):
            return None
        return text, encoding
    return None


def _decode_bom(data: bytes, encoding: str) -> tuple[str, str] | None:
    try:
        text = data.decode(encoding)
    except UnicodeDecodeError:
        return None
    if _BINARY_CONTROL.search(text):
        return None
    return text, encoding


def _looks_generated(text: str) -> bool:
    lines = text.splitlines() or [""]
    header = "\n".join(lines[:_MARKER_LINES])
    if any(marker in header for marker in _GENERATED_MARKERS):
        return True
    return len(text) / len(lines) > _MAX_AVERAGE_LINE
