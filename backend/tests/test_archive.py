import errno
import os
import stat
import struct
import zipfile
from pathlib import Path

import pytest

from app.services.ingestion import archive as archive_module
from app.services.ingestion.archive import (
    ArchiveError,
    ArchiveTooLarge,
    ExtractionLimits,
    InvalidArchive,
    UnsafeArchive,
    extract_archive,
)

WRAPPER = "owner-repo-abc1234"


class FakePosixOS:
    # Forces zipfile to behave as on POSIX even when tests run on Windows.
    sep = "/"
    altsep = None

    def __getattr__(self, name):
        return getattr(os, name)


class FakeWindowsOS:
    # Stands in for the `os` module inside zipfile only. On Windows, Python's zipfile rewrites
    # "\" to "/" in every name it reads, before our code sees it. Running each test with both
    # fakes proves our decisions do not depend on which OS the code runs on.
    sep = "\\"
    altsep = "/"

    def __getattr__(self, name):
        return getattr(os, name)


@pytest.fixture(autouse=True, params=["posix-zipfile", "windows-zipfile"])
def zipfile_flavour(request, monkeypatch):
    fake_os = FakePosixOS() if request.param == "posix-zipfile" else FakeWindowsOS()
    monkeypatch.setattr(zipfile, "os", fake_os)


def add(archive, name, data=b"", mode=None, compress=zipfile.ZIP_DEFLATED, create_system=3):
    # Build the entry by hand and set the name afterwards. ZipInfo rewrites "\" to "/" on
    # Windows when you pass the name to its constructor, which would hide the very cases
    # (backslash paths) we want to test, and make tests behave differently per OS.
    info = zipfile.ZipInfo("placeholder", date_time=(2020, 1, 1, 0, 0, 0))
    info.filename = name
    info.compress_type = compress
    info.create_system = create_system
    if mode is not None:
        info.external_attr = mode << 16
    archive.writestr(info, data)


def build_zip(path, entries, compress=zipfile.ZIP_DEFLATED):
    # entries: list of (name, data) or (name, data, mode)
    with zipfile.ZipFile(path, "w") as archive:
        for entry in entries:
            name, data, *rest = entry
            add(archive, name, data, rest[0] if rest else None, compress)
    return path


def central_directory_offsets(raw: bytes) -> list[int]:
    offsets, start = [], 0
    while (index := raw.find(b"PK\x01\x02", start)) != -1:
        offsets.append(index)
        start = index + 4
    return offsets


def everything_under(path):
    return sorted(str(p.relative_to(path)) for p in path.rglob("*"))


# ------------------------------------------------------------- normal archives


def test_extracts_files_and_removes_the_wrapper_folder(tmp_path):
    zip_path = build_zip(
        tmp_path / "repo.zip",
        [
            (f"{WRAPPER}/", b""),
            (f"{WRAPPER}/README.md", b"# Hello"),
            (f"{WRAPPER}/src/app.py", b"print(1)"),
            (f"{WRAPPER}/src/utils/helpers.py", b"x = 2"),
        ],
    )
    dest = tmp_path / "job" / "extracted"

    result = extract_archive(zip_path, dest)

    assert (dest / "README.md").read_text() == "# Hello"
    assert (dest / "src" / "app.py").read_text() == "print(1)"
    assert (dest / "src" / "utils" / "helpers.py").read_text() == "x = 2"
    assert not (dest / WRAPPER).exists()
    assert result.root == dest.resolve()
    assert result.wrapper_dir == WRAPPER
    assert result.files_extracted == 3
    assert result.bytes_extracted == len(b"# Hello") + len(b"print(1)") + len(b"x = 2")
    assert result.skipped == ()


def test_wrapper_is_kept_when_the_archive_has_top_level_files(tmp_path):
    zip_path = build_zip(tmp_path / "repo.zip", [("a.py", b"1"), ("src/b.py", b"2")])
    result = extract_archive(zip_path, tmp_path / "out")
    assert result.wrapper_dir is None
    assert (tmp_path / "out" / "a.py").exists()
    assert (tmp_path / "out" / "src" / "b.py").exists()


@pytest.mark.parametrize(
    "wrapper",
    [
        "facebook-react-0123abc",
        "Surya-kumar-yadav1-LifeCare-Hospital-0123456789abcdef0123456789abcdef01234567",
    ],
)
def test_github_style_wrapper_folders_are_removed(wrapper, tmp_path):
    zip_path = build_zip(tmp_path / "repo.zip", [(f"{wrapper}/src/a.py", b"1")])
    result = extract_archive(zip_path, tmp_path / "out")
    assert result.wrapper_dir == wrapper
    assert (tmp_path / "out" / "src" / "a.py").exists()


@pytest.mark.parametrize("folder", ["src", "owner-repo", "owner-repo-xyz1234", "owner-repo-abc12"])
def test_an_ordinary_single_folder_is_not_mistaken_for_the_wrapper(folder, tmp_path):
    zip_path = build_zip(
        tmp_path / "repo.zip", [(f"{folder}/app.py", b"1"), (f"{folder}/util.py", b"2")]
    )
    result = extract_archive(zip_path, tmp_path / "out")
    assert result.wrapper_dir is None
    assert (tmp_path / "out" / folder / "app.py").exists()


def test_dot_slash_prefix_is_not_treated_as_a_wrapper(tmp_path):
    zip_path = build_zip(tmp_path / "repo.zip", [("./a.py", b"1"), ("./b.py", b"2")])
    result = extract_archive(zip_path, tmp_path / "out")
    assert result.wrapper_dir is None
    assert result.files_extracted == 0
    assert len(result.skipped) == 2


def test_archive_with_only_a_wrapper_folder_extracts_nothing(tmp_path):
    zip_path = build_zip(tmp_path / "repo.zip", [(f"{WRAPPER}/", b"")])
    result = extract_archive(zip_path, tmp_path / "out")
    assert result.files_extracted == 0


def test_existing_empty_destination_is_accepted(tmp_path):
    zip_path = build_zip(tmp_path / "repo.zip", [(f"{WRAPPER}/a.py", b"1")])
    dest = tmp_path / "out"
    dest.mkdir()
    extract_archive(zip_path, dest)
    assert (dest / "a.py").exists()


def test_non_empty_destination_is_refused_and_left_alone(tmp_path):
    zip_path = build_zip(tmp_path / "repo.zip", [(f"{WRAPPER}/a.py", b"1")])
    dest = tmp_path / "out"
    dest.mkdir()
    (dest / "keep.txt").write_text("mine")
    with pytest.raises(ValueError):
        extract_archive(zip_path, dest)
    assert (dest / "keep.txt").read_text() == "mine"


def test_destination_that_is_a_file_is_refused(tmp_path):
    zip_path = build_zip(tmp_path / "repo.zip", [(f"{WRAPPER}/a.py", b"1")])
    dest = tmp_path / "out"
    dest.write_text("i am a file")
    with pytest.raises(ValueError):
        extract_archive(zip_path, dest)


def test_destination_path_that_leaves_no_room_for_repository_paths_is_refused(tmp_path):
    zip_path = build_zip(tmp_path / "repo.zip", [(f"{WRAPPER}/a.py", b"1")])
    dest = tmp_path / "out"
    limits = ExtractionLimits(max_path_chars=len(str(dest.resolve())) + 20)
    # A clear error up front, instead of quietly skipping every single file.
    with pytest.raises(ValueError, match="too long"):
        extract_archive(zip_path, dest, limits)
    assert not dest.exists()


def test_dots_inside_names_are_not_mistaken_for_traversal(tmp_path):
    zip_path = build_zip(
        tmp_path / "repo.zip",
        [(f"{WRAPPER}/v1..2/notes.txt", b"a"), (f"{WRAPPER}/..hidden.txt", b"b")],
    )
    result = extract_archive(zip_path, tmp_path / "out")
    assert result.files_extracted == 2
    assert result.skipped == ()


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits")
def test_extracted_files_never_get_executable_or_setuid_bits(tmp_path):
    zip_path = build_zip(
        tmp_path / "repo.zip",
        [(f"{WRAPPER}/run.sh", b"#!/bin/sh", stat.S_IFREG | 0o4755)],
    )
    extract_archive(zip_path, tmp_path / "out")
    mode = (tmp_path / "out" / "run.sh").stat().st_mode
    forbidden = stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH | stat.S_ISUID | stat.S_ISGID
    assert mode & forbidden == 0


# ------------------------------------------------------------------- Zip Slip


@pytest.mark.parametrize(
    "evil_name",
    [
        "../evil.txt",
        f"{WRAPPER}/../evil.txt",
        f"{WRAPPER}/../../evil.txt",
        f"{WRAPPER}/sub/../../../evil.txt",
        "..\\evil.txt",
        f"{WRAPPER}\\..\\..\\evil.txt",
        "/etc/evil.txt",
        "\\evil.txt",
        "C:\\evil.txt",
        "C:/evil.txt",
        "c:evil.txt",
        "../",
        f"{WRAPPER}/..",
        # Python cuts a name at the first null byte, hiding everything after it. Other tools
        # do not, so a null byte is treated as an attack no matter what follows it.
        f"{WRAPPER}/ok.txt\x00../../evil.txt",
        f"{WRAPPER}/a\x00b.txt",
    ],
)
def test_paths_that_escape_the_folder_are_refused_before_anything_is_written(evil_name, tmp_path):
    zip_path = build_zip(
        tmp_path / "repo.zip",
        [(f"{WRAPPER}/ok.txt", b"fine"), (evil_name, b"gotcha")],
    )
    dest = tmp_path / "job" / "extracted"

    with pytest.raises(UnsafeArchive):
        extract_archive(zip_path, dest)

    # Nothing was created: not the destination, not the good file, not anything outside.
    assert not dest.exists()
    assert not (tmp_path / "job" / "evil.txt").exists()
    assert not (tmp_path / "evil.txt").exists()
    assert everything_under(tmp_path) == ["repo.zip"]


# ------------------------------------------------------- symlinks, special files


def test_symlinks_are_skipped_and_cannot_be_used_to_write_outside(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    zip_path = build_zip(
        tmp_path / "repo.zip",
        [
            # A symlink named "link" pointing at a folder outside the destination...
            (f"{WRAPPER}/link", str(outside).encode(), stat.S_IFLNK | 0o777),
            # ...followed by a file "inside" it. A naive extractor would write into `outside`.
            (f"{WRAPPER}/link/evil.txt", b"gotcha"),
            (f"{WRAPPER}/ok.txt", b"fine"),
        ],
    )
    dest = tmp_path / "out"

    result = extract_archive(zip_path, dest)

    assert list(outside.iterdir()) == []
    assert [s.path for s in result.skipped] == ["link"]
    assert result.skipped[0].reason == "symlink"
    assert not (dest / "link").is_symlink()
    # The file lands inside the destination, in a normal folder named "link".
    assert (dest / "link" / "evil.txt").read_bytes() == b"gotcha"
    assert (dest / "ok.txt").exists()


def test_symlinks_made_on_macos_are_skipped_too(tmp_path):
    zip_path = tmp_path / "repo.zip"
    with zipfile.ZipFile(zip_path, "w") as archive:
        # Info-ZIP on macOS reports create_system 19 instead of 3.
        add(archive, f"{WRAPPER}/link", b"/etc/passwd", stat.S_IFLNK | 0o777, create_system=19)
        add(archive, f"{WRAPPER}/ok.txt", b"fine")
    result = extract_archive(zip_path, tmp_path / "out")
    assert [(s.path, s.reason) for s in result.skipped] == [("link", "symlink")]
    assert not (tmp_path / "out" / "link").exists()


def test_unix_mode_bits_are_ignored_for_archives_from_other_systems(tmp_path):
    zip_path = tmp_path / "repo.zip"
    with zipfile.ZipFile(zip_path, "w") as archive:
        # create_system 0 is DOS/Windows, where those bits mean nothing and may be garbage.
        add(archive, f"{WRAPPER}/a.txt", b"fine", stat.S_IFLNK | 0o777, create_system=0)
    result = extract_archive(zip_path, tmp_path / "out")
    assert result.files_extracted == 1
    assert result.skipped == ()


def test_special_files_are_skipped(tmp_path):
    zip_path = build_zip(
        tmp_path / "repo.zip",
        [
            (f"{WRAPPER}/pipe", b"", stat.S_IFIFO | 0o644),
            (f"{WRAPPER}/device", b"", stat.S_IFCHR | 0o644),
            (f"{WRAPPER}/ok.txt", b"fine"),
        ],
    )
    result = extract_archive(zip_path, tmp_path / "out")
    assert {s.path for s in result.skipped} == {"pipe", "device"}
    assert all("special file" in s.reason for s in result.skipped)
    assert result.files_extracted == 1


# --------------------------------------------------- names Windows cannot hold


@pytest.mark.parametrize(
    "bad_name",
    [
        "aux.txt",
        "CON",
        "nul.py",
        "com1.c",
        "LPT9.md",
        "file:stream.txt",
        "a<b.py",
        "a>b.py",
        'a"b.py',
        "a|b.py",
        "a?b.py",
        "a*b.py",
        "trailing.",
        "trailing ",
        "dir /file.py",
        "line\nbreak.py",
        "tab\there.py",
        "back\\slash.py",
        "dir\\",
    ],
)
def test_names_that_are_unsafe_on_windows_are_skipped_not_fatal(bad_name, tmp_path):
    zip_path = build_zip(
        tmp_path / "repo.zip",
        [(f"{WRAPPER}/{bad_name}", b"x"), (f"{WRAPPER}/ok.txt", b"fine")],
    )
    result = extract_archive(zip_path, tmp_path / "out")
    assert result.files_extracted == 1
    assert len(result.skipped) == 1
    assert (tmp_path / "out" / "ok.txt").exists()


def test_odd_path_components_are_skipped(tmp_path):
    zip_path = build_zip(
        tmp_path / "repo.zip",
        [
            (f"{WRAPPER}/a//b.txt", b"x"),
            (f"{WRAPPER}/./c.txt", b"x"),
            (f"{WRAPPER}/ok.txt", b"fine"),
        ],
    )
    result = extract_archive(zip_path, tmp_path / "out")
    assert result.files_extracted == 1
    assert len(result.skipped) == 2


def test_empty_entry_name_is_recorded_as_skipped(tmp_path):
    zip_path = build_zip(tmp_path / "repo.zip", [("", b"x"), ("ok.txt", b"fine")])
    result = extract_archive(zip_path, tmp_path / "out")
    assert result.files_extracted == 1
    assert [(s.path, s.reason) for s in result.skipped] == [("", "empty or '.' path component")]


@pytest.mark.parametrize(
    "long_name",
    [
        "a" * 300 + ".py",
        # 3 bytes each in UTF-8: short in characters, too long in bytes (Linux counts bytes).
        "\u20ac" * 90 + ".py",
        "\u00e9" * 128,
    ],
    ids=["ascii", "euro-signs", "e-acute"],
)
def test_names_longer_than_a_single_file_name_may_be_are_skipped(long_name, tmp_path):
    zip_path = build_zip(
        tmp_path / "repo.zip",
        [(f"{WRAPPER}/{long_name}", b"x"), (f"{WRAPPER}/ok.txt", b"fine")],
    )
    result = extract_archive(zip_path, tmp_path / "out")
    assert result.files_extracted == 1
    assert result.skipped[0].reason == "file or folder name too long"


def test_names_exactly_at_the_length_limit_are_kept(tmp_path):
    # 84 * 3 + 3 = 255 bytes in UTF-8, while only 87 UTF-16 units so it fits inside Windows MAX_PATH
    # even when tmp_path lives in a long directory.
    name = "\u20ac" * 84 + ".py"
    zip_path = build_zip(tmp_path / "repo.zip", [(f"{WRAPPER}/{name}", b"x")])
    dest = tmp_path / "out"
    result = extract_archive(zip_path, dest)
    assert result.files_extracted == 1
    assert (dest / name).exists()


def test_255_char_name_limit_in_planning():
    # A 255-char ASCII component cannot fit inside a real 240-char Windows dest path on disk,
    # so verify the exact 255-unit / 256-unit boundary directly in planning.
    assert archive_module._unportable_reason(("a" * 255,)) is None
    assert archive_module._unportable_reason(("a" * 256,)) == "file or folder name too long"
    assert archive_module._unportable_reason(("\u00e9" * 126 + ".py",)) is None
    assert archive_module._unportable_reason(("\u00e9" * 127 + ".py",)) == "file or folder name too long"


# ------------------------------------------------------------ collisions, length


def test_names_that_differ_only_by_case_do_not_overwrite_each_other(tmp_path):
    zip_path = build_zip(
        tmp_path / "repo.zip",
        [(f"{WRAPPER}/README.md", b"first"), (f"{WRAPPER}/readme.md", b"second")],
    )
    result = extract_archive(zip_path, tmp_path / "out")
    assert result.files_extracted == 1
    assert result.skipped[0].path == "readme.md"
    assert "duplicate" in result.skipped[0].reason
    assert (tmp_path / "out" / "README.md").read_bytes() == b"first"


@pytest.mark.filterwarnings("ignore:Duplicate name")
def test_repeated_identical_entry_is_extracted_once(tmp_path):
    zip_path = tmp_path / "repo.zip"
    with zipfile.ZipFile(zip_path, "w") as archive:
        add(archive, f"{WRAPPER}/a.txt", b"first")
        add(archive, f"{WRAPPER}/a.txt", b"second")
    result = extract_archive(zip_path, tmp_path / "out")
    assert result.files_extracted == 1
    assert (tmp_path / "out" / "a.txt").read_bytes() == b"first"


def test_a_name_cannot_be_both_a_file_and_a_folder(tmp_path):
    zip_path = build_zip(
        tmp_path / "repo.zip",
        [(f"{WRAPPER}/a", b"i am a file"), (f"{WRAPPER}/a/b.txt", b"i am inside a")],
    )
    result = extract_archive(zip_path, tmp_path / "out")
    assert (tmp_path / "out" / "a" / "b.txt").exists()
    assert [s.path for s in result.skipped] == ["a"]


def test_paths_that_would_be_too_long_are_skipped(tmp_path):
    dest = tmp_path / "out"
    # Room for 70 characters of repository path inside the destination.
    limits = ExtractionLimits(max_path_chars=len(str(dest.resolve())) + 71)
    zip_path = build_zip(
        tmp_path / "repo.zip",
        [(f"{WRAPPER}/" + "d" * 80 + "/file.py", b"x"), (f"{WRAPPER}/short.py", b"y")],
    )
    result = extract_archive(zip_path, dest, limits)
    assert result.files_extracted == 1
    assert "too long" in result.skipped[0].reason


def test_path_length_is_counted_the_way_windows_counts_it(tmp_path):
    dest = tmp_path / "out"
    limits = ExtractionLimits(max_path_chars=len(str(dest.resolve())) + 71)
    # 43 characters, which would fit in 70. But each emoji is two UTF-16 units on Windows,
    # so the path is really 83 long and does not fit.
    emoji_name = "\U0001f600" * 40 + ".py"
    zip_path = build_zip(
        tmp_path / "repo.zip",
        [(f"{WRAPPER}/{emoji_name}", b"x"), (f"{WRAPPER}/short.py", b"y")],
    )
    result = extract_archive(zip_path, dest, limits)
    assert result.files_extracted == 1
    assert result.skipped[0].reason == "path too long for Windows"


# ------------------------------------------------------------------ size limits


def test_oversized_file_is_skipped_and_the_rest_extracted(tmp_path):
    zip_path = build_zip(
        tmp_path / "repo.zip",
        [(f"{WRAPPER}/big.bin", b"x" * 500), (f"{WRAPPER}/small.txt", b"ok")],
    )
    result = extract_archive(zip_path, tmp_path / "out", ExtractionLimits(max_file_bytes=100))
    assert result.files_extracted == 1
    assert result.skipped[0].path == "big.bin"
    assert result.skipped[0].reason == "file too large"
    assert not (tmp_path / "out" / "big.bin").exists()


def test_too_many_entries_is_refused_before_writing(tmp_path):
    zip_path = build_zip(
        tmp_path / "repo.zip", [(f"{WRAPPER}/f{i}.txt", b"x") for i in range(10)]
    )
    dest = tmp_path / "out"
    with pytest.raises(ArchiveTooLarge):
        extract_archive(zip_path, dest, ExtractionLimits(max_entries=5))
    assert not dest.exists()


def refuse_to_write(monkeypatch):
    # Swaps the writer for one that fails the test if it is ever reached, proving the archive
    # was rejected during planning, before a single file was created.
    def fail(*args, **kwargs):
        raise AssertionError("files were being written")

    monkeypatch.setattr(archive_module, "_write_files", fail)


def test_declared_total_over_limit_is_refused_before_writing(tmp_path, monkeypatch):
    refuse_to_write(monkeypatch)
    zip_path = build_zip(
        tmp_path / "repo.zip", [(f"{WRAPPER}/f{i}.bin", b"x" * 500) for i in range(3)]
    )
    dest = tmp_path / "out"
    with pytest.raises(ArchiveTooLarge):
        extract_archive(zip_path, dest, ExtractionLimits(max_total_bytes=1000))
    assert not dest.exists()


def test_highly_compressed_zip_bomb_is_refused(tmp_path, monkeypatch):
    refuse_to_write(monkeypatch)
    # 20 MB of zeros squeezes into a few KB. The download limit would never notice it.
    zip_path = build_zip(tmp_path / "bomb.zip", [(f"{WRAPPER}/zeros.bin", b"\0" * (20 * 1024 * 1024))])
    assert zip_path.stat().st_size < 100 * 1024
    dest = tmp_path / "out"
    with pytest.raises(ArchiveTooLarge):
        extract_archive(zip_path, dest, ExtractionLimits(max_total_bytes=5 * 1024 * 1024))
    assert not dest.exists()


@pytest.mark.parametrize(
    "tight_limits",
    [
        ExtractionLimits(max_file_bytes=100, max_total_bytes=10_000),
        ExtractionLimits(max_file_bytes=10_000, max_total_bytes=100),
    ],
    ids=["per-file cap", "total cap"],
)
def test_byte_counter_stops_writing_even_if_planning_let_the_archive_through(tmp_path, tight_limits):
    # Sizes inside an archive are only claims. This runs the writer directly, with a plan that
    # passed planning under generous limits, to prove the counter itself enforces the caps.
    zip_path = build_zip(
        tmp_path / "repo.zip",
        [(f"{WRAPPER}/a.bin", b"x" * 80), (f"{WRAPPER}/b.bin", b"y" * 150)],
    )
    root = (tmp_path / "out").resolve()
    root.mkdir()
    with zipfile.ZipFile(zip_path) as archive:
        plan, _, _ = archive_module._make_plan(archive.infolist(), root, ExtractionLimits())
        with pytest.raises(ArchiveTooLarge):
            archive_module._write_files(archive, plan, root, tight_limits)


def test_bomb_made_of_many_files_that_individually_pass_is_refused(tmp_path):
    zip_path = build_zip(
        tmp_path / "bomb.zip",
        [(f"{WRAPPER}/part{i}.bin", b"\0" * 1_000_000) for i in range(10)],
    )
    with pytest.raises(ArchiveTooLarge):
        extract_archive(zip_path, tmp_path / "out", ExtractionLimits(max_total_bytes=5_000_000))


# --------------------------------------------- broken, lying and encrypted archives


def test_file_that_is_not_a_zip_is_reported_clearly(tmp_path):
    bad = tmp_path / "repo.zip"
    bad.write_bytes(b"this is not a zip file")
    with pytest.raises(InvalidArchive):
        extract_archive(bad, tmp_path / "out")
    assert not (tmp_path / "out").exists()


def make_zip_with_lying_header(tmp_path, compress):
    zip_path = build_zip(
        tmp_path / "repo.zip",
        [(f"{WRAPPER}/a.txt", b"first file is fine"), (f"{WRAPPER}/b.txt", b"b" * 1000)],
        compress=compress,
    )
    raw = bytearray(zip_path.read_bytes())
    second_entry = central_directory_offsets(bytes(raw))[1]
    # The central directory says b.txt is 10 bytes, but 1000 bytes are actually stored.
    struct.pack_into("<I", raw, second_entry + 24, 10)
    zip_path.write_bytes(bytes(raw))
    return zip_path


@pytest.mark.parametrize("compress", [zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED], ids=["stored", "deflated"])
@pytest.mark.parametrize("pre_created", [False, True], ids=["dest-absent", "dest-pre-created"])
def test_header_that_lies_about_size_is_caught_and_destination_restored(tmp_path, compress, pre_created):
    zip_path = make_zip_with_lying_header(tmp_path, compress)
    dest = tmp_path / "out"
    if pre_created:
        dest.mkdir()

    with pytest.raises(InvalidArchive):
        extract_archive(zip_path, dest)

    # a.txt was already written when b.txt failed, so this proves the cleanup ran. The
    # destination ends up exactly as it was found: absent, or an empty folder.
    assert dest.exists() == pre_created
    if pre_created:
        assert list(dest.iterdir()) == []


def test_a_name_flagged_as_utf8_that_is_not_valid_utf8_is_reported_as_damaged(tmp_path):
    zip_path = build_zip(tmp_path / "repo.zip", [(f"{WRAPPER}/\u00e9.py", b"x")])
    raw = zip_path.read_bytes()
    assert "\u00e9".encode() in raw
    zip_path.write_bytes(raw.replace("\u00e9".encode(), b"\xff\xfe"))

    with pytest.raises(InvalidArchive) as info:
        extract_archive(zip_path, tmp_path / "out")
    assert isinstance(info.value.__cause__, UnicodeDecodeError)


def test_corrupt_deflated_data_is_reported_as_damaged_and_cleaned_up(tmp_path):
    zip_path = build_zip(
        tmp_path / "repo.zip",
        [(f"{WRAPPER}/a.txt", b"first file"), (f"{WRAPPER}/b.txt", b"hello world " * 500)],
        compress=zipfile.ZIP_DEFLATED,
    )
    with zipfile.ZipFile(zip_path) as archive:
        entry = archive.infolist()[1]
        offset = entry.header_offset + 30 + len(entry.orig_filename)
    raw = bytearray(zip_path.read_bytes())
    raw[offset + 10] ^= 0xFF
    raw[offset + 11] ^= 0xFF
    zip_path.write_bytes(bytes(raw))

    dest = tmp_path / "out"
    with pytest.raises(InvalidArchive):
        extract_archive(zip_path, dest)
    assert not dest.exists()


@pytest.mark.parametrize(
    "compress",
    [
        zipfile.ZIP_BZIP2,
        zipfile.ZIP_LZMA,
        *([zipfile.ZIP_ZSTANDARD] if hasattr(zipfile, "ZIP_ZSTANDARD") else []),
    ],
)
def test_unbounded_compression_methods_are_rejected_before_writing(compress, tmp_path, monkeypatch):
    refuse_to_write(monkeypatch)
    zip_path = build_zip(
        tmp_path / "repo.zip",
        [(f"{WRAPPER}/a.txt", b"hello world " * 200)],
        compress=compress,
    )
    dest = tmp_path / "out"
    with pytest.raises(InvalidArchive):
        extract_archive(zip_path, dest)
    assert not dest.exists()


def test_negative_header_offset_from_crafted_eocd_is_rejected_before_writing(tmp_path, monkeypatch):
    refuse_to_write(monkeypatch)
    zip_path = build_zip(tmp_path / "repo.zip", [(f"{WRAPPER}/a.txt", b"hello")])
    raw = bytearray(zip_path.read_bytes())
    eocd = raw.rfind(b"PK\x05\x06")
    struct.pack_into("<I", raw, eocd + 16, 5000)
    zip_path.write_bytes(bytes(raw))

    dest = tmp_path / "out"
    with pytest.raises(InvalidArchive):
        extract_archive(zip_path, dest)
    assert not dest.exists()


def test_oversized_zip64_header_offset_is_rejected_before_writing(tmp_path, monkeypatch):
    refuse_to_write(monkeypatch)
    zip_path = build_zip(tmp_path / "repo.zip", [(f"{WRAPPER}/a.txt", b"hello")])
    raw = bytearray(zip_path.read_bytes())
    cd = raw.find(b"PK\x01\x02")
    eocd = raw.rfind(b"PK\x05\x06")
    cd_bytes = bytearray(raw[cd:eocd])
    struct.pack_into("<I", cd_bytes, 42, 0xFFFFFFFF)
    extra = struct.pack("<HHQ", 0x0001, 8, 0xFFFFFFFFFFFFFFFF)
    fn_len, ex_len, _ = struct.unpack_from("<HHH", cd_bytes, 28)
    struct.pack_into("<H", cd_bytes, 30, ex_len + len(extra))
    insert_at = 46 + fn_len + ex_len
    new_cd = bytes(cd_bytes[:insert_at]) + extra + bytes(cd_bytes[insert_at:])
    new_eocd = bytearray(raw[eocd:])
    struct.pack_into("<I", new_eocd, 12, len(new_cd))
    zip_path.write_bytes(bytes(raw[:cd]) + new_cd + bytes(new_eocd))

    dest = tmp_path / "out"
    with pytest.raises(InvalidArchive):
        extract_archive(zip_path, dest)
    assert not dest.exists()


def test_disk_errors_while_writing_are_not_blamed_on_the_archive(tmp_path, monkeypatch):
    zip_path = build_zip(tmp_path / "repo.zip", [(f"{WRAPPER}/a.txt", b"hello")])

    class FullDisk:
        def __enter__(self):
            return self

        def __exit__(self, *exc_info):
            return False

        def write(self, data):
            raise OSError(errno.ENOSPC, "No space left on device")

    real_open = Path.open

    def fake_open(self, mode="r", *args, **kwargs):
        if mode == "xb":
            return FullDisk()
        return real_open(self, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", fake_open)

    dest = tmp_path / "out"
    with pytest.raises(OSError) as info:
        extract_archive(zip_path, dest)
    assert not isinstance(info.value, ArchiveError)
    assert info.value.errno == errno.ENOSPC
    assert not dest.exists()


@pytest.mark.parametrize("flag", [0x1, 0x20, 0x40], ids=["encrypted", "patched-data", "strong-encryption"])
def test_entries_python_cannot_read_are_skipped_not_fatal(tmp_path, flag):
    zip_path = build_zip(
        tmp_path / "repo.zip",
        [(f"{WRAPPER}/secret.txt", b"hidden"), (f"{WRAPPER}/ok.txt", b"fine")],
    )
    raw = bytearray(zip_path.read_bytes())
    first_entry = central_directory_offsets(bytes(raw))[0]
    (flags,) = struct.unpack_from("<H", raw, first_entry + 8)
    struct.pack_into("<H", raw, first_entry + 8, flags | flag)
    zip_path.write_bytes(bytes(raw))

    result = extract_archive(zip_path, tmp_path / "out")
    assert [(s.path, s.reason) for s in result.skipped] == [
        ("secret.txt", "encrypted or specially packed entry")
    ]
    assert result.files_extracted == 1
    assert (tmp_path / "out" / "ok.txt").exists()