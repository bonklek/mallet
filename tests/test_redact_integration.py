"""Integration tests verifying automatic secret/PII/home-path redaction in research_dedup."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from mallet_cli.research_dedup import add_research_entry


class TestRedactResearchIntegration(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name)
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.email", "t@example.com"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.name", "T"], check=True)
        (self.repo / "app.py").write_text("x = 1\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "app.py"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", "init"], check=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_add_research_entry_redacts_secrets_and_home_paths_on_create_and_update(self) -> None:
        gh_tok = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2"
        aws_key = "AKIA" + "IOSFODNN7EXAMPLE"

        res_create = add_research_entry(
            entry_id="security/token-caching",
            repo=self.repo,
            title="Token caching notes",
            summary=f"Tested by alice@example.com from /Users/Example Person/work/app.py",
            evidence=f"Observed token {gh_tok} in debug output",
            dead_end="Plaintext cache",
            dead_end_reason=f"Leaked {aws_key} on C:\\Users\\Example Person\\cache.txt",
        )
        self.assertTrue(res_create["ok"])
        self.assertEqual(res_create["action"], "created")
        self.assertIn("redactions", res_create)
        by_kind = {r["kind"]: r["count"] for r in res_create["redactions"]}
        self.assertEqual(
            by_kind,
            {
                "aws_access_key": 1,
                "email": 1,
                "github_token": 1,
                "home_path": 2,
            },
        )

        # Persisted file on disk must contain zero raw secrets or usernames
        persisted_raw = (self.repo / res_create["path"]).read_text(encoding="utf-8")
        for leaked in (gh_tok, aws_key, "alice@example.com", "Example Person"):
            self.assertNotIn(leaked, persisted_raw)
        persisted = json.loads(persisted_raw)
        self.assertIn("[REDACTED:email]", persisted["summary"])
        self.assertIn("[REDACTED:home_path]/work/app.py", persisted["summary"])
        self.assertIn("[REDACTED:github_token]", persisted["evidence"][0]["summary"])
        self.assertIn("[REDACTED:aws_access_key]", persisted["dead_ends"][0]["reason"])
        self.assertIn("[REDACTED:home_path]\\cache.txt", persisted["dead_ends"][0]["reason"])

        # Updating an existing entry without secrets omits 'redactions'
        res_clean = add_research_entry(
            entry_id="security/token-caching",
            repo=self.repo,
            evidence="Clean benchmark note with @org/sec-team",
        )
        self.assertTrue(res_clean["ok"])
        self.assertEqual(res_clean["action"], "updated")
        self.assertNotIn("redactions", res_clean)


if __name__ == "__main__":
    unittest.main()
