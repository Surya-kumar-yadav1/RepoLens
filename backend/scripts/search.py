import sys

from app.core.config import get_settings
from app.core.search_dependencies import close_vector_store, get_vector_store, make_embedder
from app.services.ingestion.embedder import EmbeddingError
from app.services.ingestion.indexer import IndexingError, job_folder, search_job
from app.services.retrieval.vector_store import VectorStoreError


def main() -> int:
    if len(sys.argv) != 3:
        print('Usage: python -m scripts.search <job_id> "your question"')
        return 2
    settings = get_settings()
    try:
        folder = job_folder(settings.workspace_dir, sys.argv[1])
        embedder = make_embedder(settings)
        hits = search_job(folder, sys.argv[2], embedder, get_vector_store())
    except (EmbeddingError, IndexingError, VectorStoreError) as exc:
        print(f"Error: {exc}")
        return 1
    finally:
        close_vector_store()
    for number, hit in enumerate(hits, start=1):
        name = ".".join(filter(None, (hit.parent, hit.symbol_name)))
        print(f"{number}. {hit.score:.3f}  {hit.file_path}:{hit.start_line}-{hit.end_line}  {name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())