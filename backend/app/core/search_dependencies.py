import threading
from collections.abc import Iterator
from functools import lru_cache

from fastapi import Depends

from app.core.config import Settings, get_settings
from app.services.ingestion.embedder import GeminiEmbedder
from app.services.retrieval.vector_store import VectorStore


def get_embedder(settings: Settings = Depends(get_settings)) -> Iterator[GeminiEmbedder]:
    embedder = make_embedder(settings)
    try:
        yield embedder
    finally:
        embedder.close()


def make_embedder(settings: Settings) -> GeminiEmbedder:
    key = settings.gemini_api_key
    return GeminiEmbedder(
        key.get_secret_value() if key else None,
        settings.embedding_model,
        settings.embedding_dimensions,
    )


_store_lock = threading.Lock()


# One store for the whole process: local Qdrant locks its folder, so it cannot be opened
# twice. The lock stops two first requests from both trying.
def get_vector_store() -> VectorStore:
    with _store_lock:
        return _open_store()


@lru_cache
def _open_store() -> VectorStore:
    settings = get_settings()
    return VectorStore.open(
        url=settings.qdrant_url,
        path=settings.qdrant_path,
        model=settings.embedding_model,
        dimensions=settings.embedding_dimensions,
    )


def close_vector_store() -> None:
    # Closes local Qdrant cleanly, but only if it was ever opened.
    if _open_store.cache_info().currsize:
        _open_store().close()
        _open_store.cache_clear()