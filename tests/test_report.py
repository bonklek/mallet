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

    def test_report_includes_ambition_policy_and_campaigns_across_formats(self) -> None:
        common = ["--repo", str(self.repo), "--state-dir", str(self.state)]

        # Configure ambition policy with a path override
        run_mallet(
            "ambition", "set", "--tier", "high", "--strategy", "modernize",
            "--min-impact", "major", "--min-blast-radius", "subsystem", *common,
        )
        run_mallet(
            "ambition", "set-path", "src/**", "--min-impact", "breakthrough", *common,
        )

        # Create one active campaign and one completed campaign with milestones
        run_mallet(
            "campaign", "init", "--campaign-id", "camp-active-1",
            "--title", "Decompose core <monolith>",
            "--area", "Core monolith",
            "--north-star", "Cut max file LOC below 600",
            "--impact-tier", "breakthrough", "--blast-radius", "repo", *common,
        )
        run_mallet(
            "campaign", "add-milestone", "--campaign-id", "camp-active-1",
            "--title", "Extract parser", "--lens", "architecture", *common,
        )
        run_mallet(
            "campaign", "add-milestone", "--campaign-id", "camp-active-1",
            "--title", "Extract storage", "--lens", "architecture", *common,
        )
        run_mallet(
            "campaign", "update-milestone", "--campaign-id", "camp-active-1",
            "--index", "0", "--status", "done", *common,
        )

        run_mallet(
            "campaign", "init", "--campaign-id", "camp-done-1",
            "--title", "Zero prose debt",
            "--area", "Docs clarity",
            "--north-star", "Reach 0 over-limit sentences",
            "--impact-tier", "major", "--blast-radius", "subsystem", *common,
        )
        run_mallet(
            "campaign", "close", "--campaign-id", "camp-done-1", "--status", "completed",
            "--reason", "All docs clean", *common,
        )

        # 1. JSON payload
        json_out = json.loads(run_mallet("report", "--format", "json", *common).stdout)
        ap = json_out["ambition_policy"]
        self.assertEqual(ap["tier"], "high")
        self.assertEqual(ap["strategy"], "modernize")
        self.assertEqual(ap["min_impact"], "major")
        self.assertEqual(ap["min_blast_radius"], "subsystem")
        self.assertEqual(ap["path_policy_count"], 1)

        camps = json_out["campaigns"]
        self.assertEqual(camps["total_count"], 2)
        self.assertEqual(camps["active_count"], 1)
        self.assertEqual(camps["completed_count"], 1)
        vel = camps["velocity"]
        self.assertEqual(vel["total_milestones"], 2)
        self.assertEqual(vel["completed_milestones"], 1)
        self.assertEqual(vel["milestone_completion_pct"], 50.0)
        self.assertEqual(vel["breakthrough_count"], 1)
        self.assertEqual(vel["greenfield_promoted_count"], 0)
        by_id = {c["campaign_id"]: c for c in camps["items"]}
        self.assertEqual(by_id["camp-active-1"]["completed_milestones"], 1)
        self.assertEqual(by_id["camp-active-1"]["total_milestones"], 2)
        self.assertEqual(by_id["camp-active-1"]["north_star"], "Cut max file LOC below 600")
        self.assertEqual(by_id["camp-done-1"]["status"], "completed")

        # 2. Markdown rendering
        md_out = run_mallet("report", "--format", "markdown", *common).stdout
        self.assertIn("## Control Plane & Campaigns", md_out)
        self.assertIn("**Campaign Velocity & ROI:** 1/2 milestones (50.0%), 1 breakthrough, 0 greenfield-promoted", md_out)
        self.assertIn("tier=`high`", md_out)
        self.assertIn("strategy=`modernize`", md_out)
        self.assertIn("path_policies=1", md_out)
        self.assertIn("`camp-active-1`", md_out)
        self.assertIn("`camp-done-1`", md_out)
        self.assertIn("1/2", md_out)
        self.assertIn("Cut max file LOC below 600", md_out)

        # 3. HTML rendering (with escaping of <monolith>)
        html_out = run_mallet("report", "--format", "html", *common).stdout
        self.assertIn("Control Plane &amp; Campaigns", html_out)
        self.assertIn("Milestone Velocity", html_out)
        self.assertIn("1/2 (50.0%)", html_out)
        self.assertIn("breakthrough: 1", html_out)
        self.assertIn("greenfield_promoted: 0", html_out)
        self.assertIn("tier: high", html_out)
        self.assertIn("strategy: modernize", html_out)
        self.assertIn("path_policies: 1", html_out)
        self.assertIn("camp-active-1", html_out)
        self.assertIn("camp-done-1", html_out)
        self.assertIn("Decompose core &lt;monolith&gt;", html_out)
        self.assertNotIn("Decompose core <monolith>", html_out)

    def test_report_redacts_home_paths_in_markdown_and_html_preserving_json(self) -> None:
        tools_dir = REPO_ROOT / "tools"
        if str(tools_dir) not in sys.path:
            sys.path.insert(0, str(tools_dir))
        from mallet_cli.report import generate_report, render_report_html, render_report_markdown

        report = generate_report(repo=self.repo, state_dir=self.state)
        synthetic_repo = "/Users/alice/projects/demo-repo"
        report["repo"] = synthetic_repo
        report["dead_ends"]["stale_items"] = [
            {
                "id": "perf/home-leak",
                "dead_end_index": 0,
                "severity": "warning",
                "approach": "Cached path /home/bob/cache/index.bin",
                "reasons": ["age_exceeded"],
            }
        ]
        report["dead_ends"]["stale_count"] = 1

        # JSON contract preserves raw repo path
        self.assertEqual(report["repo"], synthetic_repo)

        # Markdown redacts home paths to ~/...
        md = render_report_markdown(report)
        self.assertIn("~/projects/demo-repo", md)
        self.assertNotIn("/Users/alice", md)
        self.assertIn("~/cache/index.bin", md)
        self.assertNotIn("/home/bob", md)

        # HTML redacts home paths to ~/...
        html_doc = render_report_html(report)
        self.assertIn("~/projects/demo-repo", html_doc)
        self.assertNotIn("/Users/alice", html_doc)
        self.assertIn("~/cache/index.bin", html_doc)
        self.assertNotIn("/home/bob", html_doc)


if __name__ == "__main__":
    unittest.main()
