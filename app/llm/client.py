"""LLM client seam.

Everything above this file depends on the `LLMClient` protocol (system + prompt + output schema →
validated Pydantic object), not on a vendor SDK. Swapping Gemini for another provider, or for a
stub in tests, means implementing one method.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Protocol, TypeVar

from pydantic import BaseModel, ValidationError

from app.config import get_settings

T = TypeVar("T", bound=BaseModel)
log = logging.getLogger(__name__)


class LLMError(RuntimeError):
    pass


class LLMClient(Protocol):
    model: str

    async def generate(self, system: str, prompt: str, schema: type[T], *, model: str | None = None,
                       temperature: float = 0.4) -> T: ...


class GeminiClient:
    """google-genai SDK with native JSON-schema structured output."""

    def __init__(self, api_key: str, model: str, thinking_level: str = "") -> None:
        from google import genai

        if not api_key:
            raise LLMError("GEMINI_API_KEY is not set. Copy .env.example to .env and add your key.")
        self._client = genai.Client(api_key=api_key)
        self.model = model
        self.thinking_level = thinking_level.upper()

    async def generate(self, system, prompt, schema, *, model=None, temperature=0.4):
        from google.genai import errors, types

        config = types.GenerateContentConfig(
            system_instruction=system,
            response_mime_type="application/json",
            response_schema=schema,
            temperature=temperature,
            # Summarize-and-rank needs little deliberation; low thinking cuts latency a lot.
            thinking_config=types.ThinkingConfig(thinking_level=self.thinking_level) if self.thinking_level else None,
        )
        last: Exception | None = None
        for attempt in range(3):
            try:
                resp = await self._client.aio.models.generate_content(
                    model=model or self.model, contents=prompt, config=config
                )
                if isinstance(resp.parsed, schema):
                    return resp.parsed
                return schema.model_validate_json(resp.text or "")
            except errors.APIError as exc:
                last = exc
                code = getattr(exc, "code", None)
                if code in (429, 500, 502, 503, 504) and attempt < 2:
                    await asyncio.sleep(1.5 * (attempt + 1))
                    continue
                raise LLMError(f"Gemini API error {code}: {getattr(exc, 'message', exc)}") from exc
            except ValidationError as exc:  # malformed JSON: retry once more
                last = exc
                log.warning("structured output failed validation (attempt %s)", attempt + 1)
        raise LLMError(f"Gemini returned invalid output: {last}")


_client: LLMClient | None = None


def get_llm() -> LLMClient:
    global _client
    if _client is None:
        s = get_settings()
        _client = GeminiClient(s.gemini_api_key, s.gemini_model, s.gemini_thinking_level)
    return _client


def set_llm(client: LLMClient | None) -> None:
    """Dependency override (tests, alternative providers)."""
    global _client
    _client = client
