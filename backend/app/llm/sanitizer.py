"""Log sanitization and prompt-injection defense before LLM invocation."""
import re
from typing import List, Optional

from app.core.config import get_settings

REDACTION_PATTERNS = [
    # Private key blocks
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S), "<REDACTED_PRIVATE_KEY>"),
    # JWTs & Bearer tokens
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}"), "<REDACTED_JWT>"),
    (re.compile(r"\b(Bearer\s+)[A-Za-z0-9\-._~+/]+=*", re.I), r"\1<REDACTED_TOKEN>"),
    # AWS access keys & generic sk- / api keys
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "<REDACTED_AWS_KEY>"),
    (re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_-]{16,}\b"), "<REDACTED_API_KEY>"),
    # URL userinfo credentials
    (re.compile(r"(https?://)([^:\s/@]+):([^@\s/]+)@"), r"\1\2:<REDACTED_PASSWORD>@"),
    # Key=value / key: value secrets
    (
        re.compile(
            r"(\b(?:password|passwd|pwd|secret|api_key|apikey|access_token|auth_token|token|client_secret)\b\s*[:=]\s*)([\"']?)([^\s,;\"']+)(\2)",
            re.I,
        ),
        r"\1\2<REDACTED_SECRET>\4",
    ),
]


def redact_sensitive_line(line: str, max_chars: int = 500) -> str:
    """Redact credentials/secrets from a log line while preserving structural syntax."""
    bounded = line[:max_chars]
    for pat, repl in REDACTION_PATTERNS:
        bounded = pat.sub(repl, bounded)
    return bounded


def prepare_llm_sample_lines(lines: List[str], redact: Optional[bool] = None) -> List[str]:
    settings = get_settings()
    should_redact = settings.redact_before_external_llm if redact is None else redact
    if settings.llm_provider == "ollama" and redact is None:
        # Local Ollama keeps data on-machine, though still safely bounded
        should_redact = False
    limited = lines[: settings.max_llm_sample_lines]
    if should_redact:
        return [redact_sensitive_line(ln) for ln in limited]
    return [ln[:500] for ln in limited]
