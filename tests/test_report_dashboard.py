"""Dashboard, greenfield, mission-control a11y, and meta-compounding tests for `mallet report`."""

from __future__ import annotations

import json
import re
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


class TestReportDashboard(unittest.TestCase):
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
