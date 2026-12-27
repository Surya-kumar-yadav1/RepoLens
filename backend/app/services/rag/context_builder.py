from dataclasses import dataclass

from app.services.retrieval.vector_store import SearchHit


@dataclass(frozen=True)
class Source:
    id: str  # S1, S2, ... The model cites these and never types a path itself.
    hit: SearchHit


def build_context(hits: list[SearchHit], max_chars: int) -> list[Source]:
    # Hits arrive best first. A chunk goes in whole or not at all, because a trimmed chunk
    # would no longer match its line numbers. A smaller one further down may still fit.
    sources: list[Source] = []
    used = 0
    for hit in hits:
        if used + len(hit.content) > max_chars:
            continue
        used += len(hit.content)
        sources.append(Source(f"S{len(sources) + 1}", hit))
    return sources