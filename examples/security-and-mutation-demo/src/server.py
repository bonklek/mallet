"""Minimal file-serving and API-token helper service.

This module intentionally contains two security flaws (path traversal and
non-constant-time token comparison) plus boundary logic under-tested by
`tests/test_server.py` for demonstrating Mallet's `security` and
`mutation-test` lenses.
"""

from __future__ import annotations

import os
from pathlib import Path

ALLOWED_EXTENSIONS = frozenset({".txt", ".json", ".css", ".html"})


def resolve_asset_path(base_dir: str | Path, requested_path: str) -> Path:
    """Resolve a user-supplied asset path relative to ``base_dir``.

    Intentional security flaw #1 (Path Traversal):
    Uses naive ``os.path.join`` without resolving symlinks or verifying that the
    canonical target stays inside ``base_dir``. A request like
    ``"../../etc/passwd"`` escapes the static root.
    """
    return Path(os.path.join(str(base_dir), requested_path))


def verify_api_token(provided_token: str, expected_token: str) -> bool:
    """Validate a caller-supplied bearer token against the expected secret.

    Intentional security flaw #2 (Timing Side-Channel):
    Uses standard string equality (``==``) instead of
    ``hmac.compare_digest(provided_token, expected_token)``.
    """
    if not provided_token or not expected_token:
        return False
    return provided_token == expected_token


def is_allowed_extension(filename: str) -> bool:
    """Return True if ``filename`` has an allowed static asset extension."""
    return Path(filename).suffix.lower() in ALLOWED_EXTENSIONS


def is_rate_limited(request_count: int, max_requests: int = 100) -> bool:
    """Return True once ``request_count`` reaches or exceeds ``max_requests``.

    Weak-test target for `mutation-test`:
    Baseline tests only check `request_count = 10` (well below 100) and never
    exercise `request_count == max_requests`, so mutating `>=` to `>` survives.
    """
    return request_count >= max_requests
