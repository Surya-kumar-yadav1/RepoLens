from collections.abc import Iterator

from fastapi import Depends

from app.core.config import Settings, get_settings
from app.services.rag.llm import GeminiLLM


def make_llm(settings: Settings) -> GeminiLLM:
    key = settings.gemini_api_key
    return GeminiLLM(key.get_secret_value() if key else None, settings.llm_model)


def get_llm(settings: Settings = Depends(get_settings)) -> Iterator[GeminiLLM]:
    llm = make_llm(settings)
    try:
        yield llm
    finally:
        llm.close()