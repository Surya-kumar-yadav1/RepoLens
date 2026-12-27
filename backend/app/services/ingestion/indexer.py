import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path

from app.services.ingestion.embedder import EmbeddingProvider
from app.services.retrieval.vector_store import SearchHit, VectorStore, point_id

# Connects a job folder (chunks.jsonl) to the vector store. index.json is written only after
# every chunk is stored, so a half-built index is never searched.

_JOB_ID = re.compile(r"[0-9a-f]{12}")


class IndexingError(Exception):
    http_status = 422


class JobNotFound(IndexingError):
    http_status = 404


class NotIndexed(IndexingError):
    http_status = 409


@dataclass(frozen=True)
class IndexInfo:
    repository: str
    commit_sha: str
    embedding_model: str
    dimensions: int
    collection: str
    chunk_count: int


@dataclass(frozen=True)
class IndexResult:
    info: IndexInfo
    embedded: int
    reused: int  # already stored, so no API quota was spent on them


def job_folder(workspace_dir: Path, job_id: str) -> Path:
    # The id comes from the URL. Anything but 12 hex characters could be a path such as "..".
    if not _JOB_ID.fullmatch(job_id):
        raise JobNotFound("No such job.")
    folder = Path(workspace_dir) / job_id
    if not (folder / "chunks.jsonl").is_file():
        raise JobNotFound("No such job.")
    return folder


def index_job(
    folder: Path, embedder: EmbeddingProvider, store: VectorStore, batch_size: int = 50
) -> IndexResult:
    records = _read_chunks(folder / "chunks.jsonl")
    repository, commit_sha = records[0]["repository"], records[0]["commit_sha"]
    marker = folder / "index.json"
    marker.unlink(missing_ok=True)

    ids = [point_id(repository, commit_sha, r["chunk_id"]) for r in records]
    # Skipping stored chunks lets a run stopped by a rate limit continue where it was.
    stored = store.existing_ids(ids)
    missing = [(i, r) for i, r in zip(ids, records) if i not in stored]

    for start in range(0, len(missing), max(batch_size, 1)):
        batch = missing[start : start + max(batch_size, 1)]
        vectors = embedder.embed_documents([(_title(r), r["content"]) for _, r in batch])
        # Saved batch by batch, so work already paid for survives a later failure.
        store.upsert([i for i, _ in batch], vectors, [r for _, r in batch])

    store.delete_other(repository, commit_sha, ids)
    info = IndexInfo(
        repository=repository,
        commit_sha=commit_sha,
        embedding_model=embedder.model,
        dimensions=embedder.dimensions,
        collection=store.collection,
        chunk_count=len(records),
    )
    # Write then rename: a crash cannot leave a half-written marker.
    part = folder / "index.json.part"
    part.write_text(json.dumps(asdict(info), indent=2), encoding="utf-8")
    part.replace(marker)
    return IndexResult(info, embedded=len(missing), reused=len(records) - len(missing))


def search_job(
    folder: Path, query: str, embedder: EmbeddingProvider, store: VectorStore, limit: int = 8
) -> list[SearchHit]:
    try:
        info = IndexInfo(**json.loads((folder / "index.json").read_text(encoding="utf-8")))
    except FileNotFoundError:
        raise NotIndexed("This job is not indexed yet. Index it first.") from None
    if info.collection != store.collection:
        raise NotIndexed("The embedding settings changed. Index this job again.")
    # Repository and commit come from the server's own file, never from the request.
    return store.search(
        embedder.embed_query(query),
        repository=info.repository,
        commit_sha=info.commit_sha,
        limit=limit,
    )


def _read_chunks(path: Path) -> list[dict]:
    # Iterating the file splits on newlines only. splitlines() would also split on U+2028,
    # which can appear inside a chunk's content.
    with path.open(encoding="utf-8") as handle:
        records = [json.loads(line) for line in handle if line.strip()]
    if not records:
        raise IndexingError("This repository has no chunks to index.")
    return records


def _title(record: dict) -> str:
    # The path and symbol name often say what code is for better than the code does.
    symbol = ".".join(filter(None, (record["parent"], record["symbol_name"])))
    return f"{record['file_path']} {record['symbol_type']} {symbol}".strip()