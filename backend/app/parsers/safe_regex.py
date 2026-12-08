"""Bounded-time regex compilation, ReDoS checks, and safe execution helpers."""
import re as std_re
from typing import Optional

import regex

from app.core.config import get_settings

# Detect dangerous nested quantifier shapes (outer repetition *, +, or {m,n} on an inner *, + group)
# Note: optional `(?:...)?` groups like `(?:\.\d+)?` are 0-or-1 and not catastrophic nested quantifiers.
NESTED_QUANTIFIER_RE = std_re.compile(
    r"\((?:[^()\\]|\\.)*[+*](?:[^()\\]|\\.)*\)(?:[+*]|\{\d*,)"
)
TRIVIAL_CATCHALL_RE = std_re.compile(
    r"^\^?\(\?P<\w+>\.\*?\)\$?$"
)


class UnsafeRegexError(ValueError):
    """Raised when a regex pattern fails safety, compilation, or complexity checks."""


class RegexExecutionTimeoutError(TimeoutError):
    """Raised when regex execution exceeds configured timeout."""


def validate_regex_safety(pattern: str, allow_catchall: bool = False) -> None:
    """Validate regex pattern syntax and reject obvious ReDoS / catchall shapes."""
    if not pattern or not pattern.strip():
        raise UnsafeRegexError("Regex pattern cannot be empty")
    if len(pattern) > 3000:
        raise UnsafeRegexError("Regex pattern exceeds maximum allowed length (3000 chars)")
    if not allow_catchall and TRIVIAL_CATCHALL_RE.match(pattern.strip()):
        raise UnsafeRegexError(
            f"Overly broad catch-all regex rejected: '{pattern}'"
        )
    if NESTED_QUANTIFIER_RE.search(pattern):
        raise UnsafeRegexError(
            f"Potentially catastrophic nested quantifier detected in pattern: '{pattern}'"
        )
    try:
        regex.compile(pattern)
    except regex.error as exc:
        raise UnsafeRegexError(f"Invalid regex syntax: {exc}") from exc


def compile_safe_regex(pattern: str, flags: int = 0, allow_catchall: bool = False) -> regex.Pattern:
    """Validate and compile a regex using the timeout-capable `regex` engine."""
    validate_regex_safety(pattern, allow_catchall=allow_catchall)
    return regex.compile(pattern, flags=flags)


def safe_fullmatch(
    compiled: regex.Pattern,
    text: str,
    timeout: Optional[float] = None,
) -> Optional[regex.Match]:
    settings = get_settings()
    bounded = text[: settings.max_line_length]
    effective_timeout = timeout if timeout is not None else settings.regex_timeout_seconds
    try:
        return compiled.fullmatch(bounded, timeout=effective_timeout)
    except TimeoutError as exc:
        raise RegexExecutionTimeoutError(
            f"Regex fullmatch timed out after {effective_timeout}s"
        ) from exc


def safe_search(
    compiled: regex.Pattern,
    text: str,
    timeout: Optional[float] = None,
) -> Optional[regex.Match]:
    settings = get_settings()
    bounded = text[: settings.max_line_length]
    effective_timeout = timeout if timeout is not None else settings.regex_timeout_seconds
    try:
        return compiled.search(bounded, timeout=effective_timeout)
    except TimeoutError as exc:
        raise RegexExecutionTimeoutError(
            f"Regex search timed out after {effective_timeout}s"
        ) from exc


def safe_findall(
    compiled: regex.Pattern,
    text: str,
    timeout: Optional[float] = None,
) -> list:
    settings = get_settings()
    bounded = text[: settings.max_line_length]
    effective_timeout = timeout if timeout is not None else settings.regex_timeout_seconds
    try:
        return compiled.findall(bounded, timeout=effective_timeout)
    except TimeoutError as exc:
        raise RegexExecutionTimeoutError(
            f"Regex findall timed out after {effective_timeout}s"
        ) from exc
