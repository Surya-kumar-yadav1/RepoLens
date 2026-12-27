import sys

from app.core.chat_dependencies import make_llm
from app.core.config import get_settings
from app.core.search_dependencies import close_vector_store, get_vector_store, make_embedder
from app.services.ingestion.embedder import EmbeddingError
from app.services.ingestion.indexer import IndexingError, job_folder
from app.services.rag.generator import answer_question
from app.services.rag.llm import LLMError
from app.services.retrieval.vector_store import VectorStoreError


def main() -> int:
    if len(sys.argv) != 3:
        print('Usage: python -m scripts.ask <job_id> "your question"')
        return 2
    settings = get_settings()
    try:
        answer = answer_question(
            job_folder(settings.workspace_dir, sys.argv[1]),
            sys.argv[2],
            make_embedder(settings),
            get_vector_store(),
            make_llm(settings),
            limit=settings.chat_search_limit,
            max_context_chars=settings.max_context_chars,
        )
    except (EmbeddingError, IndexingError, LLMError, VectorStoreError) as exc:
        print(f"Error: {exc}")
        return 1
    finally:
        close_vector_store()
    for section in answer.sections:
        ids = f" [{', '.join(section.source_ids)}]" if section.source_ids else ""
        print(f"{section.text}{ids}\n")
    for c in answer.citations:
        print(f"{c.id}  {c.file_path}:{c.start_line}-{c.end_line}\n    {c.url}")
    return 0


if __name__ == "__main__":
    # The Windows console may not be UTF-8, and answers can contain any character.
    sys.stdout.reconfigure(errors="replace")
    sys.exit(main())