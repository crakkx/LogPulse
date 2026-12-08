"""Base LLM provider contract."""
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Dict, List, Optional


@dataclass
class LLMCompletionResult:
    parsed_json: Dict[str, Any]
    raw_text: str
    provider: str
    model: str
    duration_ms: float
    prompt_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None
    total_tokens: Optional[int] = None


class LLMProviderError(RuntimeError):
    """Raised when an LLM provider call fails or returns non-JSON content."""


class BaseLLMProvider(ABC):
    provider_name: str
    model_name: str

    @abstractmethod
    def generate_json(self, messages: List[Dict[str, str]]) -> LLMCompletionResult:
        """Send chat messages and return parsed JSON object + usage telemetry."""
