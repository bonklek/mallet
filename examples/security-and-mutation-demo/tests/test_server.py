"""Baseline unit tests for the security-and-mutation demo.

These happy-path tests pass prior to Mallet's `security` and `mutation-test`
audits, leaving path traversal, timing side-channel, and boundary mutants
uncaught.
"""

from __future__ import annotations

import unittest
from pathlib import Path

from src.server import (
    is_allowed_extension,
    is_rate_limited,
    resolve_asset_path,
    verify_api_token,
)


class ServerHappyPathTests(unittest.TestCase):
    def test_resolve_benign_asset(self) -> None:
        resolved = resolve_asset_path("/srv/static", "docs/index.html")
        self.assertEqual(resolved, Path("/srv/static/docs/index.html"))

    def test_verify_valid_token(self) -> None:
        self.assertTrue(verify_api_token("secret-token-123", "secret-token-123"))

    def test_allowed_extension(self) -> None:
        self.assertTrue(is_allowed_extension("report.json"))
        self.assertFalse(is_allowed_extension("shell.sh"))

    def test_rate_limit_low_traffic(self) -> None:
        self.assertFalse(is_rate_limited(10, max_requests=100))


if __name__ == "__main__":
    unittest.main()
