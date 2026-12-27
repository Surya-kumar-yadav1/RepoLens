import logging
import time
from collections.abc import Callable, Sequence
from typing import Protocol

import httpx

logger = logging.getLogger(__name__)

# A constant, not a setting, so no config value can send the API key to another host.
GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta"
# Gemini accepts at most this many texts in one batch request.
MAX_BATCH = 100
_RETRY_STATUSES = {429, 500, 502, 503, 504}
_MAX_ATTEMPTS = 5
# A longer wait than this means a daily quota, so failing now is kinder than sleeping.
_MAX_WAIT_SECONDS = 60.0


class EmbeddingError(Exception):
    http_status = 502


class EmbeddingNotConfigured(EmbeddingError):
    http_status = 503


class EmbeddingRateLimited(EmbeddingError):
    http_status = 429


class EmbeddingProvider(Protocol):
    # The rest of the app depends only on this, so the provider can be swapped or faked.
    model: str
    dimensions: int

    # Each document is (title, text).
    def embed_documents(self, documents: Sequence[tuple[str, str]]) -> list[list[float]]: ...

    def embed_query(self, query: str) -> list[float]: ...


class GeminiEmbedder:
    def __init__(
        self,
        api_key: str | None,
        model: str,
        dimensions: int,
        *,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        if not api_key:
            raise EmbeddingNotConfigured("GEMINI_API_KEY is not set. Add it to backend/.env.")
        self.model = model
        self.dimensions = dimensions
        self._sleep = sleep
        # The key goes in a header, never in the URL, because URLs end up in logs.
        self._http = httpx.Client(
            headers={"x-goog-api-key": api_key},
            timeout=httpx.Timeout(30.0, connect=10.0),
            transport=transport,
        )

    def close(self) -> None:
        self._http.close()

    def embed_documents(self, documents: Sequence[tuple[str, str]]) -> list[list[float]]:
        # gemini-embedding-2 takes the task as a prefix in the text. Documents and queries
        # have different prefixes because a question and the code answering it look unalike.
        texts = [f"title: {title or 'none'} | text: {text}" for title, text in documents]
        vectors: list[list[float]] = []
        for start in range(0, len(texts), MAX_BATCH):
            vectors.extend(self._embed(texts[start : start + MAX_BATCH]))
        return vectors

    def embed_query(self, query: str) -> list[float]:
        return self._embed([f"task: code retrieval | query: {query}"])[0]

    def _embed(self, texts: list[str]) -> list[list[float]]:
        # One request object per text. Several parts in one content would be merged by this
        # model into a single vector.
        body = {
            "requests": [
                {
                    "model": f"models/{self.model}",
                    "content": {"parts": [{"text": text}]},
                    "outputDimensionality": self.dimensions,
                }
                for text in texts
            ]
        }
        data = self._post(f"{GEMINI_API_BASE}/models/{self.model}:batchEmbedContents", body)
        try:
            vectors = [item["values"] for item in data["embeddings"]]
        except (KeyError, TypeError) as exc:
            raise EmbeddingError("Gemini returned an unexpected response.") from exc
        # A short answer would pair vectors with the wrong chunks, so check both sizes.
        if len(vectors) != len(texts) or any(len(v) != self.dimensions for v in vectors):
            raise EmbeddingError("Gemini returned the wrong number or size of vectors.")
        return vectors

    def _post(self, url: str, body: dict) -> dict:
        for attempt in range(_MAX_ATTEMPTS):
            last = attempt == _MAX_ATTEMPTS - 1
            # 1, 2, 4, 8 seconds: back off harder the longer the trouble lasts.
            wait = float(2**attempt)
            try:
                response = self._http.post(url, json=body)
            except httpx.HTTPError as exc:
                if last:
                    raise EmbeddingError("Could not reach Gemini.") from exc
                logger.warning("Gemini network error (%s), retrying in %.0fs", type(exc).__name__, wait)
                self._sleep(wait)
                continue

            if response.status_code == 200:
                try:
                    return response.json()
                except ValueError as exc:
                    raise EmbeddingError("Gemini returned an unreadable response.") from exc

            if response.status_code in _RETRY_STATUSES:
                hint = _retry_hint(response)
                if not last and (hint is None or hint <= _MAX_WAIT_SECONDS):
                    wait = max(wait, hint or 0.0)
                    logger.warning("Gemini HTTP %s, retrying in %.0fs", response.status_code, wait)
                    self._sleep(wait)
                    continue
                if response.status_code == 429:
                    raise EmbeddingRateLimited(
                        "Gemini rate limit reached. Index again later; finished batches are kept."
                    )
            raise EmbeddingError(
                f"Gemini request failed (HTTP {response.status_code}): {_message(response)}"
            )
        raise AssertionError("unreachable")


def _error(response: httpx.Response) -> dict:
    try:
        error = response.json()["error"]
    except (ValueError, KeyError, TypeError):
        return {}
    return error if isinstance(error, dict) else {}


def _message(response: httpx.Response) -> str:
    return str(_error(response).get("message", "no details"))[:200]


def _retry_hint(response: httpx.Response) -> float | None:
    # Google says how long to wait either in a header or inside the error body ("31s").
    header = response.headers.get("retry-after", "")
    if header.isdigit():
        return float(header)
    for detail in _error(response).get("details", []):
        delay = detail.get("retryDelay", "") if isinstance(detail, dict) else ""
        if delay.endswith("s"):
            try:
                return float(delay[:-1])
            except ValueError:
                return None
    return None