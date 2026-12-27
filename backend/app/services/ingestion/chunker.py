import hashlib
import json
import logging
import re
from collections import Counter
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from app.services.ingestion import parser
from app.services.ingestion.file_filter import FilterResult

logger = logging.getLogger(__name__)

# A chunk is the unit that gets embedded, searched and cited. The one rule that everything
# here keeps: a chunk's content is exactly lines start_line to end_line of the file, so an
# answer can always point at real code.

_HEADING = re.compile(r"^ {0,3}(#{1,6})\s+(.*?)(?:\s+#+)?\s*$")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
# Pieces without a single letter or digit (a lone "}" for example) are only noise in search.
_HAS_WORD = re.compile(r"\w")
# Enough to describe a class without letting one huge class bloat its chunk.
_MAX_MEMBERS = 100


@dataclass(frozen=True)
class ChunkLimits:
    # Gemini's embedding model reads roughly 2,000 tokens, and a token is a few characters.
    # This leaves room to add the file path and symbol name in front later.
    max_chars: int = 5_000
    max_chunks: int = 20_000

    def __post_init__(self) -> None:
        if self.max_chars < 1:
            raise ValueError("max_chars must be at least 1.")
        if self.max_chunks < 1:
            raise ValueError("max_chunks must be at least 1.")


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    file_path: str
    language: str
    symbol_name: str | None
    symbol_type: str  # a symbol type from parser.py, or "module", "section" or "block"
    parent: str | None  # the class of a method, or the outer headings of a Markdown section
    start_line: int  # counted from 1, both ends included
    end_line: int
    # A large symbol is cut into several parts. total_parts above 1 means this is not all of it.
    part: int
    total_parts: int
    members: tuple[str, ...]  # for a class: the names of its methods
    content: str


@dataclass(frozen=True)
class ChunkResult:
    chunks: tuple[Chunk, ...]
    parse_errors: tuple[str, ...]  # files Tree-sitter only partly understood; still chunked
    failed: tuple[str, ...]  # files that produced no chunks because something went wrong
    truncated: bool  # True when max_chunks left at least one file out


@dataclass(frozen=True)
class _Segment:
    start_row: int
    end_row: int
    name: str | None
    type: str
    parent: str | None = None
    members: tuple[str, ...] = ()


def chunk_repository(filtered: FilterResult, limits: ChunkLimits | None = None) -> ChunkResult:
    limits = limits or ChunkLimits()
    chunks: list[Chunk] = []
    parse_errors: list[str] = []
    failed: list[str] = []
    truncated = False

    # Only the filtered list is read. The folder also holds files we rejected, such as secrets.
    for source in filtered.files:
        try:
            text = (filtered.root / source.path).read_text(encoding=source.encoding)
            file_chunks, had_error = chunk_file(text, source.path, source.language, limits)
        except Exception:
            # One strange file must not fail the whole repository.
            logger.warning("Could not chunk %s", source.path, exc_info=True)
            failed.append(source.path)
            continue

        if len(chunks) + len(file_chunks) > limits.max_chunks:
            # Leave this file out, but smaller files after it may still fit.
            truncated = True
            continue
        chunks.extend(file_chunks)
        if had_error:
            parse_errors.append(source.path)

    return ChunkResult(tuple(chunks), tuple(parse_errors), tuple(failed), truncated)


def chunk_file(
    text: str, path: str, language: str, limits: ChunkLimits | None = None
) -> tuple[list[Chunk], bool]:
    limits = limits or ChunkLimits()
    # split("\n"), not splitlines(): splitlines also breaks on form feeds and other rare
    # characters, which would shift every line number after them.
    lines = text.split("\n")
    had_error = False
    parsed = None

    grammar = parser.grammar_for(path, language)
    if grammar is not None:
        try:
            parsed = parser.parse(text.encode("utf-8"), grammar)
            had_error = parsed.has_error
        except Exception:
            # Fall back to plain line-based pieces, so the file is still searchable.
            logger.warning("Could not parse %s", path, exc_info=True)
            had_error = True

    if language == "markdown":
        segments = _markdown_segments(lines)
        breaks = _rows_after(lines, lambda line: not line.strip())
    elif parsed is not None:
        segments = _symbol_segments(lines, parsed)
        breaks = parsed.break_rows
    else:
        # No parser for this language yet. SQL is cut between statements, others at blank lines.
        segments = [_Segment(0, len(lines) - 1, None, "block")]
        if language == "sql":
            breaks = _rows_after(lines, lambda line: line.rstrip().endswith(";"))
        else:
            breaks = _rows_after(lines, lambda line: not line.strip())

    chunks: list[Chunk] = []
    for segment in segments:
        chunks.extend(_build_chunks(lines, segment, breaks, path, language, limits.max_chars))
    return _with_ids(chunks), had_error


def write_chunks(
    path: Path, chunks: tuple[Chunk, ...], *, repository: str, commit_sha: str
) -> None:
    # One JSON object per line, so the next stage can read them one at a time.
    with Path(path).open("w", encoding="utf-8", newline="\n") as out:
        for chunk in chunks:
            record = {"repository": repository, "commit_sha": commit_sha, **asdict(chunk)}
            out.write(json.dumps(record, ensure_ascii=False) + "\n")


def _symbol_segments(lines: list[str], parsed: parser.ParsedFile) -> list[_Segment]:
    # Give every line to the innermost symbol that covers it. Classes come before their
    # methods, so methods overwrite them, and the class keeps its header and fields. Lines no
    # symbol claims (imports, constants, setup code) become "module" pieces. Nothing is lost
    # and nothing appears twice.
    owner: list[int | None] = [None] * len(lines)
    for index, symbol in enumerate(parsed.symbols):
        for row in range(symbol.start_row, min(symbol.end_row + 1, len(lines))):
            owner[row] = index

    listed: set[int] = set()  # classes whose members are already attached
    segments = []
    start = 0
    for row in range(1, len(lines) + 1):
        if row < len(lines) and owner[row] == owner[start]:
            continue
        if owner[start] is None:
            segments.append(_Segment(start, row - 1, None, "module"))
        else:
            s = parsed.symbols[owner[start]]
            # A class split around its methods carries the list on its first piece only.
            members = () if owner[start] in listed else s.members[:_MAX_MEMBERS]
            listed.add(owner[start])
            segments.append(_Segment(start, row - 1, s.name, s.type, s.parent, members))
        start = row
    return segments


def _markdown_segments(lines: list[str]) -> list[_Segment]:
    segments: list[_Segment] = []
    headings: list[tuple[int, str]] = []  # (level, title) of the sections we are inside
    start, name, parent, fence = 0, None, None, None

    for row, line in enumerate(lines):
        marker = _FENCE.match(line)
        if marker:
            if fence is None:
                fence = marker.group(1)
            # Only the same character, at least as long, closes a fence.
            elif marker.group(1).startswith(fence):
                fence = None
            continue
        # A "# comment" inside a code block is not a heading.
        heading = None if fence else _HEADING.match(line)
        if not heading:
            continue
        if row > start:
            segments.append(_Segment(start, row - 1, name, "section", parent))
        level = len(heading.group(1))
        headings = [h for h in headings if h[0] < level]
        parent = " > ".join(title for _, title in headings) or None
        start, name = row, heading.group(2)
        headings.append((level, name))

    segments.append(_Segment(start, len(lines) - 1, name, "section", parent))
    return segments


def _rows_after(lines: list[str], ends_a_unit) -> frozenset[int]:
    return frozenset(row + 1 for row, line in enumerate(lines) if ends_a_unit(line))


def _build_chunks(
    lines: list[str],
    segment: _Segment,
    breaks: frozenset[int],
    path: str,
    language: str,
    max_chars: int,
) -> list[Chunk]:
    start, end = segment.start_row, segment.end_row
    # Trim blank lines at both ends, so the line numbers point at real content.
    while start <= end and not lines[start].strip():
        start += 1
    while end >= start and not lines[end].strip():
        end -= 1

    pieces: list[tuple[int, int, str]] = []
    for first, last in _split_rows(lines, start, end, breaks, max_chars):
        content = "\n".join(lines[first : last + 1])
        # Only a single enormous line can still be too long here. Cut it by characters.
        for offset in range(0, len(content), max_chars):
            piece = content[offset : offset + max_chars]
            if _HAS_WORD.search(piece):
                pieces.append((first, last, piece))

    return [
        Chunk(
            chunk_id="",
            file_path=path,
            language=language,
            symbol_name=segment.name,
            symbol_type=segment.type,
            parent=segment.parent,
            start_line=first + 1,
            end_line=last + 1,
            part=number,
            total_parts=len(pieces),
            members=segment.members,
            content=content,
        )
        for number, (first, last, content) in enumerate(pieces, start=1)
    ]


def _split_rows(
    lines: list[str], start: int, end: int, breaks: frozenset[int], max_chars: int
) -> list[tuple[int, int]]:
    ranges = []
    begin = start
    while begin <= end:
        # Take as many whole lines as fit.
        size, row = 0, begin
        while row <= end and size + len(lines[row]) <= max_chars:
            size += len(lines[row]) + 1
            row += 1

        if row > end:
            ranges.append((begin, end))
            break
        if row == begin:  # one line that is too long by itself
            ranges.append((begin, begin))
            begin += 1
            continue

        # Prefer to cut where a new statement starts, but not so early that the piece is tiny.
        earliest = begin + (row - begin) // 2
        cut = next((r for r in range(row, earliest, -1) if r in breaks), row)
        ranges.append((begin, cut - 1))
        begin = cut
    return ranges


def _with_ids(chunks: list[Chunk]) -> list[Chunk]:
    # No line numbers in the key, so adding an import does not change every id below it.
    # The counter keeps identical copies within one file apart.
    seen: Counter[str] = Counter()
    result = []
    for c in chunks:
        key = f"{c.file_path}\0{c.parent}\0{c.symbol_name}\0{c.part}\0{c.content}"
        digest = hashlib.sha256(f"{key}\0{seen[key]}".encode("utf-8", "surrogatepass"))
        seen[key] += 1
        result.append(replace(c, chunk_id=digest.hexdigest()[:20]))
    return result