import json
import logging
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from app.services.ingestion.file_filter import FilterLimits, read_source_text
from app.services.ingestion.indexer import JobNotFound, job_folder

# Read-only views of the job folders, for the browser. Until PostgreSQL (Milestone 6) the
# folders are the only record of what has been added.

logger = logging.getLogger(__name__)


class SourceFileNotFound(Exception):
    pass


@dataclass(frozen=True)
class JobSummary:
    job_id: str
    repository: str
    commit_sha: str
    file_count: int
    chunk_count: int
    indexed: bool
    added_at: datetime


@dataclass(frozen=True)
class FileContent:
    file_path: str
    language: str
    content: str


def list_jobs(workspace_dir: Path, collection: str) -> list[JobSummary]:
    workspace = Path(workspace_dir)
    if not workspace.is_dir():
        return []

    jobs = []
    for folder in workspace.iterdir():
        try:
            summary = _summarise(job_folder(workspace, folder.name), collection)
        except JobNotFound:
            continue
        except (OSError, ValueError, KeyError, TypeError):
            # One damaged folder must not hide all the others.
            logger.warning("Skipping unreadable job %s", folder.name, exc_info=True)
            continue
        if summary:
            jobs.append(summary)
    return sorted(jobs, key=lambda job: job.added_at, reverse=True)


def read_job_file(folder: Path, file_path: str) -> FileContent:
    # The requested path is only compared with the paths we chunked. It is never used to
    # reach the disk unless it matched one exactly, so rejected files stay unreachable.
    record = next(
        (r for r in _records(folder / "chunks.jsonl") if r["file_path"] == file_path), None
    )
    if record is None:
        raise SourceFileNotFound("No such file in this repository.")

    root = (folder / "repo").resolve()
    path = root / record["file_path"]
    # A second check, in case the folder was changed after ingestion (a link, for example).
    if path.resolve() != path or not path.is_relative_to(root) or not path.is_file():
        raise SourceFileNotFound("This file is no longer available.")

    text = read_source_text(path, FilterLimits().max_file_bytes)
    if text is None:
        raise SourceFileNotFound("This file is no longer available.")
    return FileContent(record["file_path"], record["language"], text)


def _summarise(folder: Path, collection: str) -> JobSummary | None:
    chunks_file = folder / "chunks.jsonl"
    first, files, count = None, set(), 0
    for record in _records(chunks_file):
        first = first or record
        files.add(record["file_path"])
        count += 1
    # A repository with no chunks has no name recorded and nothing to ask about.
    if first is None:
        return None

    return JobSummary(
        job_id=folder.name,
        repository=first["repository"],
        commit_sha=first["commit_sha"],
        file_count=len(files),
        chunk_count=count,
        indexed=_is_indexed(folder, collection),
        added_at=datetime.fromtimestamp(os.path.getmtime(chunks_file), tz=timezone.utc),
    )


def _is_indexed(folder: Path, collection: str) -> bool:
    # Read from the marker file, so listing never has to open Qdrant.
    try:
        info = json.loads((folder / "index.json").read_text(encoding="utf-8"))
        return info["collection"] == collection
    except (OSError, ValueError, KeyError, TypeError):
        return False


def _records(path: Path):
    # Iterating the file splits on newlines only, not on U+2028 inside a chunk.
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                yield json.loads(line)