import io
import zipfile
from pathlib import Path
import json
import httpx
import pytest
from app.services.ingestion.chunker import ChunkLimits
from app.core.config import Settings
from app.services.github.client import GitHubClient, GitHubUnavailable, RepositoryNotFound
from app.services.ingestion import chunker, pipeline
from app.services.ingestion.archive import (
    ArchiveTooLarge,
    ExtractionLimits,
    InvalidArchive,
    UnsafeArchive,
)
from app.services.ingestion.file_filter import FilterLimits
from app.services.ingestion.url_validator import GitHubRepoRef

SHA = "0123456789abcdef0123456789abcdef01234567"
REF = GitHubRepoRef(owner="octocat", name="Hello-World")
WRAPPER = "octocat-Hello-World-0123456"
FILES = {
    "README.md": "# hi\n",
    "src/app.py": "print(1)\n",
    ".env": "SECRET=1\n",
    "node_modules/x/i.js": "x\n",
}


def make_zip(files: dict, wrapper: str = WRAPPER) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(f"{wrapper}/{name}", content)
    return buffer.getvalue()


class FakeGitHub:
    def __init__(self, archive: bytes, *, metadata_status=200, download_status=200):
        self.archive = archive
        self.metadata_status = metadata_status
        self.download_status = download_status
        self.paths: list[str] = []

    def __call__(self, request):
        path = request.url.path
        self.paths.append(path)
        if request.url.host == "codeload.github.com":
            return httpx.Response(self.download_status, content=self.archive)
        if "/zipball/" in path:
            return httpx.Response(302, headers={"location": "https://codeload.github.com/o/r/zip"})
        if "/branches/" in path:
            return httpx.Response(200, json={"commit": {"sha": SHA}})
        return httpx.Response(
            self.metadata_status,
            json={"private": False, "default_branch": "main", "size": 1},
        )


def run(workspace: Path, fake: FakeGitHub, **limits):
    with GitHubClient(Settings(_env_file=None), transport=httpx.MockTransport(fake)) as github:
        return pipeline.ingest_repository(REF, github, workspace, **limits)


def job_folders(workspace: Path) -> list[str]:
    return sorted(p.name for p in workspace.iterdir()) if workspace.exists() else []


def test_downloads_extracts_and_filters_into_one_job_folder(tmp_path):
    workspace = tmp_path / "not" / "created" / "yet"
    fake = FakeGitHub(make_zip(FILES))

    result = run(workspace, fake)

    job_dir = workspace / result.job_id
    assert job_folders(workspace) == [result.job_id]
    assert len(result.job_id) == 12
    assert result.filtered.root == (job_dir / "repo").resolve()
    assert [f.path for f in result.filtered.files] == ["README.md", "src/app.py"]
    assert {s.path for s in result.skipped} == {".env", "node_modules/"}
    # The extracted files stay for the next milestone, the zip does not.
    assert (job_dir / "repo" / "src" / "app.py").read_text() == "print(1)\n"
    assert sorted(p.name for p in job_dir.iterdir()) == ["chunks.jsonl", "repo"]
    # The download is for the exact commit, not for a branch.
    assert f"/repos/octocat/Hello-World/zipball/{SHA}" in fake.paths
    assert result.metadata.commit_sha == SHA
    assert not result.is_partial


def test_each_run_gets_its_own_folder(tmp_path):
    fake = FakeGitHub(make_zip(FILES))
    first = run(tmp_path, fake)
    second = run(tmp_path, fake)
    assert first.job_id != second.job_id
    assert job_folders(tmp_path) == sorted([first.job_id, second.job_id])


def test_a_repository_that_does_not_exist_creates_nothing(tmp_path):
    workspace = tmp_path / "ws"
    with pytest.raises(RepositoryNotFound):
        run(workspace, FakeGitHub(b"", metadata_status=404))
    assert not workspace.exists()


@pytest.mark.parametrize(
    "fake, error, limits",
    [
        (FakeGitHub(b"", download_status=500), GitHubUnavailable, {}),
        (FakeGitHub(b"this is not a zip"), InvalidArchive, {}),
        (FakeGitHub(make_zip({"../../evil.py": "x"})), UnsafeArchive, {}),
        (
            FakeGitHub(make_zip(FILES)),
            ArchiveTooLarge,
            {"extraction_limits": ExtractionLimits(max_entries=1)},
        ),
    ],
    ids=["download-fails", "not-a-zip", "zip-slip", "too-large"],
)
def test_a_failed_run_removes_its_folder_and_nothing_else(tmp_path, fake, error, limits):
    (tmp_path / "earlier-job").mkdir()
    with pytest.raises(error):
        run(tmp_path, fake, **limits)
    assert job_folders(tmp_path) == ["earlier-job"]


@pytest.mark.parametrize("error", [PermissionError("locked"), KeyboardInterrupt()])
def test_a_failure_after_extraction_also_cleans_up(tmp_path, monkeypatch, error):
    def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr(pipeline, "filter_files", fail)
    with pytest.raises(type(error)):
        run(tmp_path, FakeGitHub(make_zip(FILES)))
    assert job_folders(tmp_path) == []


@pytest.mark.parametrize(
    "limits",
    [FilterLimits(max_files=1), FilterLimits(max_total_bytes=6)],
    ids=["file-count", "total-bytes"],
)
def test_hitting_an_index_limit_marks_the_result_partial(tmp_path, limits):
    result = run(tmp_path, FakeGitHub(make_zip(FILES)), filter_limits=limits)
    assert result.is_partial


def test_a_path_too_long_for_windows_marks_the_result_partial(tmp_path):
    # <workspace>/<12 character job id>/repo, plus room for 70 characters of repository path.
    root_length = len(str(tmp_path.resolve())) + len("/123456789012/repo")
    limits = ExtractionLimits(max_path_chars=root_length + 71)
    files = {"a.py": "x\n", "d" * 80 + ".py": "x\n"}

    result = run(tmp_path, FakeGitHub(make_zip(files)), extraction_limits=limits)

    assert [f.path for f in result.filtered.files] == ["a.py"]
    assert result.is_partial



def test_chunks_are_saved_with_the_repository_and_commit(tmp_path):
    result = run(tmp_path, FakeGitHub(make_zip(FILES)))
    saved = (tmp_path / result.job_id / "chunks.jsonl").read_text(encoding="utf-8")
    records = [json.loads(line) for line in saved.splitlines()]
    assert [(r["file_path"], r["content"]) for r in records] == [
        ("README.md", "# hi"),
        ("src/app.py", "print(1)"),
    ]
    assert {(r["repository"], r["commit_sha"]) for r in records} == {("octocat/Hello-World", SHA)}
    assert "SECRET" not in saved


def test_hitting_the_chunk_limit_marks_the_result_partial(tmp_path):
    result = run(tmp_path, FakeGitHub(make_zip(FILES)), chunk_limits=ChunkLimits(max_chunks=1))
    assert result.is_partial


def test_a_file_that_cannot_be_chunked_marks_the_result_partial(tmp_path, monkeypatch):
    def crash(*args, **kwargs):
        raise ValueError("boom")

    monkeypatch.setattr(chunker, "chunk_file", crash)
    result = run(tmp_path, FakeGitHub(make_zip(FILES)))
    assert result.is_partial
    assert result.chunking.failed == ("README.md", "src/app.py")