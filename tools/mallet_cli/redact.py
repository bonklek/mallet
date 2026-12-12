"""Zero-dependency secret, token, PII, and local home-path redactor for persisted Mallet state and reports."""

from __future__ import annotations

import re
from typing import Any

# Ordered from most specific / multi-line to more general to prevent partial overlaps.
_RULES: tuple[tuple[str, re.Pattern[str], str], ...] = (
    (
        "private_key",
        re.compile(
            r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"
        ),
        "[REDACTED:private_key]",
    ),
    (
        "github_token",
        re.compile(r"\b(?:(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"),
        "[REDACTED:github_token]",
    ),
    (
        "slack_token",
        re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
        "[REDACTED:slack_token]",
    ),
    (
        "aws_access_key",
        re.compile(r"\b(?:AKIA|ASIA|ABIA|ACCA)[0-9A-Z]{16}\b"),
        "[REDACTED:aws_access_key]",
    ),
    (
        "anthropic_key",
        re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}\b"),
        "[REDACTED:anthropic_key]",
    ),
    (
        "openai_key",
        re.compile(r"\bsk-(?:proj-|svcacct-|admin-)?[A-Za-z0-9_-]{20,}\b"),
        "[REDACTED:openai_key]",
    ),
    (
        "bearer_token",
        re.compile(r"(?i)(\bBearer\s+)(?!\[REDACTED:[a-z_]+\])[A-Za-z0-9._~+/=-]{16,}"),
        r"\1[REDACTED:bearer_token]",
    ),
    (
        "jwt_token",
        re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
        "[REDACTED:jwt_token]",
    ),
    (
        "email",
        re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
        "[REDACTED:email]",
    ),
    (
        "home_path",
        re.compile(
            r"(?<![A-Za-z0-9_])(?:/(?:Users|home)/[^/\s\"'<>|`]+|[A-Za-z]:[/\\]Users[/\\][^/\\\s\"'<>|`]+)"
        ),
        "[REDACTED:home_path]",
    ),
)


def _merge_counts(counts: dict[str, int]) -> list[dict[str, Any]]:
    return [
        {"kind": kind, "count": count}
        for kind, count in sorted(counts.items())
        if count > 0
    ]


def redact_text(text: str) -> tuple[str, list[dict[str, Any]]]:
    """Redact secrets, tokens, emails, and local home paths from text.

    Returns ``(redacted_text, findings)`` where ``findings`` is a sorted list of
    ``{"kind": str, "count": int}`` dicts.
    """
    if not text:
        return text, []

    redacted = text
    counts: dict[str, int] = {}
    for kind, pattern, replacement in _RULES:
        redacted, n = pattern.subn(replacement, redacted)
        if n > 0:
            counts[kind] = counts.get(kind, 0) + n

    return redacted, _merge_counts(counts)


def _redact_recursive(obj: Any, counts: dict[str, int]) -> Any:
    if isinstance(obj, str):
        redacted, findings = redact_text(obj)
        for item in findings:
            kind = str(item["kind"])
            counts[kind] = counts.get(kind, 0) + int(item["count"])
        return redacted
    if isinstance(obj, list):
        return [_redact_recursive(item, counts) for item in obj]
    if isinstance(obj, tuple):
        return tuple(_redact_recursive(item, counts) for item in obj)
    if isinstance(obj, dict):
        out: dict[Any, Any] = {}
        for k, v in obj.items():
            new_k = _redact_recursive(k, counts) if isinstance(k, str) else k
            out[new_k] = _redact_recursive(v, counts)
        return out
    return obj


def redact_obj(obj: Any) -> tuple[Any, list[dict[str, Any]]]:
    """Recursively redact secrets, tokens, emails, and local home paths in JSON-like objects.

    Returns ``(redacted_obj, findings)`` with aggregated ``{"kind": str, "count": int}`` entries.
    """
    counts: dict[str, int] = {}
    redacted = _redact_recursive(obj, counts)
    return redacted, _merge_counts(counts)
