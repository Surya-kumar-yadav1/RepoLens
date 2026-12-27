import json
from pathlib import Path

import pytest

from app.services.ingestion import chunker, parser
from app.services.ingestion.chunker import ChunkLimits, chunk_file, chunk_repository
from app.services.ingestion.file_filter import filter_files


def chunk(code: str, path: str = "a.py", language: str = "python", **limits):
    return chunk_file(code, path, language, ChunkLimits(**limits))[0]


def outline(chunks):
    return [(c.symbol_type, c.symbol_name, c.start_line, c.end_line) for c in chunks]


def assert_exact_lines(code: str, chunks):
    lines = code.split("\n")
    for c in chunks:
        assert c.content == "\n".join(lines[c.start_line - 1 : c.end_line])


PYTHON = '''import os

LIMIT = 10  # max rows
# Creates an appointment.
@router.post("/a")
async def create(data):
    def inner():
        return 1
    return inner()

class Store:
    """Keeps things."""
    size = 1

    # Saves one.
    def save(self, x):
        return x

    @property
    def total(self):
        return 1

if __name__ == "__main__":
    pass
'''


def test_python_functions_classes_methods_and_the_rest():
    chunks = chunk(PYTHON)
    assert outline(chunks) == [
        ("module", None, 1, 3),
        ("function", "create", 4, 9),  # with its comment and decorator, inner() stays inside
        ("class", "Store", 11, 13),
        ("method", "save", 15, 17),
        ("method", "total", 19, 21),
        ("module", None, 23, 24),
    ]
    assert_exact_lines(PYTHON, chunks)
    assert [c.parent for c in chunks] == [None, None, None, "Store", "Store", None]
    assert chunks[2].members == ("save", "total")


def test_every_line_with_content_is_in_exactly_one_chunk():
    covered = [n for c in chunk(PYTHON) for n in range(c.start_line, c.end_line + 1)]
    expected = [n for n, line in enumerate(PYTHON.split("\n"), 1) if line.strip()]
    assert len(covered) == len(set(covered))
    assert set(expected) <= set(covered)


def test_a_comment_separated_by_a_blank_line_is_not_attached():
    assert outline(chunk("# file header\n\ndef f():\n    pass\n")) == [
        ("module", None, 1, 1),
        ("function", "f", 3, 4),
    ]


def test_nested_classes_keep_their_full_parent_name():
    code = "class A:\n    class B:\n        def f(self):\n            pass\n"
    assert [(c.symbol_name, c.parent) for c in chunk(code)] == [
        ("A", None),
        ("B", "A"),
        ("f", "A.B"),
    ]


@pytest.mark.parametrize(
    "code, expected",
    [
        ("function f() {\n  return 1;\n}\n", ("function", "f")),
        ("export function f() {}\n", ("function", "f")),
        ("function* f() {}\n", ("function", "f")),
        ("const f = () => {\n  return 1;\n};\n", ("function", "f")),
        ("export const f = async function () {};\n", ("function", "f")),
        ("const f = React.memo(forwardRef((p, r) => null));\n", ("function", "f")),
        ("exports.f = async (req, res) => {};\n", ("function", "exports.f")),
        ("module.exports = function () {};\n", ("function", "module.exports")),
        ("export default () => null;\n", ("function", "default")),
        ("export default function () {}\n", ("function", "default")),
        ("router.get('/u', async (req, res) => {});\n", ("route", "GET /u")),
        ("app.post(\"/u\", auth, asyncHandler(async (q, s) => {}));\n", ("route", "POST /u")),
        ("class A {}\n", ("class", "A")),
        ("const total = items.map((x) => x);\n", ("module", None)),
        ("router.delete('/u', controller.remove);\n", ("module", None)),
        ("cache.get('key');\n", ("module", None)),
    ],
)
def test_javascript_definitions(code, expected):
    (only,) = chunk(code, "a.js", "javascript")
    assert (only.symbol_type, only.symbol_name) == expected


def test_typescript_types_class_fields_and_decorators():
    code = """interface Props { id: number }
type Id = number;
enum Role { Admin }
class App {
  state = 0;

  handle = () => {
    return 1;
  };

  @log
  render(): void {}
}
"""
    chunks = chunk(code, "a.ts", "typescript")
    assert outline(chunks) == [
        ("interface", "Props", 1, 1),
        ("type", "Id", 2, 2),
        ("enum", "Role", 3, 3),
        ("class", "App", 4, 5),
        ("method", "handle", 7, 9),
        ("method", "render", 11, 12),
    ]
    assert chunks[3].members == ("handle", "render")


def test_tsx_uses_the_tsx_grammar():
    code = "const A = () => {\n  return <div>hi</div>;\n};\n"
    chunks, had_error = chunk_file(code, "A.tsx", "typescript")
    assert outline(chunks) == [("function", "A", 1, 3)]
    assert not had_error


def test_broken_code_is_still_chunked_and_reported():
    code = "def ok():\n    pass\n\ndef broken(:\n    x = (\n"
    chunks, had_error = chunk_file(code, "a.py", "python")
    assert had_error
    assert ("function", "ok", 1, 2) in outline(chunks)
    assert "x = (" in "".join(c.content for c in chunks)


def test_a_parser_crash_falls_back_to_plain_pieces(monkeypatch):
    def crash(*args):
        raise RecursionError

    monkeypatch.setattr(parser, "parse", crash)
    chunks, had_error = chunk_file("def f():\n    pass\n", "a.py", "python")
    assert had_error
    assert outline(chunks) == [("block", None, 1, 2)]


def test_markdown_is_split_at_headings_but_not_inside_code_blocks():
    code = "intro\n# Title\n## Setup\n```bash\n# not a heading\n```\n### C#\ntext\n## Use ##\nmore\n"
    chunks = chunk(code, "README.md", "markdown")
    assert [(c.symbol_name, c.parent, c.start_line, c.end_line) for c in chunks] == [
        (None, None, 1, 1),
        ("Title", None, 2, 2),
        ("Setup", "Title", 3, 6),
        ("C#", "Title > Setup", 7, 8),
        ("Use", "Title", 9, 10),
    ]


def test_a_large_function_is_cut_between_statements_and_marked_as_parts():
    body = "".join(f"    value_{i} = compute(\n        {i}\n    )\n" for i in range(30))
    code = "def big():\n" + body
    chunks = chunk(code, max_chars=200)
    assert len(chunks) > 3
    assert_exact_lines(code, chunks)
    assert all(len(c.content) <= 200 and c.symbol_name == "big" for c in chunks)
    assert [c.part for c in chunks] == list(range(1, len(chunks) + 1))
    assert {c.total_parts for c in chunks} == {len(chunks)}
    # Every part after the first starts at a new statement, not in the middle of a call.
    assert all(c.content.lstrip().startswith("value_") for c in chunks[1:])
    # No overlap and no gap.
    assert all(a.end_line + 1 == b.start_line for a, b in zip(chunks, chunks[1:]))


def test_one_enormous_line_is_cut_by_characters():
    chunks = chunk("word " * 100, "a.md", "markdown", max_chars=120)
    assert [len(c.content) for c in chunks] == [120, 120, 120, 120, 20]
    assert {(c.start_line, c.end_line, c.total_parts) for c in chunks} == {(1, 1, 5)}


def test_other_languages_are_cut_at_sensible_places():
    sql = "SELECT a\nFROM t;\nSELECT b\nFROM u;\n"
    assert [c.content for c in chunk(sql, "q.sql", "sql", max_chars=28)] == [
        "SELECT a\nFROM t;",
        "SELECT b\nFROM u;",
    ]
    java = "class A {\n}\n\nclass B {\n}\n"
    assert [c.start_line for c in chunk(java, "A.java", "java", max_chars=16)] == [1, 4]


def test_empty_and_punctuation_only_pieces_are_dropped():
    assert chunk("\n\n   \n") == []
    assert [c.symbol_type for c in chunk("class A {\n  f() {}\n}\n", "a.js", "javascript")] == [
        "class",
        "method",
    ]


def test_form_feeds_do_not_shift_line_numbers():
    assert outline(chunk("x = 1\n\f\ndef f():\n    pass\n"))[-1] == ("function", "f", 3, 4)


def test_ids_are_unique_and_stable():
    first = [c.chunk_id for c in chunk(PYTHON)]
    assert first == [c.chunk_id for c in chunk(PYTHON)]
    assert len(set(first)) == len(first)
    other_file = [c.chunk_id for c in chunk(PYTHON, "b.py")]
    assert not set(first) & set(other_file)


def make(root: Path, files: dict) -> Path:
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode())
    return root


def test_reads_only_filtered_files_with_their_encoding(tmp_path):
    make(
        tmp_path,
        {
            "a.py": "def f():\r\n    pass\r\n".encode("utf-16"),
            "b.py": "x = 'é'\n".encode("cp1252"),
            ".env": "SECRET=1\n",
        },
    )
    result = chunk_repository(filter_files(tmp_path))
    assert [(c.file_path, c.content) for c in result.chunks] == [
        ("a.py", "def f():\n    pass"),
        ("b.py", "x = 'é'"),
    ]
    assert result.failed == () and not result.truncated


def test_one_unreadable_file_does_not_stop_the_others(tmp_path):
    filtered = filter_files(make(tmp_path, {"a.py": "x = 1\n", "b.py": "y = 2\n"}))
    (tmp_path / "a.py").unlink()
    result = chunk_repository(filtered)
    assert result.failed == ("a.py",)
    assert [c.file_path for c in result.chunks] == ["b.py"]


def test_chunk_limit_stops_and_says_so(tmp_path):
    filtered = filter_files(make(tmp_path, {"a.py": "x = 1\n", "b.py": "y = 2\n"}))
    result = chunk_repository(filtered, ChunkLimits(max_chunks=1))
    assert [c.file_path for c in result.chunks] == ["a.py"]
    assert result.truncated


def test_written_chunks_can_be_read_back(tmp_path):
    out = tmp_path / "chunks.jsonl"
    chunks = tuple(chunk("s = 'é\u2028'\n"))
    chunker.write_chunks(out, chunks, repository="o/r", commit_sha="abc")
    (line,) = out.read_text(encoding="utf-8").rstrip("\n").split("\n")
    record = json.loads(line)
    assert record["repository"] == "o/r" and record["commit_sha"] == "abc"
    assert record["content"] == "s = 'é\u2028'"
    assert record["file_path"] == "a.py" and record["start_line"] == 1


def test_a_comment_above_the_first_method_belongs_to_it():
    code = "class A:  # note\n    # Saves it.\n    @x\n    def save(self):\n        pass\n"
    assert outline(chunk(code)) == [("class", "A", 1, 1), ("method", "save", 2, 5)]


def test_a_file_too_big_for_the_chunk_limit_does_not_block_later_files(tmp_path):
    big = "def f():\n    pass\n" * 3
    filtered = filter_files(make(tmp_path, {"a.py": big, "b.py": "y = 2\n"}))
    result = chunk_repository(filtered, ChunkLimits(max_chunks=2))
    assert [c.file_path for c in result.chunks] == ["b.py"]
    assert result.truncated


def test_members_are_listed_once_and_capped():
    code = "class A {\n" + "".join(f"  x{i} = 1;\n  m{i}() {{}}\n" for i in range(150)) + "}\n"
    listed = [c.members for c in chunk(code, "a.js", "javascript") if c.members]
    assert [len(m) for m in listed] == [100]


def test_a_longer_fence_is_not_closed_by_a_shorter_one():
    code = "# T\n````md\n```\n# not a heading\n```\n````\n"
    assert [c.symbol_name for c in chunk(code, "a.md", "markdown")] == ["T"]


def test_ids_survive_a_line_added_above_and_copies_stay_apart():
    before = chunk("def f():\n    pass\n")
    after = chunk("import os\ndef f():\n    pass\n")
    assert before[-1].chunk_id == after[-1].chunk_id
    copies = chunk("def f():\n    pass\n\ndef f():\n    pass\n")
    assert len({c.chunk_id for c in copies}) == 2


def test_wrapper_comments_and_cache_keys():
    (wrapped,) = chunk("const f = memo(/* c */ () => null);\n", "a.js", "javascript")
    assert wrapped.symbol_name == "f"
    (other,) = chunk("cache.get('k', () => load());\n", "a.js", "javascript")
    assert other.symbol_type == "module"