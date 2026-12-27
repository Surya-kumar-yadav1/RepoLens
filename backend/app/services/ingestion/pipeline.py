import logging
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path

from app.services.github.client import GitHubClient, RepositoryMetadata
from app.services.ingestion.archive import ExtractionLimits, ExtractionResult, extract_archive
from app.services.ingestion.chunker import ChunkLimits, ChunkResult, chunk_repository, write_chunks
from app.services.ingestion.file_filter import FilterLimits, FilterResult, filter_files
from app.services.ingestion.url_validator import GitHubRepoRef

logger = logging.getLogger(__name__)

# Skip reasons that mean real source code may be missing because we hit a limit, as opposed
# to files we never wanted (secrets, lock files, images). The tests trigger each one for real,
# so renaming a reason in archive.py or file_filter.py cannot silently break this.
_LIMIT_REASONS = {
    "too many files",
    "total size limit reached",
    "path too long for Windows",
}


@dataclass(frozen=True)
class IngestionResult:
    job_id: str
    metadata: RepositoryMetadata
    extraction: ExtractionResult
    # Later steps must read only the files listed here. The extracted folder also holds
    # everything the filter rejected, including any secrets committed to the repository.
    filtered: FilterResult
    chunking: ChunkResult

    @property
    def skipped(self):
        return (*self.extraction.skipped, *self.filtered.skipped)

    @property
    def is_partial(self) -> bool:
        if self.chunking.truncated or self.chunking.failed:
            return True
        return any(entry.reason in _LIMIT_REASONS for entry in self.skipped)


def ingest_repository(
    ref: GitHubRepoRef,
    github: GitHubClient,
    workspace_dir: Path,
    *,
    extraction_limits: ExtractionLimits | None = None,
    filter_limits: FilterLimits | None = None,
    chunk_limits: ChunkLimits | None = None,
) -> IngestionResult:
    # It takes a GitHubRepoRef, not a URL, so only validated input can reach this point.
    # Metadata comes first: a missing, private or oversized repository fails before we
    # create anything on disk.
    metadata = github.get_repository_metadata(ref)

    # One folder per request, so two requests never mix files. The name is kept short because
    # every character here is one less for repository paths on Windows.
    job_id = uuid.uuid4().hex[:12]
    job_dir = Path(workspace_dir) / job_id
    job_dir.mkdir(parents=True)  # raises instead of reusing an existing folder

    try:
        # The commit SHA, not the branch name, so the files match what we report.
        archive = github.download_archive(ref, metadata.commit_sha, job_dir)
        extraction = extract_archive(archive.path, job_dir / "repo", extraction_limits)
        # Everything is extracted now, so the zip would only waste disk.
        archive.path.unlink()
        filtered = filter_files(extraction.root, filter_limits)
        chunking = chunk_repository(filtered, chunk_limits)
        # Saved next to the repository, for the embedding step and so you can look at them.
        write_chunks(
            job_dir / "chunks.jsonl",
            chunking.chunks,
            repository=metadata.full_name,
            commit_sha=metadata.commit_sha,
        )
    except BaseException:
        # All or nothing: a failed request leaves no half-finished job behind.
        _remove_job(job_dir)
        raise

    return IngestionResult(
        job_id=job_id,
        metadata=metadata,
        extraction=extraction,
        filtered=filtered,
        chunking=chunking,
    )


def _remove_job(job_dir: Path) -> None:
    # ignore_errors so that a cleanup problem never hides the error that caused it.
    shutil.rmtree(job_dir, ignore_errors=True)
    if job_dir.exists():
        # Windows refuses to delete files that another program (antivirus, OneDrive) has open.
        logger.warning("Could not fully remove %s", job_dir)