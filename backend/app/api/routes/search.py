from dataclasses import asdict

from fastapi import APIRouter, Depends

from app.core.config import Settings, get_settings
from app.core.search_dependencies import get_embedder, get_vector_store
from app.schemas.search import IndexResponse, SearchRequest, SearchResponse, SearchResult
from app.services.ingestion.embedder import EmbeddingProvider
from app.services.ingestion.indexer import index_job, job_folder, search_job
from app.services.retrieval.vector_store import VectorStore

router = APIRouter(prefix="/api/repositories", tags=["search"])


# Plain "def" so these slow calls run in worker threads and do not freeze the server.
# Indexing still holds the request open until it finishes. A background job is Milestone 6.
@router.post("/{job_id}/index", response_model=IndexResponse)
def index_repository(
    job_id: str,
    settings: Settings = Depends(get_settings),
    embedder: EmbeddingProvider = Depends(get_embedder),
    store: VectorStore = Depends(get_vector_store),
) -> IndexResponse:
    folder = job_folder(settings.workspace_dir, job_id)
    result = index_job(folder, embedder, store, settings.embedding_batch_size)
    values = asdict(result.info)
    # The collection name is an internal detail.
    del values["collection"]
    return IndexResponse(job_id=job_id, embedded=result.embedded, reused=result.reused, **values)


@router.post("/{job_id}/search", response_model=SearchResponse)
def search_repository(
    job_id: str,
    payload: SearchRequest,
    settings: Settings = Depends(get_settings),
    embedder: EmbeddingProvider = Depends(get_embedder),
    store: VectorStore = Depends(get_vector_store),
) -> SearchResponse:
    folder = job_folder(settings.workspace_dir, job_id)
    hits = search_job(folder, payload.query, embedder, store, payload.limit)
    # SearchResult has no chunk_id or language, and Pydantic ignores the extra fields.
    return SearchResponse(results=[SearchResult(**asdict(hit)) for hit in hits])