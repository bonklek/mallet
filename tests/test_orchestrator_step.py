"""Tests for 1-call thin-orchestrator turn planner (`mallet goal step`) and `dashboard --format markdown`."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
MALLET_CLI = REPO_ROOT / "tools" / "mallet.py"
TOOLS_DIR = REPO_ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from mallet_cli.mcp_tools_orchestrator import _dispatch_mallet_goal_manage
from mallet_cli.orchestrator import heartbeat_worker, register_worker, set_goal
from mallet_cli.orchestrator_step import build_orchestrator_step, render_orchestrator_step_text


def _run_mallet(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(MALLET_CLI), *args],
        capture_output=True,
        text=True,
        check=check,
    )


class TestOrchestratorStepAndDashboardMarkdown(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="mallet-step-test-")
        base = Path(self._tmp.name)
        self.repo = base / "repo"
        self.state = base / "state"
        self.repo.mkdir()
        self.state.mkdir()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.email", "t@example.com"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.name", "T"], check=True)
        (self.repo / "app.py").write_text("x = 1\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "."], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", "init"], check=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_all_four_decisions_and_compact_budget(self) -> None:
        # 1. DISPATCH: active goal with failing criterion and 0 active workers -> dispatch
        set_goal(
            self.repo,
            goal_id="goal-step-demo",
            objective="Satisfy marker criterion",
            criteria=[{"id": "c-fail", "description": "Failing check", "check_cmd": "false"}],
            max_cycles=5,
            max_stalled_cycles=3,
            state_dir=self.state,
        )
        step_disp = build_orchestrator_step(self.repo, check=True, max_workers=2, state_dir=self.state)
        self.assertEqual(step_disp["repo"], ".")
        self.assertEqual(step_disp["decision"], "dispatch")
        self.assertIsNone(step_disp["stop_reason"])
        self.assertEqual(step_disp["retire_workers"], [])
        self.assertEqual(len(step_disp["dispatch_slots"]), 2)
        self.assertIn("c-fail", step_disp["dispatch_slots"][0]["failed_criteria"])
        txt_disp = render_orchestrator_step_text(step_disp)
        self.assertIn("Decision: dispatch", txt_disp)
        self.assertLess(len(txt_disp), 2500)

        # 2. WAIT: register 2 active workers (filling max_workers=2) -> wait
        register_worker(
            self.repo,
            worker_id="impl-1",
            role="implementer",
            objective_area="area-1",
            retirement_threshold=2,
            state_dir=self.state,
        )
        register_worker(
            self.repo,
            worker_id="impl-2",
            role="implementer",
            objective_area="area-2",
            retirement_threshold=2,
            state_dir=self.state,
        )
        step_wait = build_orchestrator_step(self.repo, max_workers=2, state_dir=self.state)
        self.assertEqual(step_wait["decision"], "wait")
        self.assertEqual(step_wait["dispatch_slots"], [])
        self.assertIn("Decision: wait", render_orchestrator_step_text(step_wait))

        # 3. RETIRE: stall impl-1 past retirement_threshold=2 -> retire
        heartbeat_worker(self.repo, worker_id="impl-1", made_progress=False, state_dir=self.state)
        heartbeat_worker(self.repo, worker_id="impl-1", made_progress=False, state_dir=self.state)
        step_retire = build_orchestrator_step(self.repo, max_workers=2, state_dir=self.state)
        self.assertEqual(step_retire["decision"], "retire")
        self.assertEqual(step_retire["retire_workers"], ["impl-1"])
        txt_retire = render_orchestrator_step_text(step_retire)
        self.assertIn("Decision: retire", txt_retire)
        self.assertIn("impl-1", txt_retire)
        self.assertLess(len(txt_retire), 2500)

        # 4. STOP: satisfy goal via check=True -> stop with stop_reason='goal_satisfied'
        set_goal(
            self.repo,
            goal_id="goal-step-pass",
            objective="Always pass",
            criteria=[{"id": "c-pass", "description": "Passing check", "check_cmd": "true"}],
            max_cycles=5,
            max_stalled_cycles=3,
            state_dir=self.state,
        )
        step_stop = build_orchestrator_step(
            self.repo, check=True, advance_cycle=True, max_workers=2, state_dir=self.state
        )
        self.assertEqual(step_stop["decision"], "stop")
        self.assertEqual(step_stop["stop_reason"], "goal_satisfied")
        self.assertEqual(step_stop["dispatch_slots"], [])
        txt_stop = render_orchestrator_step_text(step_stop)
        self.assertIn("Decision: stop", txt_stop)
        self.assertLess(len(txt_stop), 2500)

    def test_cli_mcp_step_and_dashboard_markdown(self) -> None:
        set_goal(
            self.repo,
            goal_id="goal-cli-step",
            objective="CLI step test",
            criteria=[{"id": "c1", "description": "True", "check_cmd": "true"}],
            max_cycles=4,
            max_stalled_cycles=2,
            state_dir=self.state,
        )
        # CLI: mallet goal step --format json
        cli_json = _run_mallet(
            "goal", "step", "--repo", str(self.repo), "--state-dir", str(self.state), "--format", "json"
        )
        data = json.loads(cli_json.stdout)
        self.assertEqual(data["decision"], "dispatch")
        self.assertEqual(data["repo"], ".")

        # CLI: mallet goal step --check --format text
        cli_txt = _run_mallet(
            "goal", "step", "--check", "--repo", str(self.repo), "--state-dir", str(self.state), "--format", "text"
        )
        self.assertIn("Decision: stop", cli_txt.stdout)
        self.assertLess(len(cli_txt.stdout), 2500)

        # MCP: mallet_goal_manage action='step'
        mcp_res = _dispatch_mallet_goal_manage(
            {"action": "step", "repo": str(self.repo), "state_dir": str(self.state), "max_workers": 3}
        )
        self.assertEqual(mcp_res["decision"], "stop")
        self.assertEqual(mcp_res["max_workers"], 3)

        # CLI: mallet dashboard --format markdown --markdown-output PATH
        md_out = self.state / "summary.md"
        dash_md = _run_mallet(
            "dashboard",
            "--repo", str(self.repo),
            "--state-dir", str(self.state),
            "--format", "markdown",
            "--markdown-output", str(md_out),
        )
        self.assertIn("Mallet", dash_md.stdout)
        self.assertTrue(md_out.is_file())
        self.assertEqual(md_out.read_text(encoding="utf-8").strip(), dash_md.stdout.strip())


if __name__ == "__main__":
    unittest.main()
