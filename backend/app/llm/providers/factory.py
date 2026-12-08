"""Factory resolving configured LLM provider from Settings."""
from app.core.config import get_settings
from app.llm.providers.base import BaseLLMProvider, LLMProviderError
from app.llm.providers.ollama import OllamaProvider
from app.llm.providers.openai_compat import OpenAICompatibleProvider


def get_llm_provider() -> BaseLLMProvider:
    settings = get_settings()
    provider = settings.llm_provider.strip().lower()

    if provider == "mistral":
        return OpenAICompatibleProvider(
            provider_name="mistral",
            api_key=settings.mistral_api_key,
            base_url=settings.mistral_base_url,
            model_name=settings.llm_model or "mistral-large-latest",
            temperature=settings.llm_temperature,
            timeout_seconds=settings.llm_timeout_seconds,
        )
    if provider == "openai":
        return OpenAICompatibleProvider(
            provider_name="openai",
            api_key=settings.openai_api_key,
            base_url=settings.openai_base_url,
            model_name=settings.llm_model,
            temperature=settings.llm_temperature,
            timeout_seconds=settings.llm_timeout_seconds,
        )
    if provider == "ollama":
        return OllamaProvider(
            base_url=settings.ollama_base_url,
            model_name=settings.ollama_model,
            temperature=settings.llm_temperature,
            timeout_seconds=settings.llm_timeout_seconds,
        )
    raise LLMProviderError(
        f"Unsupported LLM_PROVIDER='{settings.llm_provider}'. Choose 'mistral', 'openai', or 'ollama'."
    )
