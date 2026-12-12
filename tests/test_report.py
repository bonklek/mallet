"""Tests for `mallet report` (Markdown, standalone HTML, JSON) and `verify-lock bench` CLI wiring."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
MALLET_BIN = REPO_ROOT / "tools" / "mallet.py"


def run_mallet(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(MALLET_BIN), *args],
        capture_output=True,
        text=True,
        check=check,
    )


class TestReport(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name) / "repo"
        self.state = Path(self._tmp.name) / "state"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.email", "t@example.com"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.name", "T"], check=True)
        (self.repo / "src").mkdir()
        (self.repo / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
        (self.repo / "src" / "util.py").write_text("y = 2\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "."], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", "init"], check=True)

        common = ["--repo", str(self.repo), "--state-dir", str(self.state)]
        run_mallet("init", *common)
        run_mallet("record-audit", "--lens", "bug-audit", "--files", "src/app.py", "--run-id", "rep-1", *common)
        run_mallet("experiment", "init", "--run-id", "exp-rep-1", "--metric", "latency_ms", "--direction", "minimize", *common)
        run_mallet("experiment", "record", "--run-id", "exp-rep-1", "--score", "12.5", "--status", "keep", "--hypothesis", "fast path", *common)
        run_mallet(
            "issue", "create", "--lens", "security", "--title", "Check <script> escaping",
            "--scope", "src/app.py", "--evidence", "XSS test", "--acceptance", "Escape HTML",
            "--verify-cmd", "pytest", "--priority", "P0", *common,
        )
        run_mallet(
            "research", "add", "--id", "perf/report-test", "--title", "Report test note",
            "--dead-end", "Naive loop", "--reason", "O(n^2)", "--watch-files", "src/app.py", *common,
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_report_json_markdown_and_html_output_file(self) -> None:
        common = ["--repo", str(self.repo), "--state-dir", str(self.state)]

        # 1. JSON report
        json_out = json.loads(run_mallet("report", "--format", "json", *common).stdout)
        self.assertEqual(json_out["status"]["audits"]["by_lens"]["bug-audit"]["coverage_pct"], 50.0)
        self.assertEqual(len(json_out["experiments"]), 1)
        self.assertEqual(json_out["issue_queue"]["claimable_count"], 1)
        self.assertEqual(json_out["dead_ends"]["entries_with_active_dead_ends"], 1)

        # 2. Markdown report
        md_out = run_mallet("report", "--format", "markdown", *common).stdout
        self.assertIn("# Mallet Repository Health & Hillclimb Report", md_out)
        self.assertIn("`bug-audit`", md_out)
        self.assertIn("exp-rep-1", md_out)
        self.assertIn("50.0%", md_out)

        # 3. Standalone HTML report written to --output file (with HTML escaping)
        html_path = Path(self._tmp.name) / "dashboard.html"
        run_mallet("report", "--format", "html", "--output", str(html_path), *common)
        self.assertTrue(html_path.is_file())
        html_text = html_path.read_text(encoding="utf-8")
        self.assertIn("<!DOCTYPE html>", html_text)
        self.assertIn("Mallet Repository Health Report", html_text)
        self.assertIn("width:50.0%", html_text)
        self.assertIn("exp-rep-1", html_text)

    def test_verify_lock_bench_help_is_wired(self) -> None:
        proc = run_mallet("verify-lock", "bench", "--help")
        self.assertIn("--baseline-cmd", proc.stdout)
        self.assertIn("--candidate-cmd", proc.stdout)
        self.assertIn("--order", proc.stdout)


if __name__ == "__main__":
    unittest.main()
