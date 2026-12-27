import json
import re
from dataclasses import dataclass
from urllib.parse import quote

from app.services.rag.context_builder import Source

# The model is not trusted with paths or line numbers. It only names source ids, and
# everything shown to the user is looked up from what we stored ourselves.

_INLINE_ID = re.compile(r"\s*\[\s*S\d+(?:\s*,\s*S\d+)*\s*\]")


class BadAnswer(ValueError):
    pass


@dataclass(frozen=True)
class Section:
    text: str
    source_ids: tuple[str, ...]


@dataclass(frozen=True)
class Citation:
    id: str
    file_path: str
    start_line: int
    end_line: int
    symbol: str | None
    url: str


def parse_answer(raw: str, sources: list[Source]) -> tuple[bool, list[Section]]:
    try:
        data = json.loads(raw)
        sufficient = data["sufficient"]
        items = [(item["text"], item["source_ids"]) for item in data["sections"]]
    except (ValueError, KeyError, TypeError) as exc:
        raise BadAnswer("The answer was not in the expected format.") from exc
    if not isinstance(sufficient, bool) or not all(
        isinstance(text, str) and isinstance(ids, list) for text, ids in items
    ):
        raise BadAnswer("The answer was not in the expected format.")

    known = {source.id for source in sources}
    sections = []
    for text, ids in items:
        # Ids we never sent are dropped. dict.fromkeys removes repeats and keeps order.
        valid = tuple(dict.fromkeys(i for i in ids if isinstance(i, str) and i in known))
        text = _INLINE_ID.sub("", text).strip()
        if text:
            sections.append(Section(text, valid))
    # An answer that cites nothing real cannot be checked, so it is not accepted.
    if sufficient and not any(section.source_ids for section in sections):
        raise BadAnswer("The answer cited no real source.")
    return sufficient, sections


def build_citations(
    sections: list[Section], sources: list[Source], repository: str, commit_sha: str
) -> list[Citation]:
    by_id = {source.id: source.hit for source in sources}
    cited = dict.fromkeys(i for section in sections for i in section.source_ids)
    result = []
    for source_id in cited:
        hit = by_id[source_id]
        # GitHub renders Markdown as a page, where line anchors only work in plain view.
        plain = "?plain=1" if hit.language == "markdown" else ""
        # The commit SHA, not a branch, so the link keeps pointing at these exact lines.
        url = (
            f"https://github.com/{repository}/blob/{commit_sha}/{quote(hit.file_path)}"
            f"{plain}#L{hit.start_line}-L{hit.end_line}"
        )
        symbol = ".".join(filter(None, (hit.parent, hit.symbol_name))) or None
        result.append(
            Citation(source_id, hit.file_path, hit.start_line, hit.end_line, symbol, url)
        )
    return result