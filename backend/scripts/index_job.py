import sys

from app.core.config import get_settings
from app.core.search_dependencies import close_vector_store, get_vector_store, make_embedder
from app.services.ingestion.embedder import EmbeddingError
from app.services.ingestion.indexer import IndexingError, index_job, job_folder
from app.services.retrieval.vector_store import VectorStoreError


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: python -m scripts.index_job <job_id>")
        return 2
    settings = get_settings()
    try:
        folder = job_folder(settings.workspace_dir, sys.argv[1])
        embedder = make_embedder(settings)
        result = index_job(folder, embedder, get_vector_store(), settings.embedding_batch_size)
    except (EmbeddingError, IndexingError, VectorStoreError) as exc:
        print(f"Error: {exc}")
        return 1
    finally:
        close_vector_store()
    info = result.info
    print(f"{info.repository} @ {info.commit_sha[:7]}: {info.chunk_count} chunks")
    print(f"  embedded {result.embedded}, reused {result.reused}")
    print(f"  {info.embedding_model}, {info.dimensions} dimensions")
    return 0


if __name__ == "__main__":
    sys.exit(main())