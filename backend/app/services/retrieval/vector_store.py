import re
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path

from qdrant_client import QdrantClient, models

# The only code that talks to Qdrant. Every search and delete needs a repository and a commit,
# so there is no way to call them across repositories.


class VectorStoreError(Exception):
    http_status = 503


@dataclass(frozen=True)
class SearchHit:
    score: float
    chunk_id: str
    file_path: str
    language: str
    symbol_name: str | None
    symbol_type: str
    parent: str | None
    start_line: int
    end_line: int
    part: int
    total_parts: int
    content: str


def point_id(repository: str, commit_sha: str, chunk_id: str) -> str:
    # Qdrant ids must be UUIDs. Deriving them means indexing twice overwrites, not duplicates.
    # The repository is part of the id so identical code in two projects stays separate.
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"{repository}\0{commit_sha}\0{chunk_id}"))


def collection_name(model: str, dimensions: int) -> str:
    # One collection per model and size, so incompatible vectors can never mix.
    return "repolens_" + re.sub(r"[^A-Za-z0-9]+", "_", model) + f"_{dimensions}"


class VectorStore:
    def __init__(self, client: QdrantClient, model: str, dimensions: int, *, server: bool = False):
        self.client = client
        self.collection = collection_name(model, dimensions)
        # The in-process Qdrant is not thread safe and FastAPI uses several threads.
        self._lock = threading.Lock()
        with self._lock:
            if not client.collection_exists(self.collection):
                client.create_collection(
                    self.collection,
                    vectors_config=models.VectorParams(
                        size=dimensions, distance=models.Distance.COSINE
                    ),
                )
                # Indexes keep filtered search fast on a server. Local mode has none.
                if server:
                    for field in ("repository", "commit_sha"):
                        client.create_payload_index(
                            self.collection, field, models.PayloadSchemaType.KEYWORD
                        )

    @classmethod
    def open(
        cls, *, url: str | None, path: Path, model: str, dimensions: int
    ) -> "VectorStore":
        if url:
            try:
                return cls(QdrantClient(url=url), model, dimensions, server=True)
            except Exception as exc:
                raise VectorStoreError(f"Could not reach Qdrant at {url}.") from exc
        path.mkdir(parents=True, exist_ok=True)
        try:
            # Safe to share between threads only because of the lock above.
            client = QdrantClient(path=str(path), force_disable_check_same_thread=True)
        except RuntimeError as exc:
            raise VectorStoreError(
                "The local Qdrant folder is in use. Stop the server or the other script first."
            ) from exc
        return cls(client, model, dimensions)

    def close(self) -> None:
        self.client.close()

    def existing_ids(self, ids: list[str]) -> set[str]:
        with self._lock:
            found = self.client.retrieve(
                self.collection, ids, with_payload=False, with_vectors=False
            )
        return {str(point.id) for point in found}

    def upsert(self, ids: list[str], vectors: list[list[float]], payloads: list[dict]) -> None:
        points = [
            models.PointStruct(id=i, vector=v, payload=p)
            for i, v, p in zip(ids, vectors, payloads, strict=True)
        ]
        with self._lock:
            self.client.upsert(self.collection, points, wait=True)

    def delete_other(self, repository: str, commit_sha: str, keep_ids: list[str]) -> None:
        # Removes leftovers from an earlier run, for example after the chunker changed.
        query = _scope(repository, commit_sha)
        query.must_not = [models.HasIdCondition(has_id=keep_ids)]
        with self._lock:
            self.client.delete(
                self.collection, models.FilterSelector(filter=query), wait=True
            )

    def search(
        self, vector: list[float], *, repository: str, commit_sha: str, limit: int
    ) -> list[SearchHit]:
        with self._lock:
            result = self.client.query_points(
                self.collection,
                query=vector,
                query_filter=_scope(repository, commit_sha),
                limit=limit,
                with_payload=True,
            )
        fields = SearchHit.__dataclass_fields__.keys() - {"score"}
        return [
            SearchHit(score=p.score, **{name: p.payload[name] for name in fields})
            for p in result.points
        ]


def _scope(repository: str, commit_sha: str) -> models.Filter:
    return models.Filter(
        must=[
            models.FieldCondition(key="repository", match=models.MatchValue(value=repository)),
            models.FieldCondition(key="commit_sha", match=models.MatchValue(value=commit_sha)),
        ]
    )