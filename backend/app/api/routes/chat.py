from dataclasses import asdict

from fastapi import APIRouter, Depends

from app.core.chat_dependencies import get_llm
from app.core.config import Settings, get_settings
from app.core.search_dependencies import get_embedder, get_vector_store
from app.schemas.chat import ChatRequest, ChatResponse
from app.services.ingestion.embedder import EmbeddingProvider
from app.services.ingestion.indexer import job_folder
from app.services.rag.generator import answer_question
from app.services.rag.llm import LLMProvider
from app.services.retrieval.vector_store import VectorStore

router = APIRouter(prefix="/api/repositories", tags=["chat"])


@router.post("/{job_id}/chat", response_model=ChatResponse)
def chat(
    job_id: str,
    payload: ChatRequest,
    settings: Settings = Depends(get_settings),
    embedder: EmbeddingProvider = Depends(get_embedder),
    store: VectorStore = Depends(get_vector_store),
    llm: LLMProvider = Depends(get_llm),
) -> ChatResponse:
    answer = answer_question(
        job_folder(settings.workspace_dir, job_id),
        payload.question,
        embedder,
        store,
        llm,
        limit=settings.chat_search_limit,
        max_context_chars=settings.max_context_chars,
    )
    return ChatResponse(**asdict(answer))