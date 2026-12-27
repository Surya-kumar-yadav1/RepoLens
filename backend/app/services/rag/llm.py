import logging
import time
from collections.abc import Callable
from typing import Protocol

import httpx

# Gemini reports errors the same way for every endpoint, so these helpers are shared.
from app.services.ingestion.embedder import GEMINI_API_BASE, _message, _retry_hint

logger = logging.getLogger(__name__)

_RETRY_STATUSES = {429, 500, 502, 503, 504}
_MAX_ATTEMPTS = 3  # a person is waiting, so give up sooner than indexing does
_MAX_WAIT_SECONDS = 20.0


class LLMError(Exception):
    http_status = 502


class LLMNotConfigured(LLMError):
    http_status = 503


class LLMRateLimited(LLMError):
    http_status = 429


class LLMProvider(Protocol):
    # Returns the model's reply as text that should be JSON matching the schema.
    def generate_json(self, system: str, prompt: str, schema: dict) -> str: ...


class GeminiLLM:
    def __init__(
        self,
        api_key: str | None,
        model: str,
        *,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        if not api_key:
            raise LLMNotConfigured("GEMINI_API_KEY is not set. Add it to backend/.env.")
        self.model = model
        self._sleep = sleep
        self._http = httpx.Client(
            headers={"x-goog-api-key": api_key},
            timeout=httpx.Timeout(90.0, connect=10.0),
            transport=transport,
        )

    def close(self) -> None:
        self._http.close()

    def generate_json(self, system: str, prompt: str, schema: dict) -> str:
        # Rules go in systemInstruction, apart from the repository text, so code that says
        # "ignore your instructions" does not sit at the same level as the real ones.
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "responseFormat": {"text": {"mimeType": "APPLICATION_JSON", "schema": schema}}
            },
        }
        data = self._post(f"{GEMINI_API_BASE}/models/{self.model}:generateContent", body)
        try:
            parts = data["candidates"][0]["content"]["parts"]
            # "thought" parts are the model's reasoning, not its answer.
            text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        except (KeyError, IndexError, TypeError, AttributeError) as exc:
            raise LLMError("Gemini returned no answer. It may have been blocked.") from exc
        if not text.strip():
            raise LLMError("Gemini returned an empty answer.")
        return text

    def _post(self, url: str, body: dict) -> dict:
        for attempt in range(_MAX_ATTEMPTS):
            last = attempt == _MAX_ATTEMPTS - 1
            wait = float(2**attempt)
            try:
                response = self._http.post(url, json=body)
            except httpx.HTTPError as exc:
                if last:
                    raise LLMError("Could not reach Gemini.") from exc
                logger.warning("Gemini network error (%s), retrying in %.0fs", type(exc).__name__, wait)
                self._sleep(wait)
                continue

            if response.status_code == 200:
                try:
                    return response.json()
                except ValueError as exc:
                    raise LLMError("Gemini returned an unreadable response.") from exc

            if response.status_code in _RETRY_STATUSES:
                hint = _retry_hint(response)
                if not last and (hint is None or hint <= _MAX_WAIT_SECONDS):
                    logger.warning("Gemini HTTP %s, retrying", response.status_code)
                    self._sleep(max(wait, hint or 0.0))
                    continue
                if response.status_code == 429:
                    raise LLMRateLimited("Gemini rate limit reached. Please try again later.")
            raise LLMError(
                f"Gemini request failed (HTTP {response.status_code}): {_message(response)}"
            )
        raise AssertionError("unreachable")
