import re
import shutil
import stat
import sys
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path

CHUNK_SIZE = 64 * 1024

# Characters Windows does not allow in file names (backslash and control characters included).
# We apply this rule on every OS, so one archive is treated the same way everywhere. RepoLens
# is developed on Windows and will likely run on Linux, and a file we cannot create on one of
# them should not silently exist on the other.
_INVALID_NAME_CHARS = re.compile(r'[<>:"|?*\\\x00-\x1f]')
_RESERVED_NAMES = {"con", "prn", "aux", "nul"}
_RESERVED_NAMES |= {f"com{i}" for i in range(1, 10)}
_RESERVED_NAMES |= {f"lpt{i}" for i in range(1, 10)}
_DRIVE_PREFIX = re.compile(r"^[A-Za-z]:")

# GitHub names the one top-level folder of a download "<owner>-<repo>-<short commit sha>".
# Only a folder that looks like that is treated as a wrapper and removed.
_GITHUB_WRAPPER = re.compile(r"^[^/\\]+-[0-9a-f]{7,40}$")

# Entry flags we refuse to extract. Bit 0: encrypted. Bit 5: "compressed patched data".
# Bit 6: strong encryption. Python cannot read any of them, so we skip the entry instead of
# letting it fail the whole archive.
_UNSUPPORTED_FLAGS = 0x1 | 0x20 | 0x40

# Python's ZipFile bounds per-read decompressed output only for STORED and DEFLATED. Other
# stdlib decompressors (bzip2, lzma, zstd) allocate a whole uncompressed block in RAM before
# enforcing entry file_size, allowing a tiny forged archive to exhaust memory. GitHub archives
# only use STORED and DEFLATED.
_SUPPORTED_COMPRESSION = {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}

# Longest single file or folder name: 255 bytes on Linux (UTF-8), 255 characters on Windows.
MAX_NAME_LENGTH = 255

# A destination folder that leaves less room than this for the paths inside the repository
# could not hold most real projects, so we refuse it up front instead of skipping every file.
MIN_RELATIVE_ROOM = 60

_CORRUPT_ARCHIVE_ERRORS = (
    zipfile.BadZipFile,
    zlib.error,
    EOFError,
    # A file name flagged as UTF-8 whose bytes are not valid UTF-8.
    UnicodeDecodeError,
    # Unsupported zip versions/flags/compression methods and similar.
    NotImplementedError,
    RuntimeError,
)


class ArchiveError(Exception):
    pass


class UnsafeArchive(ArchiveError):
    # The archive tried something only an attacker (or a broken tool) does, such as a path
    # that climbs out of the destination folder. We refuse the whole archive.
    pass


class ArchiveTooLarge(ArchiveError):
    pass


class InvalidArchive(ArchiveError):
    pass


@dataclass(frozen=True)
class ExtractionLimits:
    max_entries: int = 50_000
    # Larger files are skipped, not fatal: a big video in a repo should not block indexing.
    max_file_bytes: int = 25 * 1024 * 1024
    # Everything we would write, added up. This is what stops a zip bomb.
    max_total_bytes: int = 500 * 1024 * 1024
    # Full length of the path we would create. Windows stops working near 260 characters.
    max_path_chars: int = 240


@dataclass(frozen=True)
class SkippedEntry:
    path: str
    reason: str


@dataclass(frozen=True)
class ExtractionResult:
    root: Path
    wrapper_dir: str | None
    files_extracted: int
    bytes_extracted: int
    skipped: tuple[SkippedEntry, ...]


def extract_archive(
    zip_path: Path, dest_dir: Path, limits: ExtractionLimits | None = None
) -> ExtractionResult:
    limits = limits or ExtractionLimits()
    root = Path(dest_dir).resolve()

    # Both of these are programming or configuration errors, not bad archives, so ValueError.
    if _utf16_len(str(root)) + 1 + MIN_RELATIVE_ROOM > limits.max_path_chars:
        raise ValueError("dest_dir is too long to hold repository paths. Use a shorter folder.")

    # Extracting into a folder that already has content could mix old and new files, or
    # overwrite something, so we insist on a fresh or empty destination.
    existed_before = root.exists()
    if existed_before and (not root.is_dir() or any(root.iterdir())):
        raise ValueError("dest_dir must not exist yet, or must be an empty folder.")

    try:
        archive_size = Path(zip_path).stat().st_size
        with zipfile.ZipFile(zip_path) as archive:
            # Phase 1: look at every entry and decide what to do. Nothing is written yet, so a
            # hostile or corrupt archive is refused before it has touched the disk.
            plan, skipped, wrapper = _make_plan(
                archive.infolist(), root, limits, archive_size=archive_size
            )

            # Phase 2: write the files we approved.
            root.mkdir(parents=True, exist_ok=True)
            try:
                bytes_written = _write_files(archive, plan, root, limits)
            except BaseException:
                # Whatever happens, dest_dir ends up as we found it: absent, or empty.
                _undo_extraction(root, existed_before)
                raise
    except _CORRUPT_ARCHIVE_ERRORS as exc:
        raise InvalidArchive("The archive is damaged or uses an unsupported format.") from exc

    return ExtractionResult(
        root=root,
        wrapper_dir=wrapper,
        files_extracted=len(plan),
        bytes_extracted=bytes_written,
        skipped=tuple(skipped),
    )


def _undo_extraction(root: Path, existed_before: bool) -> None:
    if not existed_before:
        shutil.rmtree(root, ignore_errors=True)
        return
    # The caller created this (empty) folder, so it stays, as empty as we found it.
    try:
        for child in root.iterdir():
            if child.is_dir() and not child.is_symlink():
                shutil.rmtree(child, ignore_errors=True)
            else:
                child.unlink(missing_ok=True)
    except OSError:
        pass


# ------------------------------------------------------------------ planning


def _make_plan(
    entries, root: Path, limits: ExtractionLimits, *, archive_size: int | None = None
):
    # Millions of tiny entries can exhaust a disk's file slots long before the byte limits trip.
    if len(entries) > limits.max_entries:
        raise ArchiveTooLarge(
            f"Archive has too many entries ({len(entries)}). The limit is {limits.max_entries}."
        )

    # We always read info.orig_filename, the name exactly as stored in the archive. Python's
    # info.filename is a "cleaned" copy that differs by OS: on Windows it turns "\" into "/",
    # and on every OS it silently cuts the name at a null byte. Those are the very tricks we
    # need to see, and we want the same decision on every OS.
    # This raises UnsafeArchive for any entry that tries to escape, even a skipped-looking one.
    named = [(info, _safe_parts(info.orig_filename)) for info in entries]
    wrapper = _find_wrapper(named)

    accepted = []
    skipped: list[SkippedEntry] = []
    seen: set[tuple[str, ...]] = set()

    for info, parts in named:
        # Folders are created on demand when a file needs them, so folder entries are ignored.
        if _is_dir(info):
            continue
        rel = parts[1:] if wrapper else parts
        if not rel:
            skipped.append(SkippedEntry("", "empty or '.' path component"))
            continue

        label = "/".join(rel)
        reason = _skip_reason(info, rel, label, root, limits)

        # Windows treats "README.md" and "readme.md" as the same file, so we do too, on every OS.
        key = tuple(part.lower() for part in rel)
        if reason is None and key in seen:
            reason = "duplicate path (names that differ only by case collide on Windows)"

        if reason:
            skipped.append(SkippedEntry(label, reason))
            continue
        seen.add(key)
        accepted.append((info, rel))

    # A name cannot be a file and a folder at once ("a" and "a/b.txt"). The folder wins.
    folders = {
        tuple(part.lower() for part in rel[:depth])
        for _, rel in accepted
        for depth in range(1, len(rel))
    }
    plan = []
    for info, rel in accepted:
        if tuple(part.lower() for part in rel) in folders:
            skipped.append(SkippedEntry("/".join(rel), "path is used as both a file and a folder"))
        else:
            plan.append((info, rel))

    # Verify entry offsets and compression methods before writing anything, so malformed ZIP64
    # offsets cannot leak raw ValueError/OSError on seek and unsupported codecs cannot OOM RAM.
    for info, _ in plan:
        if info.compress_type not in _SUPPORTED_COMPRESSION:
            raise InvalidArchive("The archive is damaged or uses an unsupported format.")
        if (
            info.header_offset < 0
            or info.header_offset > sys.maxsize
            or (archive_size is not None and info.header_offset >= archive_size)
        ):
            raise InvalidArchive("The archive is damaged or uses an unsupported format.")

    # Cheap early rejection based on what the archive claims. The real protection is the byte
    # counter while writing, because these numbers come from the (untrusted) archive.
    declared_total = sum(info.file_size for info, _ in plan)
    if declared_total > limits.max_total_bytes:
        raise ArchiveTooLarge(
            f"Archive would expand to {declared_total // (1024 * 1024)} MB. "
            f"The limit is {limits.max_total_bytes // (1024 * 1024)} MB."
        )

    return plan, skipped, wrapper


def _is_dir(info) -> bool:
    # Not info.is_dir(): that looks at the cleaned name, and on Windows "dir\" becomes "dir/".
    return info.orig_filename.endswith("/")


def _safe_parts(name: str) -> tuple[str, ...]:
    # Checks the dangerous things and raises. Anything merely odd is handled by _skip_reason.
    # Python cuts file names at a null byte, but other programs may not, so a name containing
    # one is a deliberate trick and the archive is refused.
    if "\x00" in name:
        raise UnsafeArchive(f"Archive contains an invalid path: {name!r}")

    # Some Windows tools write "\" as the separator. We look at both kinds before deciding.
    normalized = name.replace("\\", "/")
    if normalized.startswith("/") or _DRIVE_PREFIX.match(normalized):
        raise UnsafeArchive(f"Archive contains an absolute path: {name!r}")
    if ".." in normalized.split("/"):
        raise UnsafeArchive(f"Archive contains a path that leaves its folder: {name!r}")

    trimmed = name[:-1] if name.endswith("/") else name
    return tuple(trimmed.split("/")) if trimmed else ()


def _find_wrapper(named) -> str | None:
    # GitHub puts everything inside one folder named like "owner-repo-<sha>". Removing it makes
    # paths look like the repository ("src/app.py"), not like the download. We only strip a
    # folder that looks like that, so an archive whose files simply live in "src/" keeps it.
    first_parts = set()
    has_top_level_file = False
    for info, parts in named:
        if not parts:
            continue
        first_parts.add(parts[0])
        if len(parts) == 1 and not _is_dir(info):
            has_top_level_file = True
    if len(first_parts) == 1 and not has_top_level_file:
        candidate = next(iter(first_parts))
        if _GITHUB_WRAPPER.match(candidate):
            return candidate
    return None


def _skip_reason(info, rel, label: str, root: Path, limits: ExtractionLimits) -> str | None:
    if info.flag_bits & _UNSUPPORTED_FLAGS:
        return "encrypted or specially packed entry"

    special = _special_file_reason(info)
    if special:
        return special

    unportable = _unportable_reason(rel)
    if unportable:
        return unportable

    # Measured in UTF-16 units, which is what Windows counts (an emoji is two of them).
    if _utf16_len(str(root)) + 1 + _utf16_len(label) > limits.max_path_chars:
        return "path too long for Windows"

    if info.file_size > limits.max_file_bytes:
        return "file too large"

    return None


def _special_file_reason(info) -> str | None:
    # Unix file type lives in the top 16 bits of external_attr. It is only meaningful for
    # archives made on Unix (create_system 3) or macOS (19). We never create links or special
    # files, we only write plain files, so a symlink in the archive cannot be used to write
    # outside the folder later. Skipping them also keeps link text out of the index.
    if info.create_system not in (3, 19):
        return None
    kind = stat.S_IFMT(info.external_attr >> 16)
    if kind in (0, stat.S_IFREG):
        return None
    if kind == stat.S_IFLNK:
        return "symlink"
    return "special file (not a regular file)"


def _unportable_reason(parts) -> str | None:
    for part in parts:
        if part in ("", "."):
            return "empty or '.' path component"
        if _INVALID_NAME_CHARS.search(part):
            return "name has characters Windows does not allow"
        if part.endswith((" ", ".")):
            return "name ends with a space or a dot"
        if part.split(".")[0].lower() in _RESERVED_NAMES:
            return "reserved Windows device name"
        if _utf8_len(part) > MAX_NAME_LENGTH or _utf16_len(part) > MAX_NAME_LENGTH:
            return "file or folder name too long"
    return None


def _utf8_len(text: str) -> int:
    return len(text.encode("utf-8", "surrogatepass"))


def _utf16_len(text: str) -> int:
    return len(text.encode("utf-16-le", "surrogatepass")) // 2


# ------------------------------------------------------------------- writing


def _write_files(archive: zipfile.ZipFile, plan, root: Path, limits: ExtractionLimits) -> int:
    total = 0
    for info, rel in plan:
        target = root.joinpath(*rel)

        # Last line of defense. The checks above already rule out "..", absolute paths and
        # drive letters, but this costs almost nothing and would catch a mistake in them.
        if not target.resolve().is_relative_to(root):
            raise UnsafeArchive(f"Entry would be written outside the folder: {info.orig_filename!r}")

        target.parent.mkdir(parents=True, exist_ok=True)

        written = 0
        # "xb" creates the file and fails if it already exists, so nothing is ever overwritten.
        # We also never copy permission bits: files come out as plain, non-executable files.
        with archive.open(info) as source, target.open("xb") as out:
            while chunk := source.read(CHUNK_SIZE):
                written += len(chunk)
                total += len(chunk)
                # Counted as we write, not trusted from the header. Zip bombs lie about sizes.
                if written > limits.max_file_bytes or total > limits.max_total_bytes:
                    raise ArchiveTooLarge("Archive expands to more data than allowed.")
                out.write(chunk)
    return total