import hashlib
import json
import re

import httpx
import pytest
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient

from app.core.config import Settings, get_settings
from app.core.search_dependencies import get_embedder, get_vector_store
from app.main import app
from app.services.ingestion.embedder import (
    EmbeddingError,
    EmbeddingNotConfigured,
    EmbeddingRateLimited,
    GeminiEmbedder,
)
from app.services.ingestion.indexer import (
    IndexingError,
    JobNotFound,
    NotIndexed,
    index_job,
    job_folder,
    search_job,
)
from app.services.retrieval.vector_store import VectorStore, VectorStoreError

SIZE = 64


class FakeEmbedder:
    # Counts words into buckets: texts sharing words get similar vectors. No network.
    model = "fake"
    dimensions = SIZE

    def __init__(self, fail_after: int | None = None):
        self.embedded: list[str] = []
        self.fail_after = fail_after

    def embed_documents(self, documents):
        if self.fail_after is not None and len(self.embedded) >= self.fail_after:
            raise EmbeddingRateLimited("slow down")
        self.embedded += [text for _, text in documents]
        return [self._vector(f"{title} {text}") for title, text in documents]

    def embed_query(self, query):
        return self._vector(query)

    def _vector(self, text):
        vector = [0.001] * SIZE
        for word in re.findall(r"[a-z]+", text.lower()):
            vector[int(hashlib.md5(word.encode()).hexdigest(), 16) % SIZE] += 1
        return vector


@pytest.fixture
def store():
    return VectorStore(QdrantClient(":memory:"), "fake", SIZE)


def make_job(root, job_id, contents, repository="o/a", commit="c1"):
    folder = root / job_id
    folder.mkdir(exist_ok=True)
    lines = []
    for n, content in enumerate(contents):
        record = {
            "repository": repository, "commit_sha": commit,
            "chunk_id": hashlib.sha256(content.encode()).hexdigest()[:20],
            "file_path": f"f{n}.py", "language": "python", "symbol_name": f"s{n}",
            "symbol_type": "function", "parent": None, "start_line": 1, "end_line": 2,
            "part": 1, "total_parts": 1, "members": [], "content": content,
        }
        lines.append(json.dumps(record, ensure_ascii=False) + "\n")
    (folder / "chunks.jsonl").write_text("".join(lines), encoding="utf-8")
    return folder


JOB = "0123456789ab"
OTHER = "ba9876543210"
CODE = ["def login(password): check", "def book_appointment(doctor): save", "def pay(invoice): charge"]


def paths(hits):
    return [h.file_path for h in hits]


def test_index_then_search_finds_the_right_chunk(tmp_path, store):
    folder = make_job(tmp_path, JOB, CODE)
    result = index_job(folder, FakeEmbedder(), store, batch_size=2)
    assert (result.embedded, result.reused, result.info.chunk_count) == (3, 0, 3)
    hits = search_job(folder, "book appointment with doctor", FakeEmbedder(), store, limit=2)
    assert len(hits) == 2
    assert (hits[0].file_path, hits[0].start_line, hits[0].content) == ("f1.py", 1, CODE[1])
    saved = json.loads((folder / "index.json").read_text())
    assert (saved["embedding_model"], saved["dimensions"]) == ("fake", SIZE)


@pytest.mark.parametrize("repository, commit", [("o/b", "c1"), ("o/a", "c2")])
def test_search_never_crosses_repository_or_commit(tmp_path, store, repository, commit):
    first = make_job(tmp_path, JOB, CODE)
    second = make_job(tmp_path, OTHER, ["def login(password): other"], repository, commit)
    index_job(first, FakeEmbedder(), store)
    index_job(second, FakeEmbedder(), store)
    assert [h.content for h in search_job(second, "login", FakeEmbedder(), store, 30)] == [
        "def login(password): other"
    ]
    assert len(search_job(first, "login", FakeEmbedder(), store, 30)) == 3


def test_indexing_again_costs_nothing_and_does_not_duplicate(tmp_path, store):
    folder = make_job(tmp_path, JOB, CODE)
    index_job(folder, FakeEmbedder(), store)
    again = FakeEmbedder()
    result = index_job(folder, again, store)
    assert (result.embedded, result.reused, again.embedded) == (0, 3, [])
    assert len(search_job(folder, "login", again, store, 30)) == 3


def test_a_failed_run_is_not_searchable_and_resumes(tmp_path, store):
    folder = make_job(tmp_path, JOB, CODE)
    index_job(folder, FakeEmbedder(), store)
    make_job(tmp_path, JOB, CODE + ["def extra(): one", "def more(): two"])
    with pytest.raises(EmbeddingRateLimited):
        index_job(folder, FakeEmbedder(fail_after=1), store, batch_size=1)
    with pytest.raises(NotIndexed):
        search_job(folder, "login", FakeEmbedder(), store)
    result = index_job(folder, FakeEmbedder(), store, batch_size=1)
    assert (result.embedded, result.reused) == (1, 4)


def test_chunks_that_no_longer_exist_are_removed(tmp_path, store):
    folder = make_job(tmp_path, JOB, CODE)
    index_job(folder, FakeEmbedder(), store)
    make_job(tmp_path, JOB, CODE[:1])
    index_job(folder, FakeEmbedder(), store)
    assert paths(search_job(folder, "pay invoice", FakeEmbedder(), store, 30)) == ["f0.py"]


def test_changed_embedding_settings_require_reindexing(tmp_path, store):
    folder = make_job(tmp_path, JOB, CODE)
    index_job(folder, FakeEmbedder(), store)
    other = VectorStore(store.client, "new-model", SIZE)
    with pytest.raises(NotIndexed):
        search_job(folder, "login", FakeEmbedder(), other)


def test_line_separator_inside_content_survives(tmp_path, store):
    folder = make_job(tmp_path, JOB, ["s = 'a\u2028b'"])
    index_job(folder, FakeEmbedder(), store)
    assert search_job(folder, "s", FakeEmbedder(), store)[0].content == "s = 'a\u2028b'"


def test_no_chunks_is_a_clear_error(tmp_path, store):
    with pytest.raises(IndexingError):
        index_job(make_job(tmp_path, JOB, []), FakeEmbedder(), store)


def test_identical_code_in_two_repositories_is_stored_twice(tmp_path, store):
    # A shared helper must not let indexing one repository take it away from another.
    first = make_job(tmp_path, JOB, CODE, "o/a")
    second = make_job(tmp_path, OTHER, CODE, "o/b")
    index_job(first, FakeEmbedder(), store)
    assert index_job(second, FakeEmbedder(), store).embedded == 3
    assert len(search_job(first, "login", FakeEmbedder(), store, 30)) == 3


def test_a_job_id_cannot_climb_out_of_the_workspace(tmp_path):
    make_job(tmp_path, JOB, CODE)
    (tmp_path / "chunks.jsonl").write_text("{}")
    with pytest.raises(JobNotFound):
        job_folder(tmp_path / JOB, "..")


@pytest.mark.parametrize("job_id", ["..", "../x", "0123456789AB", "0123456789abc", "ffffffffffff"])
def test_bad_or_unknown_job_ids_are_refused(tmp_path, job_id):
    make_job(tmp_path, JOB, CODE)
    with pytest.raises(JobNotFound):
        job_folder(tmp_path, job_id)


def test_a_local_store_keeps_its_data_after_reopening(tmp_path):
    folder = make_job(tmp_path, JOB, CODE)
    options = {"url": None, "path": tmp_path / "q", "model": "fake", "dimensions": SIZE}
    first = VectorStore.open(**options)
    index_job(folder, FakeEmbedder(), first)
    first.close()
    second = VectorStore.open(**options)
    assert len(search_job(folder, "login", FakeEmbedder(), second, 30)) == 3
    second.close()


def gemini(handler, sleeps=None):
    return GeminiEmbedder(
        "secret-key", "gemini-embedding-2", 3,
        transport=httpx.MockTransport(handler),
        sleep=(sleeps if sleeps is not None else []).append,
    )


def vectors_for(request):
    count = len(json.loads(request.content)["requests"])
    return httpx.Response(200, json={"embeddings": [{"values": [1, 0, 0]}] * count})


def test_gemini_request_format():
    seen = []

    def handler(request):
        seen.append(request)
        return vectors_for(request)

    embedder = gemini(handler)
    embedder.embed_documents([("a.py", "x = 1")] * 101)
    embedder.embed_query("where is x")
    assert [len(json.loads(r.content)["requests"]) for r in seen] == [100, 1, 1]
    first = json.loads(seen[0].content)["requests"][0]
    assert first == {
        "model": "models/gemini-embedding-2",
        "content": {"parts": [{"text": "title: a.py | text: x = 1"}]},
        "outputDimensionality": 3,
    }
    query = json.loads(seen[-1].content)["requests"][0]["content"]["parts"][0]["text"]
    assert query == "task: code retrieval | query: where is x"
    assert seen[0].headers["x-goog-api-key"] == "secret-key"
    assert "secret-key" not in str(seen[0].url)


def test_gemini_waits_as_told_then_succeeds():
    sleeps = []
    replies = [
        httpx.Response(429, json={"error": {"details": [{"retryDelay": "7s"}]}}),
        httpx.Response(503),
    ]

    def handler(request):
        return replies.pop(0) if replies else vectors_for(request)

    assert gemini(handler, sleeps).embed_query("q") == [1, 0, 0]
    assert sleeps == [7.0, 2.0]


@pytest.mark.parametrize(
    "response, error, sleeps_expected",
    [
        (httpx.Response(429), EmbeddingRateLimited, [1.0, 2.0, 4.0, 8.0]),
        (httpx.Response(429, headers={"retry-after": "3600"}), EmbeddingRateLimited, []),
        (httpx.Response(400, json={"error": {"message": "bad"}}), EmbeddingError, []),
        (httpx.Response(200, json={"embeddings": []}), EmbeddingError, []),
        (httpx.Response(200, json={"embeddings": [{"values": [1]}]}), EmbeddingError, []),
        (httpx.Response(200, content=b"oops"), EmbeddingError, []),
    ],
)
def test_gemini_failures(response, error, sleeps_expected):
    sleeps = []
    with pytest.raises(error) as info:
        gemini(lambda request: response, sleeps).embed_query("q")
    assert sleeps == sleeps_expected
    assert "secret-key" not in str(info.value)


def test_missing_key_is_reported():
    with pytest.raises(EmbeddingNotConfigured):
        GeminiEmbedder(None, "m", 3)


@pytest.fixture
def client(tmp_path, store):
    app.dependency_overrides[get_settings] = lambda: Settings(
        _env_file=None, workspace_dir=tmp_path
    )
    app.dependency_overrides[get_embedder] = FakeEmbedder
    app.dependency_overrides[get_vector_store] = lambda: store
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_api_index_and_search(tmp_path, client):
    make_job(tmp_path, JOB, CODE)
    assert client.post(f"/api/repositories/{JOB}/search", json={"query": "x"}).status_code == 409
    body = client.post(f"/api/repositories/{JOB}/index").json()
    assert (body["chunk_count"], body["embedded"], body["dimensions"]) == (3, 3, SIZE)
    response = client.post(f"/api/repositories/{JOB}/search", json={"query": "pay invoice", "limit": 1})
    assert [r["file_path"] for r in response.json()["results"]] == ["f2.py"]


@pytest.mark.parametrize("body", [{}, {"query": "  "}, {"query": "x", "limit": 0}, {"query": "x", "limit": 31}])
def test_api_rejects_bad_search_requests(tmp_path, client, body):
    make_job(tmp_path, JOB, CODE)
    assert client.post(f"/api/repositories/{JOB}/search", json=body).status_code == 422


def test_api_unknown_job_is_404(client):
    assert client.post(f"/api/repositories/{OTHER}/index").status_code == 404


def test_a_local_store_works_from_the_server_threads(tmp_path, client):
    # FastAPI calls routes from worker threads, not the thread that opened the store.
    local = VectorStore.open(url=None, path=tmp_path / "q", model="fake", dimensions=SIZE)
    app.dependency_overrides[get_vector_store] = lambda: local
    make_job(tmp_path, JOB, CODE)
    assert client.post(f"/api/repositories/{JOB}/index").status_code == 200
    assert client.post(f"/api/repositories/{JOB}/search", json={"query": "pay"}).status_code == 200
    with pytest.raises(VectorStoreError, match="in use"):
        VectorStore.open(url=None, path=tmp_path / "q", model="fake", dimensions=SIZE)
    local.close()


def test_api_says_when_the_key_is_missing(tmp_path, client):
    del app.dependency_overrides[get_embedder]
    make_job(tmp_path, JOB, CODE)
    response = client.post(f"/api/repositories/{JOB}/index")
    assert response.status_code == 503
    assert "GEMINI_API_KEY" in response.json()["detail"]