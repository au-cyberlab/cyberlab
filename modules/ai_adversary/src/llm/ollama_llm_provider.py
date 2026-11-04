from __future__ import annotations

import json
import logging
import os
import time
from collections.abc import Mapping
from typing import Any

import httpx

from core.interfaces import LLMProvider

logger = logging.getLogger(__name__)


class OllamaLLMProvider(LLMProvider):
    """Ollama-backed LLM provider for structured planning prompts."""

    provider_name = "ollama"

    def __init__(
            self,
            model: str = "qwen2.5:1.5b",
            base_url: str | None = None) -> None:
        resolved_base_url = base_url or os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
        self._model = model
        self._base_url = resolved_base_url.rstrip("/")
        self._timeout = httpx.Timeout(connect=10.0, read=180.0, write=30.0, pool=30.0)
        logger.debug(
            "[DEBUG][LLM INIT] provider=%s model=%s base_url=%s timeout=%s",
            self.provider_name,
            self._model,
            self._base_url,
            self._timeout,
        )

    async def warmup(self) -> None:
        logger.info("[LLM WARMUP START] model=%s", self._model)
        payload = {
            "model": self._model,
            "prompt": "hi",
            "stream": False,
        }

        logger.debug(
            "[LLM WARMUP REQUEST] model=%s base_url=%s timeout=%s",
            self._model,
            self._base_url,
            self._timeout,
        )

        start = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.post(f"{self._base_url}/api/generate", json=payload)
            response.raise_for_status()
            elapsed = time.perf_counter() - start
            logger.debug(
                "[LLM WARMUP RESPONSE] status=%s elapsed=%.6fs",
                response.status_code,
                elapsed,
            )
            self._log_response_json_debug(response, "[DEBUG][LLM WARMUP RESPONSE]")
            logger.info("[LLM WARMUP SUCCESS] model=%s", self._model)
        except Exception as exc:
            elapsed = time.perf_counter() - start
            response = exc.response if isinstance(exc, httpx.HTTPStatusError) else None
            logger.warning(
                "[LLM WARMUP ERROR] exc_type=%s exc_message=%s elapsed=%.6fs response_body=%s",
                type(exc).__name__,
                exc,
                elapsed,
                response.text if response is not None else None,
            )
            logger.info("[LLM WARMUP FAILED] model=%s", self._model)

    async def generate(self, prompt: str, context: Mapping[str, Any]) -> str:
        logger.info("Ollama generate using model %s", self._model)
        context_payload = json.dumps(context, ensure_ascii=True, separators=(",", ":"))
        full_prompt = f"{prompt}\n\nContext:\n{context_payload}\n\nReturn JSON only."
        logger.debug(
            "[LLM GENERATE PROMPT] context_bytes=%s prompt_bytes=%s",
            len(context_payload.encode("utf-8")),
            len(full_prompt.encode("utf-8")),
        )

        payload = {
            "model": self._model,
            "prompt": full_prompt,
            "stream": False,
        }

        logger.debug(
            "[LLM GENERATE REQUEST] model=%s base_url=%s timeout=%s",
            self._model,
            self._base_url,
            self._timeout,
        )

        start = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.post(f"{self._base_url}/api/generate", json=payload)
            response.raise_for_status()

            elapsed = time.perf_counter() - start
            logger.debug(
                "[LLM GENERATE RESPONSE] status=%s elapsed=%.6fs",
                response.status_code,
                elapsed,
            )
            self._log_response_json_debug(response, "[DEBUG][LLM GENERATE RESPONSE]")

            data = response.json()
            if "response" not in data:
                raise RuntimeError("Ollama response missing 'response' field.")

            logger.debug(
                "[LLM GENERATE RESPONSE] response_bytes=%s",
                len(str(data.get("response")).encode("utf-8")),
            )
            return str(data["response"])
        except Exception as exc:
            elapsed = time.perf_counter() - start
            response = exc.response if isinstance(exc, httpx.HTTPStatusError) else None
            logger.debug(
                "[LLM GENERATE ERROR] exc_type=%s exc_message=%s elapsed=%.6fs response_body=%s",
                type(exc).__name__,
                exc,
                elapsed,
                response.text if response is not None else None,
            )
            raise RuntimeError(f"LLM decision generation failed: {type(exc).__name__}: {exc}") from exc

    def _log_response_json_debug(self, response: httpx.Response, label: str) -> None:
        try:
            parsed = response.json()
        except Exception as exc:
            logger.debug(
                "%s json_parse_error=%s raw_body=%s",
                label,
                exc,
                response.text,
            )
            raise
        else:
            logger.debug("%s parsed_json=%s", label, parsed)
