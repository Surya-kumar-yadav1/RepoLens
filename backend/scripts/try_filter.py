import sys
from collections import Counter
from pathlib import Path

from app.services.ingestion.file_filter import filter_files

_MAX_KEPT_SHOWN = 50
_MAX_SKIPPED_EXAMPLES = 10


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: python -m scripts.try_filter path\\to\\extracted")
        return 2

    root = Path(sys.argv[1])
    if not root.is_dir():
        print(f"Error: {root} is not a folder.")
        return 2

    try:
        result = filter_files(root)
    except (ValueError, OSError) as exc:
        print(f"Error: {exc}")
        return 1

    print(f"Kept {len(result.files)} files")
    for language, count in Counter(f.language for f in result.files).most_common():
        print(f"  {language}: {count}")
    for source in result.files[:_MAX_KEPT_SHOWN]:
        suffix = "" if source.encoding == "utf-8" else f" [{source.encoding}]"
        print(f"  + {source.path}{suffix}")
    if len(result.files) > _MAX_KEPT_SHOWN:
        print(f"  ... and {len(result.files) - _MAX_KEPT_SHOWN} more")

    # Grouped by reason, so a wrongly skipped kind of file is easy to notice.
    print(f"\nSkipped {len(result.skipped)} paths")
    for reason, count in Counter(s.reason for s in result.skipped).most_common():
        print(f"  {reason}: {count}")
        examples = [s.path for s in result.skipped if s.reason == reason]
        for path in examples[:_MAX_SKIPPED_EXAMPLES]:
            print(f"    - {path}")
        if len(examples) > _MAX_SKIPPED_EXAMPLES:
            print(f"    ... and {len(examples) - _MAX_SKIPPED_EXAMPLES} more")
    return 0


if __name__ == "__main__":
    sys.exit(main())