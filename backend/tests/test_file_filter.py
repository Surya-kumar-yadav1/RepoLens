import builtins
import codecs
import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.services.ingestion.file_filter import FilterLimits, filter_files


def make(root: Path, files: dict) -> Path:
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode())
    return root


def kept(result):
    return {f.path: f.language for f in result.files}


def reasons(result):
    return {s.path: s.reason for s in result.skipped}


@pytest.mark.parametrize(
    "name, language",
    [
        ("a.py", "python"),
        ("a.js", "javascript"),
        ("a.jsx", "javascript"),
        ("a.mjs", "javascript"),
        ("a.cjs", "javascript"),
        ("a.ts", "typescript"),
        ("a.tsx", "typescript"),
        ("A.java", "java"),
        ("a.c", "c"),
        ("a.h", "c"),
        ("a.cpp", "cpp"),
        ("a.cc", "cpp"),
        ("a.cxx", "cpp"),
        ("a.hpp", "cpp"),
        ("a.hh", "cpp"),
        ("a.hxx", "cpp"),
        ("a.go", "go"),
        ("a.sql", "sql"),
        ("README.MD", "markdown"),
        ("a.mdx", "markdown"),
        ("package.json", "json"),
        ("tsconfig.json", "json"),
        ("tsconfig.app.json", "json"),
    ],
)
def test_supported_files_are_kept_and_tagged(tmp_path, name, language):
    result = filter_files(make(tmp_path, {name: "x = 1\n"}))
    assert kept(result) == {name: language}
    assert result.skipped == ()


def test_reports_relative_forward_slash_paths_and_sizes_in_a_stable_order(tmp_path):
    make(tmp_path, {"src/b/two.py": "22\n", "src/a.py": "1\n", "z.py": "z\n", "c.py": "c\n"})
    result = filter_files(tmp_path)
    assert [(f.path, f.size_bytes) for f in result.files] == [
        ("c.py", 2),
        ("z.py", 2),
        ("src/a.py", 2),
        ("src/b/two.py", 3),
    ]


@pytest.mark.parametrize(
    "folder",
    [".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build",
     "coverage", ".next", ".cache", "vendor", "Node_Modules"],
)
def test_excluded_folders_are_not_walked_into(tmp_path, folder):
    make(tmp_path, {f"web/{folder}/deep/x.js": "x\n", "web/ok.js": "ok\n"})
    result = filter_files(tmp_path)
    assert kept(result) == {"web/ok.js": "javascript"}
    # The folder is reported once, not every file inside it.
    assert reasons(result) == {f"web/{folder}/": "excluded folder"}


def test_a_file_that_shares_a_name_with_an_excluded_folder_is_still_judged_normally(tmp_path):
    result = filter_files(make(tmp_path, {"build.py": "x\n"}))
    assert kept(result) == {"build.py": "python"}


@pytest.mark.parametrize(
    "name",
    [".env", ".ENV", ".env.local", ".env.example", ".npmrc", ".pypirc", ".netrc", "id_rsa",
     "id_ed25519", "server.pem", "private.KEY", "cert.p12", "cert.pfx", "app.keystore",
     "app.jks", "credentials.json", "secrets.json", "serviceAccountKey.json",
     "service-account.json"],
)
def test_secret_files_are_skipped_without_being_opened(tmp_path, monkeypatch, name):
    make(tmp_path, {name: "password=1\n"})

    def refuse(*args, **kwargs):
        raise AssertionError("a secret file was opened")

    monkeypatch.setattr(Path, "read_bytes", refuse)
    monkeypatch.setattr(Path, "open", refuse)
    monkeypatch.setattr(builtins, "open", refuse)
    monkeypatch.setattr(os, "open", refuse)
    result = filter_files(tmp_path)
    assert result.files == ()
    assert reasons(result) == {name: "secret file"}


# The fake keys are glued together from two halves, so that GitHub's secret scanning does not
# block this test file when it is pushed.
@pytest.mark.parametrize(
    "content",
    [
        "-----BEGIN " + "PRIVATE KEY-----\n" + "A" * 64,
        "-----BEGIN RSA " + "PRIVATE KEY-----\r\n" + "B" * 64,
        "-----BEGIN RSA " + "PRIVATE KEY-----\nProc-Type: 4,ENCRYPTED\nDEK-Info: AES-128-CBC,00\n\n" + "D" * 64,
        '{"private_key": "-----BEGIN ' + 'PRIVATE KEY-----\\n' + "C" * 64 + '"}',
        '{"private_key": "-----BEGIN RSA ' + 'PRIVATE KEY-----\\nProc-Type: 4,ENCRYPTED\\n\\n' + "E" * 64 + '"}',
        "-----BEGIN PGP " + "PRIVATE KEY BLOCK-----\nVersion: GnuPG v2\n\n" + "F" * 64,
        "key = 'AKIA" + "ABCDEFGHIJKLMNOP'",
        "const apiKey = 'AIza" + "a" * 35 + "';",
        "token = 'ghp_" + "a" * 36 + "'",
        "token = 'github_pat_" + "a" * 50 + "'",
    ],
    ids=[
        "private-key",
        "rsa-crlf",
        "rsa-encrypted",
        "json-escaped",
        "json-escaped-encrypted",
        "pgp-armor",
        "aws",
        "google",
        "github",
        "github-pat",
    ],
)
def test_source_files_with_a_pasted_key_are_skipped(tmp_path, content):
    result = filter_files(make(tmp_path, {"config.js": content + "\n"}))
    assert reasons(result) == {"config.js": "looks like it contains a secret"}


@pytest.mark.parametrize(
    "content",
    [
        "PEM_HEADER = '-----BEGIN " + "PRIVATE KEY-----'\n",  # a parser that names the header
        "token = os.environ['GITHUB_TOKEN']\n",
        "password = settings.db_password\n",
        "AKIAshort = 1\n",
    ],
)
def test_ordinary_code_about_secrets_is_kept(tmp_path, content):
    result = filter_files(make(tmp_path, {"a.py": content}))
    assert kept(result) == {"a.py": "python"}


@pytest.mark.parametrize(
    "name",
    ["package-lock.json", "npm-shrinkwrap.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock",
     "Pipfile.lock", "Cargo.lock", "go.sum", "composer.lock", "Gemfile.lock"],
)
def test_lock_files_are_skipped(tmp_path, name):
    result = filter_files(make(tmp_path, {name: "x\n"}))
    assert reasons(result) == {name: "lock file"}


@pytest.mark.parametrize(
    "name", ["logo.png", "a.class", "data.json", "appsettings.json", "Makefile", "index.html"]
)
def test_other_file_types_are_skipped(tmp_path, name):
    result = filter_files(make(tmp_path, {name: "x\n"}))
    assert reasons(result) == {name: "unsupported file type"}


@pytest.mark.parametrize("name", ["app.min.js", "main.bundle.js", "x_pb2.py", "x_pb2_grpc.py", "x.pb.go"])
def test_generated_file_names_are_skipped(tmp_path, name):
    result = filter_files(make(tmp_path, {name: "x\n"}))
    assert reasons(result) == {name: "minified or generated"}


@pytest.mark.parametrize(
    "content",
    [
        "// Code generated by protoc. DO NOT EDIT.\npackage a\n",
        "# @generated\nx = 1\n",
        "var a=1;" * 200,
    ],
    ids=["go-marker", "at-generated", "minified"],
)
def test_generated_content_is_skipped(tmp_path, content):
    result = filter_files(make(tmp_path, {"a.js": content}))
    assert reasons(result) == {"a.js": "minified or generated"}


def test_marker_far_from_the_top_and_long_markdown_lines_are_kept(tmp_path):
    make(
        tmp_path,
        {
            "a.py": "x = 1\n" * 10 + "# DO NOT EDIT\n",
            "b.py": "# please do not edit\n",
            "README.md": "word " * 500,
        },
    )
    assert set(kept(filter_files(tmp_path))) == {"a.py", "b.py", "README.md"}


def test_size_limit_and_empty_files(tmp_path):
    make(tmp_path, {"big.py": "x\n" * 60, "edge.py": "x\n" * 50, "__init__.py": ""})
    result = filter_files(tmp_path, FilterLimits(max_file_bytes=100))
    assert set(kept(result)) == {"edge.py"}
    assert reasons(result) == {"big.py": "file too large", "__init__.py": "empty file"}


def test_total_file_count_and_byte_limits(tmp_path):
    make(tmp_path, {"a.py": "123456", "b.py": "123456", "c.py": "123456"})
    by_count = filter_files(tmp_path, FilterLimits(max_files=2))
    assert set(kept(by_count)) == {"a.py", "b.py"}
    assert reasons(by_count) == {"c.py": "too many files"}

    by_bytes = filter_files(tmp_path, FilterLimits(max_total_bytes=12))
    assert set(kept(by_bytes)) == {"a.py", "b.py"}
    assert reasons(by_bytes) == {"c.py": "total size limit reached"}


@pytest.mark.parametrize(
    "data, encoding",
    [
        ("SELECT 'é';\n".encode("utf-8"), "utf-8"),
        ("SELECT 'é';\n".encode("utf-8-sig"), "utf-8-sig"),
        ("SELECT 'é';\n".encode("utf-16"), "utf-16"),
        (codecs.BOM_UTF32_LE + "SELECT 'é';\n".encode("utf-32-le"), "utf-32"),
        (codecs.BOM_UTF32_BE + "SELECT 'é';\n".encode("utf-32-be"), "utf-32"),
        ("SELECT 'é';\n".encode("cp1252"), "cp1252"),
    ],
    ids=["utf8", "utf8-bom", "utf16", "utf32-le", "utf32-be", "cp1252"],
)
def test_text_encodings_are_detected(tmp_path, data, encoding):
    (source,) = filter_files(make(tmp_path, {"a.sql": data})).files
    assert source.encoding == encoding
    assert (tmp_path / "a.sql").read_text(encoding=source.encoding) == "SELECT 'é';\n"


@pytest.mark.parametrize(
    "data",
    [
        ("-- AKIA" + "ABCDEFGHIJKLMNOP\n").encode("utf-16"),
        codecs.BOM_UTF32_LE + ("-- AKIA" + "ABCDEFGHIJKLMNOP\n").encode("utf-32-le"),
        codecs.BOM_UTF32_BE + ("-- AKIA" + "ABCDEFGHIJKLMNOP\n").encode("utf-32-be"),
    ],
    ids=["utf16", "utf32-le", "utf32-be"],
)
def test_a_secret_in_a_utf16_or_utf32_file_is_still_found(tmp_path, data):
    result = filter_files(make(tmp_path, {"a.sql": data}))
    assert reasons(result) == {"a.sql": "looks like it contains a secret"}


@pytest.mark.parametrize(
    "data",
    [
        b"MZ\x00\x01binary",
        b"\xff\xfe\x00",
        b"\xff\xfe\x00\x00\x41\x00",  # invalid UTF-32 LE (truncated)
        b"\xff\xfeA\x00\x00\x00",  # valid UTF-16 LE containing a NUL code unit
        b"\x81\x8d\x8f",
        bytes(b for b in range(1, 256) if b not in (0x81, 0x8D, 0x8F, 0x90, 0x9D)),
        b"\x01\x02\x03\xff\xfe",
    ],
)
def test_binary_content_with_a_source_extension_is_skipped(tmp_path, data):
    result = filter_files(make(tmp_path, {"a.py": data}))
    assert reasons(result) == {"a.py": "binary or unreadable text"}


def test_symlinks_are_not_followed(tmp_path):
    outside = make(tmp_path / "outside", {"private.py": "x\n"})
    repo = make(tmp_path / "repo", {"ok.py": "x\n"})
    try:
        (repo / "linked_dir").symlink_to(outside, target_is_directory=True)
        (repo / "linked.py").symlink_to(outside / "private.py")
    except OSError:
        pytest.skip("this account cannot create symlinks")

    result = filter_files(repo)

    assert kept(result) == {"ok.py": "python"}
    assert reasons(result) == {"linked_dir/": "symlink", "linked.py": "symlink"}


@pytest.mark.skipif(sys.platform != "win32", reason="junctions are Windows-specific")
def test_windows_junctions_are_not_followed(tmp_path):
    outside = make(tmp_path / "outside", {"private.py": "x\n"})
    repo = make(tmp_path / "repo", {"ok.py": "x\n"})
    junction = repo / "linked_dir"
    completed = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(junction), str(outside)],
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        pytest.skip("could not create junction")

    result = filter_files(repo)

    assert kept(result) == {"ok.py": "python"}
    assert reasons(result) == {"linked_dir/": "junction"}


def test_root_that_is_not_a_folder_is_an_error(tmp_path):
    with pytest.raises(ValueError):
        filter_files(tmp_path / "missing")

@pytest.mark.parametrize(
    "data", [b"int x;\r\n\x1a", b"const char *red = \"\x1b[31m\";\n"], ids=["ctrl-z", "esc"]
)
def test_control_characters_found_in_real_source_are_kept(tmp_path, data):
    result = filter_files(make(tmp_path, {"a.c": data}))
    assert kept(result) == {"a.c": "c"}


def test_compact_single_line_json_is_kept(tmp_path):
    content = '{"keywords": [' + '"x", ' * 200 + '"y"]}'
    result = filter_files(make(tmp_path, {"package.json": content}))
    assert kept(result) == {"package.json": "json"}