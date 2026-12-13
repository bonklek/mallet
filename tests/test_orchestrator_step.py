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
from mallet_cli.orchestrator import check_goal, close_goal, compute_pulse, heartbeat_worker, register_worker, set_goal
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

    def test_hardened_mutation_boundaries_and_dispatch_branches(self) -> None:
        from mallet_cli.campaign import add_milestone, init_campaign

        # 1. Default check=False must NOT evaluate criteria; max_workers=1 boundary must succeed
        set_goal(
            self.repo,
            goal_id="goal-defaults",
            objective="Verify default flags and mixed criteria",
            criteria=[
                {"id": "c-pass", "description": "Passes", "check_cmd": "true"},
                {"id": "c-fail", "description": "Fails", "check_cmd": "false"},
            ],
            max_cycles=5,
            max_stalled_cycles=3,
            state_dir=self.state,
        )
        step_nocheck = build_orchestrator_step(self.repo, max_workers=1, state_dir=self.state)
        self.assertEqual(step_nocheck["decision"], "dispatch")
        self.assertEqual(step_nocheck["goal"]["criteria_passed"], 0)
        self.assertEqual(step_nocheck["goal"]["cycles_completed"], 0)
        self.assertEqual(step_nocheck["failed_criteria"], ["c-pass", "c-fail"])
        self.assertTrue(step_nocheck["dispatch_slots"][0]["brief_hint"].startswith("Advance "))

        with self.assertRaises(ValueError):
            build_orchestrator_step(self.repo, max_workers=0, state_dir=self.state)

        # 2. check=True with default advance_cycle=False must evaluate criteria without incrementing cycles
        step_chk = build_orchestrator_step(self.repo, check=True, max_workers=1, state_dir=self.state)
        self.assertEqual(step_chk["goal"]["criteria_passed"], 1)
        self.assertEqual(step_chk["goal"]["cycles_completed"], 0)
        self.assertEqual(step_chk["failed_criteria"], ["c-fail"])

        # 3. delegate_review + route_campaign dispatch branches
        init_campaign(
            campaign_id="camp-step",
            title="Campaign Step Test",
            area="core",
            north_star="Cut step latency by 2x",
            repo=self.repo,
            state_dir=self.state,
        )
        add_milestone(
            campaign_id="camp-step",
            title="Pending milestone",
            lens="architecture",
            verify_cmd="true",
            repo=self.repo,
            state_dir=self.state,
        )
        register_worker(
            self.repo,
            worker_id="impl-prog",
            role="implementer",
            objective_area="core",
            state_dir=self.state,
        )
        heartbeat_worker(self.repo, worker_id="impl-prog", made_progress=True, state_dir=self.state)
        step_multi = build_orchestrator_step(self.repo, max_workers=4, state_dir=self.state)
        self.assertEqual(step_multi["decision"], "dispatch")
        areas = [s["objective_area"] for s in step_multi["dispatch_slots"]]
        self.assertIn("review:impl-prog", areas)
        self.assertIn("campaign:camp-step", areas)

        # 4. render_orchestrator_step_text None-safe dispatch_slots & exact 2490-char truncation boundary
        rendered_none = render_orchestrator_step_text({"decision": "wait", "dispatch_slots": None})
        self.assertNotIn("Dispatch (", rendered_none)

        base_step = {
            "decision": "dispatch",
            "recommended_axis": "exploit",
            "s_curve_phase": "steep_growth",
            "active_workers": 0,
            "max_workers": 4,
            "dispatch_slots": [
                {"slot": i, "role": "implementer", "objective_area": "a" * 350, "brief_hint": "b" * 120}
                for i in range(1, 7)
            ],
        }
        # Exact 2490-char text hits `>= 2490` truncation guard
        raw_prefix = render_orchestrator_step_text({"decision": "wait", "dispatch_slots": []})
        pad_needed = 2490 - len(raw_prefix) - len("\nDispatch (1 slot(s)):\n  - slot 1: role=r area= | ")
        exact_step = {
            "decision": "wait",
            "dispatch_slots": [{"slot": 1, "role": "r", "objective_area": "", "brief_hint": "x" * pad_needed}],
        }
        self.assertIn("...(truncated)", render_orchestrator_step_text(exact_step))
        self.assertIn("...(truncated)", render_orchestrator_step_text(base_step))

    def test_four_marker_progression_resets_stalled_cycles_and_unchanged_control_stalls(self) -> None:
        markers = [self.state / f"m{i}.txt" for i in range(1, 5)]
        criteria = [
            {"id": f"m{i}", "description": f"Marker {i}", "check_cmd": f"test -f {markers[i - 1]}"}
            for i in range(1, 5)
        ]
        set_goal(
            self.repo,
            goal_id="goal-four-markers",
            objective="Satisfy 4 markers sequentially",
            criteria=criteria,
            max_cycles=10,
            max_stalled_cycles=2,
            state_dir=self.state,
        )

        # Progress 0 -> 1 -> 2 -> 3 -> 4 via `mallet goal step --check --advance-cycle` (NO --progress flag!)
        for idx, marker in enumerate(markers, 1):
            marker.write_text("ok\n", encoding="utf-8")
            proc = _run_mallet(
                "goal", "step", "--check", "--advance-cycle",
                "--repo", str(self.repo), "--state-dir", str(self.state), "--format", "json",
            )
            step = json.loads(proc.stdout)
            self.assertEqual(step["stalled_cycles"], 0, msg=f"Marker {idx} falsely stalled: {step}")
            self.assertEqual(step["max_stalled_cycles"], 2)
            if idx < 4:
                self.assertEqual(step["decision"], "dispatch")
            else:
                self.assertEqual(step["decision"], "stop")
                self.assertEqual(step["stop_reason"], "goal_satisfied")

        # Unchanged control: 0 -> 0 -> 0 hits plateau_stopped at stall limit (2)
        set_goal(
            self.repo,
            goal_id="goal-stuck-control",
            objective="Stuck control",
            criteria=[{"id": "c-stuck", "description": "Always false", "check_cmd": "false"}],
            max_cycles=10,
            max_stalled_cycles=2,
            state_dir=self.state,
        )
        s1 = build_orchestrator_step(self.repo, check=True, advance_cycle=True, state_dir=self.state)
        self.assertEqual(s1["stalled_cycles"], 1)
        self.assertEqual(s1["decision"], "dispatch")
        s2 = build_orchestrator_step(self.repo, check=True, advance_cycle=True, state_dir=self.state)
        self.assertEqual(s2["stalled_cycles"], 2)
        self.assertEqual(s2["decision"], "stop")
        self.assertEqual(s2["stop_reason"], "plateau_reached")
        self.assertIn("stalled=2/2", render_orchestrator_step_text(s2))

        # Explicit --progress flag prevents stalling even when criterion count did not increase
        set_goal(
            self.repo,
            goal_id="goal-explicit-progress",
            objective="Explicit progress",
            criteria=[{"id": "c-wip", "description": "WIP", "check_cmd": "false"}],
            max_cycles=5,
            max_stalled_cycles=1,
            state_dir=self.state,
        )
        sp = json.loads(
            _run_mallet(
                "goal", "step", "--check", "--advance-cycle", "--progress",
                "--repo", str(self.repo), "--state-dir", str(self.state), "--format", "json",
            ).stdout
        )
        self.assertEqual(sp["stalled_cycles"], 0)
        self.assertEqual(sp["decision"], "dispatch")

    def test_terminal_pulse_suppresses_spawn_and_close_preserves_terminal_reason(self) -> None:
        forbidden_actions = {"spawn_worker", "s_curve_jump", "route_campaign", "delegate_review"}

        # 1. satisfied
        set_goal(
            self.repo,
            goal_id="goal-term-sat",
            objective="Satisfied goal",
            criteria=[{"id": "c1", "description": "True", "check_cmd": "true"}],
            max_cycles=5,
            max_stalled_cycles=2,
            state_dir=self.state,
        )
        check_goal(self.repo, advance_cycle=True, made_progress=True, state_dir=self.state)
        p_sat = compute_pulse(self.repo, max_active_workers=4, state_dir=self.state)
        act_kinds = [a["action"] for a in p_sat["orchestrator_actions"]]
        self.assertEqual(act_kinds, ["stop_goal_loop"])
        self.assertFalse(forbidden_actions & set(act_kinds))

        # Closing a satisfied goal preserves terminal_reason == 'goal_satisfied'
        closed_sat = close_goal(self.repo, reason="done", state_dir=self.state)
        self.assertEqual(closed_sat["status"], "closed")
        self.assertEqual(closed_sat["stop_reason"], "closed")
        self.assertEqual(closed_sat.get("terminal_reason"), "goal_satisfied")

        # 2. closed (with empty roster / spare capacity)
        p_closed = compute_pulse(self.repo, max_active_workers=4, state_dir=self.state)
        self.assertEqual([a["action"] for a in p_closed["orchestrator_actions"]], ["stop_goal_loop"])

        # 3. plateau_stopped
        set_goal(
            self.repo,
            goal_id="goal-term-stall",
            objective="Stalled goal",
            criteria=[{"id": "c1", "description": "False", "check_cmd": "false"}],
            max_cycles=5,
            max_stalled_cycles=1,
            state_dir=self.state,
        )
        check_goal(self.repo, advance_cycle=True, made_progress=False, state_dir=self.state)
        p_stall = compute_pulse(self.repo, max_active_workers=4, state_dir=self.state)
        self.assertEqual([a["action"] for a in p_stall["orchestrator_actions"]], ["stop_goal_loop"])

        # 4. budget_exhausted (max_cycles)
        set_goal(
            self.repo,
            goal_id="goal-term-budget",
            objective="Budget exhausted goal",
            criteria=[{"id": "c1", "description": "False", "check_cmd": "false"}],
            max_cycles=1,
            max_stalled_cycles=3,
            state_dir=self.state,
        )
        check_goal(self.repo, advance_cycle=True, made_progress=True, state_dir=self.state)
        p_budget = compute_pulse(self.repo, max_active_workers=4, state_dir=self.state)
        self.assertEqual([a["action"] for a in p_budget["orchestrator_actions"]], ["stop_goal_loop"])


if __name__ == "__main__":
    unittest.main()
