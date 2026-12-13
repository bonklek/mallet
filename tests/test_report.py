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

    def test_report_includes_greenfield_proposals_across_formats(self) -> None:
        common = ["--repo", str(self.repo), "--state-dir", str(self.state)]

        # 1. Proposed (with HTML tag + home path to verify escaping and redaction)
        run_mallet(
            "greenfield", "propose",
            "--id", "gf-prop-1",
            "--title", "Live <trace> viewer at /Users/alice/traces",
            "--archetype", "observability-feedback",
            "--why-absent", "No live trace stream exists",
            "--orthogonal-to", "Static CLI reports",
            "--hypothesis", "Cut debug time by 40%",
            "--spike", "1-PR trace tailer",
            "--kill-criteria", "Drop if <20% faster",
            *common,
        )
        # 2. Promoted to campaign
        run_mallet(
            "greenfield", "propose",
            "--id", "gf-prom-1",
            "--title", "MCP stdio bridge",
            "--archetype", "ecosystem-bridge",
            "--why-absent", "No native MCP server",
            "--orthogonal-to", "Shell CLI invocations",
            "--hypothesis", "Cut agent latency by 50%",
            "--spike", "1-PR stdio MCP server",
            "--kill-criteria", "Drop if handshake fails",
            *common,
        )
        run_mallet("greenfield", "promote", "--id", "gf-prom-1", "--campaign-id", "camp-gf-mcp", *common)
        # 3. Rejected dead end
        run_mallet(
            "greenfield", "propose",
            "--id", "gf-rej-1",
            "--title", "Browser extension",
            "--archetype", "interactive-surface",
            "--why-absent", "No browser UI",
            "--orthogonal-to", "Terminal workflows",
            "--hypothesis", "Reach 100% browser coverage",
            "--spike", "1-PR extension stub",
            "--kill-criteria", "Drop if maintenance cost too high",
            *common,
        )
        run_mallet("greenfield", "reject", "--id", "gf-rej-1", "--reason", "Maintenance overhead exceeds value", *common)

        # JSON report
        json_out = json.loads(run_mallet("report", "--format", "json", *common).stdout)
        gf = json_out["greenfield"]
        self.assertEqual(gf["total_count"], 3)
        self.assertEqual(gf["proposed_count"], 1)
        self.assertEqual(gf["promoted_count"], 1)
        self.assertEqual(gf["rejected_count"], 1)
        vel = json_out["campaigns"]["velocity"]
        self.assertEqual(vel["greenfield_promoted_count"], 1)
        self.assertEqual(vel["breakthrough_count"], 1)
        self.assertEqual(vel["total_milestones"], 1)
        self.assertEqual(vel["completed_milestones"], 0)
        by_id = {item["opportunity_id"]: item for item in gf["items"]}
        self.assertEqual(by_id["gf-prop-1"]["status"], "proposed")
        self.assertEqual(by_id["gf-prom-1"]["status"], "promoted_to_campaign")
        self.assertEqual(by_id["gf-prom-1"]["promoted_campaign_id"], "camp-gf-mcp")
        self.assertEqual(by_id["gf-rej-1"]["status"], "rejected_dead_end")

        # Markdown report (includes section + redacts home path)
        md_out = run_mallet("report", "--format", "markdown", *common).stdout
        self.assertIn("## Greenfield Proposals", md_out)
        self.assertIn("`gf-prop-1`", md_out)
        self.assertIn("`gf-prom-1`", md_out)
        self.assertIn("`camp-gf-mcp`", md_out)
        self.assertIn("`gf-rej-1`", md_out)
        self.assertIn("~/traces", md_out)
        self.assertNotIn("/Users/alice", md_out)

        # HTML report (includes section + escapes <trace> + redacts home path)
        html_out = run_mallet("report", "--format", "html", *common).stdout
        self.assertIn("<h2>Greenfield Proposals</h2>", html_out)
        self.assertIn("gf-prop-1", html_out)
        self.assertIn("camp-gf-mcp", html_out)
        self.assertIn("Live &lt;trace&gt; viewer at ~/traces", html_out)
        self.assertNotIn("<trace>", html_out)
        self.assertNotIn("/Users/alice", html_out)

    def test_html_report_interactive_mission_control_a11y_and_zero_cdn(self) -> None:
        import re

        common = ["--repo", str(self.repo), "--state-dir", str(self.state)]
        run_mallet(
            "campaign", "init", "--campaign-id", "camp-ux-1",
            "--title", "Harden <img onerror=alert(1)> UX",
            "--area", "Dashboard UX",
            "--north-star", "Reach 100% WCAG contrast",
            "--impact-tier", "major", "--blast-radius", "subsystem", *common,
        )
        html_out = run_mallet("report", "--format", "html", *common).stdout

        # Accessible interactive controls
        self.assertIn('type="search"', html_out)
        self.assertIn('id="mallet-search"', html_out)
        self.assertIn('aria-label="Filter report tables"', html_out)
        self.assertIn('data-campaign-filter="all"', html_out)
        self.assertIn('data-campaign-filter="active"', html_out)
        self.assertIn('data-campaign-filter="completed"', html_out)
        self.assertIn('aria-pressed="true"', html_out)
        self.assertIn("data-table='campaigns'", html_out)
        self.assertIn("data-status='active'", html_out)

        # Dark/light theme toggle & prefers-color-scheme support
        self.assertIn('id="mallet-theme-toggle"', html_out)
        self.assertIn('aria-label="Toggle dark or light theme"', html_out)
        self.assertIn("prefers-color-scheme: dark", html_out)
        self.assertIn('data-theme="dark"', html_out)

        # Zero external CDN scripts or stylesheets
        self.assertIsNone(re.search(r"<script[^>]+src\s*=\s*['\"]https?://", html_out, re.IGNORECASE))
        self.assertIsNone(re.search(r"<link[^>]+href\s*=\s*['\"]https?://", html_out, re.IGNORECASE))

        # Strict HTML escaping preserved
        self.assertIn("Harden &lt;img onerror=alert(1)&gt; UX", html_out)
        self.assertNotIn("<img onerror=alert(1)>", html_out)

    def test_report_includes_meta_compounding_scorecard_and_escaping(self) -> None:
        tools_dir = REPO_ROOT / "tools"
        if str(tools_dir) not in sys.path:
            sys.path.insert(0, str(tools_dir))
        from mallet_cli.report import generate_report, render_report_html, render_report_markdown

        common = ["--repo", str(self.repo), "--state-dir", str(self.state)]
        json_out = json.loads(run_mallet("report", "--format", "json", *common).stdout)
        mc = json_out["meta_compounding"]
        self.assertIn(
            mc["trajectory"],
            ("superlinear_compounding", "linear_steady", "diminishing_returns", "insufficient_history"),
        )
        self.assertIsInstance(mc["recent_verified_wins"], int)
        self.assertIsInstance(mc["prior_verified_wins"], int)
        self.assertIsInstance(mc["recent_rework_rate_pct"], float)
        self.assertIsInstance(mc["knowledge_density_per_campaign"], float)
        self.assertIn("wrights_law_slope_b", mc)
        self.assertIn("s_curve_phase", mc)
        self.assertIn("fpar_pct", mc)
        self.assertIn("substrate_leverage_ratio", mc)
        pa = mc["portfolio_allocation"]
        self.assertIsInstance(pa, dict)
        self.assertAlmostEqual(pa["exploit_pct"] + pa["explore_pct"] + pa["compound_pct"], 100.0, places=1)
        self.assertIn(pa["recommended_axis"], ("exploit", "explore", "compound"))
        self.assertIsInstance(pa["s_curve_jump_needed"], bool)

        # Synthetic escaping + redaction check on meta_compounding fields
        report = generate_report(repo=self.repo, state_dir=self.state)
        report["meta_compounding"] = {
            "trajectory": "superlinear_compounding",
            "recent_verified_wins": 12,
            "prior_verified_wins": 6,
            "throughput_delta_pct": 100.0,
            "recent_rework_rate_pct": 8.3,
            "rework_delta_pct": -12.5,
            "knowledge_density_per_campaign": 2.5,
            "wrights_law_slope_b": 0.425,
            "s_curve_phase": "superlinear_ascent",
            "fpar_pct": 91.5,
            "substrate_leverage_ratio": 0.85,
            "portfolio_allocation": {
                "exploit_pct": 65.0,
                "explore_pct": 15.0,
                "compound_pct": 20.0,
                "recommended_axis": "exploit",
                "s_curve_jump_needed": False,
            },
            "top_opportunity": {
                "category": "evaluator-hardening",
                "expected_multiplier": "2-4x",
                "recommended_action": "Lock <script>xss</script> verifier in /Users/alice/repo",
            },
        }

        md = render_report_markdown(report)
        self.assertIn("## Meta-Compounding Acceleration", md)
        self.assertIn("`superlinear_compounding`", md)
        self.assertIn("12 recent vs 6 prior (+100.0%)", md)
        self.assertIn("8.3% (delta -12.5%)", md)
        self.assertIn("2.50/campaign", md)
        self.assertIn("S-curve=`superlinear_ascent`", md)
        self.assertIn("Wright's Law slope b=`0.425`", md)
        self.assertIn("FPAR=`91.5%`", md)
        self.assertIn("Substrate Leverage=`0.85`", md)
        self.assertIn("exploit=65.0%, explore=15.0%, compound=20.0%", md)
        self.assertIn("`evaluator-hardening` (2-4x)", md)
        self.assertIn("~/repo", md)
        self.assertNotIn("/Users/alice", md)

        html_doc = render_report_html(report)
        self.assertIn("Meta-Compounding", html_doc)
        self.assertIn("<h2>Meta-Compounding Acceleration</h2>", html_doc)
        self.assertIn("superlinear_compounding", html_doc)
        self.assertIn("s_curve: superlinear_ascent", html_doc)
        self.assertIn("wrights_b: 0.425", html_doc)
        self.assertIn("fpar: 91.5%", html_doc)
        self.assertIn("substrate_leverage: 0.85", html_doc)
        self.assertIn("exploit: 65.0%", html_doc)
        self.assertIn("12 / 6 (+100.0%)", html_doc)
        self.assertIn("Lock &lt;script&gt;xss&lt;/script&gt; verifier in ~/repo", html_doc)
        self.assertNotIn("<script>xss</script>", html_doc)
        self.assertNotIn("/Users/alice", html_doc)


if __name__ == "__main__":
    unittest.main()
