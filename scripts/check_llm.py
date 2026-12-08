#!/usr/bin/env python3
"""Check that the LLM configured in .env works, with one tiny request.

Mistral (default):
    LLM_PROVIDER=mistral
    LLM_MODEL=mistral-large-latest
    MISTRAL_API_KEY=...

NVIDIA Nemotron (free NVIDIA API, OpenAI-compatible):
    LLM_PROVIDER=openai
    OPENAI_BASE_URL=https://integrate.api.nvidia.com/v1
    OPENAI_API_KEY=nvapi-...
    LLM_MODEL=nvidia/nemotron-3-super-120b-a12b

Run from the LogPulse folder:
    python scripts/check_llm.py
"""
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.core.config import get_settings  # noqa: E402
from app.llm.providers.factory import get_llm_provider  # noqa: E402


def main() -> int:
    s = get_settings()
    base = s.mistral_base_url if s.llm_provider == "mistral" else s.openai_base_url
    print(f"Provider: {s.llm_provider} | model: {s.llm_model} | endpoint: {base}")
    try:
        provider = get_llm_provider()
        t0 = time.time()
        res = provider.generate_json(
            [
                {"role": "system", "content": 'Reply with JSON only: {"status": "ok", "model_says": "<one short sentence>"}'},
                {"role": "user", "content": "Health check for LogPulse."},
            ]
        )
    except Exception as exc:
        msg = str(exc)
        print(f"FAILED: {msg[:500]}")
        if "401" in msg or "403" in msg:
            print("-> The API key is wrong, expired, or not allowed for this model.")
        elif "429" in msg:
            print("-> Rate limited. Wait a minute and try again (free tiers allow ~40-60 requests/min).")
        elif "404" in msg:
            print("-> Model name not found at this endpoint. Check LLM_MODEL.")
        elif "400" in msg:
            print("-> The model may not support JSON mode (response_format). Try another model on the same endpoint.")
        print("LogPulse still works without an LLM (deterministic fallbacks), but explanations and the advisor will be simpler.")
        return 1
    print(f"OK in {time.time() - t0:.1f}s -> {res.parsed_json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
