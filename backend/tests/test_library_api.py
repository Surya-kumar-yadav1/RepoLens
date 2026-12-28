import json
import os

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.main import app
from app.services.ingestion.chunker import chunk_repository, write_chunks
from app.services.ingestion.file_filter import filter_files
from app.services.retrieval.vector_store import collection_name

client = TestClient(app)
JOB = "0123456789ab"
OTHER = "ba9876543210"


@pytest.fixture(autouse=True)
def workspace(tmp_path):
    folder = tmp_path / "workspace"
    app.dependency_overrides[get_settings] = lambda: Settings(_env_file=None, workspace_dir=folder)
    yield folder
    app.dependency_overrides.clear()


def make_job(workspace, job_id, files):
    # Uses the real filter and chunker, so the tests see what ingestion would produce.
    root = workspace / job_id / "repo"
    for name, data in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    chunking = chunk_repository(filter_files(root))
    write_chunks(
        workspace / job_id / "chunks.jsonl", chunking.chunks, repository="me/app", commit_sha="abc"
    )
    return workspace / job_id, chunking.chunks


def get_file(path, job_id=JOB):
    return client.get(f"/api/repositories/{job_id}/files", params={"path": path})


def test_list_is_empty_before_anything_is_added():
    assert client.get("/api/repositories").json() == {"repositories": []}


def test_list_shows_newest_first_with_index_status(workspace):
    old, _ = make_job(workspace, JOB, {"a.py": b"x = 1\n", "b.py": b"y = 2\n"})
    new, _ = make_job(workspace, OTHER, {"a.py": b"x = 1\n"})
    os.utime(old / "chunks.jsonl", (1000, 1000))
    settings = Settings(_env_file=None)
    name = collection_name(settings.embedding_model, settings.embedding_dimensions)
    (old / "index.json").write_text(json.dumps({"collection": name}))
    (new / "index.json").write_text(json.dumps({"collection": "older_model"}))

    jobs = client.get("/api/repositories").json()["repositories"]

    assert [(j["job_id"], j["indexed"], j["file_count"]) for j in jobs] == [
        (OTHER, False, 1),
        (JOB, True, 2),
    ]
    assert jobs[0]["repository"] == "me/app" and jobs[0]["commit_sha"] == "abc"


def test_list_skips_folders_it_cannot_read(workspace):
    make_job(workspace, JOB, {"a.py": b"x = 1\n"})
    (workspace / OTHER).mkdir()
    (workspace / OTHER / "chunks.jsonl").write_text("not json\n")
    (workspace / "notes").mkdir()
    (workspace / "cccccccccccc").mkdir()

    jobs = client.get("/api/repositories").json()["repositories"]
    assert [j["job_id"] for j in jobs] == [JOB]


@pytest.mark.parametrize(
    "data",
    [
        b"import os\n\ndef pay():\n    return 1\n",
        b"import os\r\n\r\ndef pay():\r\n    return 1\r\n",
        b"\xef\xbb\xbfimport os\n\ndef pay():\n    return 1\n",
        "import os\n\ndef pay():\n    return 1\n".encode("utf-16"),
        "# caf\u00e9\n\ndef pay():\n    return 1\n".encode("cp1252"),
    ],
)
def test_cited_lines_match_the_returned_content(workspace, data):
    _, chunks = make_job(workspace, JOB, {"src/pay.py": data})

    response = get_file("src/pay.py")

    assert response.status_code == 200
    assert response.json()["language"] == "python"
    lines = response.json()["content"].split("\n")
    for chunk in chunks:
        assert "\n".join(lines[chunk.start_line - 1 : chunk.end_line]) == chunk.content


@pytest.mark.parametrize(
    "path",
    [".env", "node_modules/x.js", "../chunks.jsonl", "src/../.env", "./a.py", "A.PY", "nope.py"],
)
def test_only_chunked_files_are_served(workspace, path):
    make_job(workspace, JOB, {"a.py": b"x = 1\n", ".env": b"KEY=1\n", "node_modules/x.js": b"1\n"})
    response = get_file(path)
    assert response.status_code == 404
    assert "KEY" not in response.text


def test_a_file_swapped_for_a_link_is_not_followed(workspace, tmp_path):
    folder, _ = make_job(workspace, JOB, {"a.py": b"x = 1\n"})
    outside = tmp_path / "secret.txt"
    outside.write_text("top secret")
    (folder / "repo" / "a.py").unlink()
    try:
        (folder / "repo" / "a.py").symlink_to(outside)
    except OSError:
        pytest.skip("This system does not allow creating symlinks.")

    response = get_file("a.py")
    assert response.status_code == 404
    assert "top secret" not in response.text


@pytest.mark.parametrize("job_id", ["ffffffffffff", "not-a-job"])
def test_unknown_job_is_404(job_id):
    assert get_file("a.py", job_id).status_code == 404