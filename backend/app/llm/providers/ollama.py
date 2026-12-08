"""Local Ollama LLM provider for sensitive logs / offline inference."""
import time
from typing import Any, Dict, List

import httpx

from app.llm.providers.base import BaseLLMProvider, LLMCompletionResult, LLMProviderError
from app.llm.providers.openai_compat import extract_json_object


class OllamaProvider(BaseLLMProvider):
    def __init__(
        self,
        base_url: str,
        model_name: str,
        temperature: float = 0.1,
        timeout_seconds: float = 60.0,
    ):
        self.provider_name = "ollama"
        self.base_url = base_url.rstrip("/")
        self.model_name = model_name
        self.temperature = temperature
        self.timeout_seconds = timeout_seconds

    def generate_json(self, messages: List[Dict[str, str]]) -> LLMCompletionResult:
        url = f"{self.base_url}/api/chat"
        payload: Dict[str, Any] = {
            "model": self.model_name,
            "messages": messages,
            "stream": False,
            "format": "json",
            "options": {"temperature": self.temperature},
        }
        t0 = time.perf_counter()
        try:
            with httpx.Client(timeout=self.timeout_seconds) as client:
                resp = client.post(url, json=payload)
        except httpx.HTTPError as exc:
            raise LLMProviderError(f"Ollama request failed ({self.base_url}): {exc}") from exc
        duration_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        if resp.status_code >= 400:
            raise LLMProviderError(f"Ollama HTTP {resp.status_code}: {resp.text[:400]}")

        data = resp.json()
        raw_content = (data.get("message") or {}).get("content", "")
        try:
            parsed = extract_json_object(str(raw_content))
        except Exception as exc:
            raise LLMProviderError(f"Failed parsing JSON from Ollama: {exc}") from exc

        prompt_tok = data.get("prompt_eval_count")
        comp_tok = data.get("eval_count")
        total_tok = (prompt_tok or 0) + (comp_tok or 0) if (prompt_tok or comp_tok) else None
        return LLMCompletionResult(
            parsed_json=parsed,
            raw_text=str(raw_content),
            provider="ollama",
            model=self.model_name,
            duration_ms=duration_ms,
            prompt_tokens=prompt_tok,
            completion_tokens=comp_tok,
            total_tokens=total_tok,
        )
