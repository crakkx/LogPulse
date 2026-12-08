"""OpenAI-compatible LLM provider supporting Mistral Large and OpenAI endpoints."""
import json
import re
import time
from typing import Any, Dict, List

import httpx

from app.llm.providers.base import BaseLLMProvider, LLMCompletionResult, LLMProviderError

CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE)


def extract_json_object(raw_text: str) -> Dict[str, Any]:
    cleaned = raw_text.strip()
    try:
        val = json.loads(cleaned)
        if isinstance(val, dict):
            return val
    except ValueError:
        pass
    stripped = CODE_FENCE_RE.sub("", cleaned).strip()
    try:
        val = json.loads(stripped)
        if isinstance(val, dict):
            return val
    except ValueError:
        pass
    start = stripped.find("{")
    end = stripped.rfind("}")
    if start != -1 and end > start:
        val = json.loads(stripped[start : end + 1])
        if isinstance(val, dict):
            return val
    raise ValueError("LLM response did not contain a valid JSON object")


class OpenAICompatibleProvider(BaseLLMProvider):
    """Works with Mistral AI (https://api.mistral.ai/v1) and any OpenAI-compatible API."""

    def __init__(
        self,
        provider_name: str,
        api_key: str,
        base_url: str,
        model_name: str,
        temperature: float = 0.1,
        timeout_seconds: float = 45.0,
    ):
        self.provider_name = provider_name
        self.api_key = (api_key or "").strip()
        self.base_url = base_url.rstrip("/")
        self.model_name = model_name
        self.temperature = temperature
        self.timeout_seconds = timeout_seconds

    def generate_json(self, messages: List[Dict[str, str]]) -> LLMCompletionResult:
        if not self.api_key or self.api_key == "your_mistral_api_key_here":
            raise LLMProviderError(
                f"API key for LLM provider '{self.provider_name}' is not configured. "
                "Set MISTRAL_API_KEY (or OPENAI_API_KEY) in .env."
            )

        url = f"{self.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload: Dict[str, Any] = {
            "model": self.model_name,
            "messages": messages,
            "temperature": self.temperature,
            "response_format": {"type": "json_object"},
        }

        t0 = time.perf_counter()
        try:
            with httpx.Client(timeout=self.timeout_seconds) as client:
                resp = client.post(url, headers=headers, json=payload)
        except httpx.HTTPError as exc:
            raise LLMProviderError(f"{self.provider_name} request failed: {exc}") from exc
        duration_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        if resp.status_code >= 400:
            raise LLMProviderError(
                f"{self.provider_name} HTTP {resp.status_code}: {resp.text[:400]}"
            )

        data = resp.json()
        choices = data.get("choices") or []
        if not choices:
            raise LLMProviderError(f"{self.provider_name} returned empty choices")
        raw_content = choices[0].get("message", {}).get("content", "")
        if isinstance(raw_content, list):
            raw_content = "".join(
                part.get("text", "") for part in raw_content if isinstance(part, dict)
            )
        try:
            parsed = extract_json_object(str(raw_content))
        except Exception as exc:
            raise LLMProviderError(f"Failed parsing JSON from {self.provider_name}: {exc}") from exc

        usage = data.get("usage") or {}
        return LLMCompletionResult(
            parsed_json=parsed,
            raw_text=str(raw_content),
            provider=self.provider_name,
            model=self.model_name,
            duration_ms=duration_ms,
            prompt_tokens=usage.get("prompt_tokens"),
            completion_tokens=usage.get("completion_tokens"),
            total_tokens=usage.get("total_tokens"),
        )
