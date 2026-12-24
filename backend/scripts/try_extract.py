import sys
from pathlib import Path

from app.services.ingestion.archive import ArchiveError, extract_archive


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: python -m scripts.try_extract path\\to\\repo.zip")
        return 2

    zip_path = Path(sys.argv[1])
    if not zip_path.is_file():
        print(f"Error: {zip_path} is not a file.")
        return 2

    # The files go into an "extracted" folder next to the zip.
    dest = zip_path.parent / "extracted"

    try:
        result = extract_archive(zip_path, dest)
    except ValueError as exc:
        # Bad destination: it already has files in it, or its path is too long.
        print(f"Error: {exc} ({dest})")
        return 1
    except ArchiveError as exc:
        print(f"Error: {exc}")
        return 1

    print(f"Extracted {result.files_extracted} files ({result.bytes_extracted:,} bytes) into {result.root}")
    if result.wrapper_dir:
        print(f"Removed GitHub's wrapper folder: {result.wrapper_dir}")
    print(f"Skipped {len(result.skipped)} entries")
    for entry in result.skipped[:20]:
        print(f"  {entry.path}: {entry.reason}")
    if len(result.skipped) > 20:
        print(f"  ... and {len(result.skipped) - 20} more")
    return 0


if __name__ == "__main__":
    sys.exit(main())