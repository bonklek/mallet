"""Tests for automatic secret/PII/home-path redaction in issue_validator.create_issue."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from mallet_cli.issue_validator import create_issue, validate_issue


class TestIssueRedaction(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name)
        (self.repo / ".mallet" / "issues").mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_create_issue_json_redacts_secrets_and_home_paths_preserving_team_handles(self) -> None:
        gh_tok = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2"
        aws_key = "AKIA" + "IOSFODNN7EXAMPLE"
        home_trace = "/Users/alice/dev/repo/src/auth.py"

        res = create_issue(
            lens="security",
            title="Stop logging raw auth tokens",
            scope=["src/auth.py"],
            evidence=f"Found token {gh_tok} and {aws_key} in {home_trace} (reported by @org/security).",
            acceptance_criteria=[
                f"Never emit Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abc123def456ghi789 in logs",
                "Reviewed by @org/platform-team",
            ],
            verification_command="pytest tests/test_auth.py",
            out_of_scope="Contact bob@example.test for legacy /home/bob/scripts cleanup",
            fmt="json",
            repo=self.repo,
        )
        self.assertTrue(res["ok"])
        self.assertIn("redactions", res)
        kinds = {item["kind"]: item["count"] for item in res["redactions"]}
        self.assertEqual(kinds.get("github_token"), 1)
        self.assertEqual(kinds.get("aws_access_key"), 1)
        self.assertEqual(kinds.get("email"), 1)
        self.assertGreaterEqual(kinds.get("home_path", 0), 2)

        raw_disk = Path(res["abs_path"]).read_text(encoding="utf-8")
        self.assertNotIn(gh_tok, raw_disk)
        self.assertNotIn(aws_key, raw_disk)
        self.assertNotIn("/Users/alice", raw_disk)
        self.assertNotIn("/home/bob", raw_disk)
        self.assertNotIn("bob@example.test", raw_disk)

        # @org/team handles and repo-relative suffixes stay intact
        doc = json.loads(raw_disk)
        self.assertIn("@org/security", doc["evidence"])
        self.assertIn("[REDACTED:github_token]", doc["evidence"])
        self.assertIn("[REDACTED:aws_access_key]", doc["evidence"])
        self.assertIn("[REDACTED:home_path]/dev/repo/src/auth.py", doc["evidence"])
        self.assertIn("@org/platform-team", doc["acceptance_criteria"][1])
        self.assertEqual(doc["scope"], ["src/auth.py"])

        # Persisted issue still passes validate_issue cleanly
        val = validate_issue(Path(res["abs_path"]), repo=self.repo)
        self.assertTrue(val["valid"], f"Expected valid issue after redaction, got: {val['errors']}")

    def test_create_issue_markdown_redacts_secrets_and_omits_redactions_when_clean(self) -> None:
        slack_tok = "xoxb-1234567890-abcdefghijkl"
        res_md = create_issue(
            lens="bug-audit",
            title="Fix webhook retry leak",
            scope=["src/webhooks.py"],
            evidence=f"Crash dump included {slack_tok} at /Users/charlie/work/app.py",
            acceptance_criteria="Scrub webhook headers before retry",
            verification_command="pytest tests/test_webhooks.py",
            out_of_scope="Owner @org/integrations handles downstream retry queue",
            fmt="markdown",
            repo=self.repo,
        )
        self.assertTrue(res_md["ok"])
        self.assertIn("redactions", res_md)
        kinds = {item["kind"] for item in res_md["redactions"]}
        self.assertIn("slack_token", kinds)
        self.assertIn("home_path", kinds)

        md_text = Path(res_md["abs_path"]).read_text(encoding="utf-8")
        self.assertNotIn(slack_tok, md_text)
        self.assertNotIn("/Users/charlie", md_text)
        self.assertIn("[REDACTED:slack_token]", md_text)
        self.assertIn("@org/integrations", md_text)

        val_md = validate_issue(Path(res_md["abs_path"]), repo=self.repo)
        self.assertTrue(val_md["valid"], f"Expected valid markdown issue, got: {val_md['errors']}")

        # Clean issue with zero secrets omits "redactions" key from result
        res_clean = create_issue(
            lens="efficiency",
            title="Batch DB reads",
            scope=["src/db.py"],
            evidence="Profile shows 50 sequential queries per request.",
            acceptance_criteria="Single batched query; p95 < 20ms.",
            verification_command="pytest tests/test_db.py",
            fmt="json",
            repo=self.repo,
        )
        self.assertTrue(res_clean["ok"])
        self.assertNotIn("redactions", res_clean)


if __name__ == "__main__":
    unittest.main()
