import json
import logging
from dataclasses import dataclass
from pathlib import Path

from app.services.ingestion.embedder import EmbeddingProvider
from app.services.ingestion.indexer import search_job
from app.services.rag.citations import BadAnswer, Citation, Section, build_citations, parse_answer
from app.services.rag.context_builder import build_context
from app.services.rag.llm import LLMError, LLMProvider
from app.services.rag.prompts import ANSWER_SCHEMA, SYSTEM_PROMPT, build_prompt
from app.services.retrieval.vector_store import VectorStore

logger = logging.getLogger(__name__)

NOT_ENOUGH = "The indexed code does not contain enough evidence to answer this."


@dataclass(frozen=True)
class Answer:
    sufficient: bool
    sections: list[Section]
    citations: list[Citation]


def answer_question(
    folder: Path,
    question: str,
    embedder: EmbeddingProvider,
    store: VectorStore,
    llm: LLMProvider,
    *,
    limit: int = 8,
    max_context_chars: int = 30_000,
) -> Answer:
    hits = search_job(folder, question, embedder, store, limit)
    sources = build_context(hits, max_context_chars)
    refusal = Answer(False, [Section(NOT_ENOUGH, ())], [])
    # With no evidence there is nothing to ask the model about.
    if not sources:
        return refusal

    prompt = build_prompt(question, sources)
    # Two tries: a malformed reply is usually a one-off.
    for attempt in (1, 2):
        try:
            sufficient, sections = parse_answer(
                llm.generate_json(SYSTEM_PROMPT, prompt, ANSWER_SCHEMA), sources
            )
            break
        except BadAnswer as exc:
            logger.warning("Rejected model answer (try %d): %s", attempt, exc)
    else:
        raise LLMError("The model did not give an answer that could be verified. Try again.")

    if not sufficient:
        return refusal
    # search_job succeeded, so index.json exists.
    info = json.loads((folder / "index.json").read_text(encoding="utf-8"))
    citations = build_citations(sections, sources, info["repository"], info["commit_sha"])
    return Answer(True, sections, citations)