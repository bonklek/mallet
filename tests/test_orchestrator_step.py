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

    def test_goal_pause_resume_amend_deferred_actions_and_broken_pipe(self) -> None:
        from mallet_cli.orchestrator import amend_goal, pause_goal, resume_goal
        from mallet_cli.orchestrator_templates import get_goal_history

        set_goal(
            self.repo,
            goal_id="goal-life-1",
            objective="Lifecycle test",
            criteria=[{"id": "c1", "description": "Fails initially", "check_cmd": "false"}],
            max_cycles=5,
            max_stalled_cycles=3,
            state_dir=self.state,
        )
        # Advance 1 cycle so cycles_completed == 1, stalled_cycles == 1
        check_goal(self.repo, advance_cycle=True, made_progress=False, state_dir=self.state)

        # Pause -> preserves cycles & stalled, pulse emits stop_goal_loop with reason='paused' and ZERO spawn
        paused = pause_goal(self.repo, reason="maintenance window", state_dir=self.state)
        self.assertEqual(paused["status"], "paused")
        self.assertFalse(paused["continue_loop"])
        self.assertEqual(paused["cycles_completed"], 1)
        self.assertEqual(paused["stalled_cycles"], 1)
        self.assertEqual(paused["pause_reason"], "maintenance window")
        self.assertIsNotNone(paused["paused_at"])

        p_paused = compute_pulse(self.repo, max_active_workers=4, state_dir=self.state)
        self.assertEqual([a["action"] for a in p_paused["orchestrator_actions"]], ["stop_goal_loop"])
        self.assertEqual(p_paused["orchestrator_actions"][0]["reason"], "paused")

        # Amend while paused: add criterion + raise max_cycles (never resets cycles/stalled)
        amended = amend_goal(
            self.repo,
            add_criteria=[{"id": "c2", "description": "Second check", "check_cmd": "true"}],
            max_cycles=8,
            state_dir=self.state,
        )
        self.assertEqual(amended["max_cycles"], 8)
        self.assertEqual(amended["cycles_completed"], 1)
        self.assertEqual(amended["stalled_cycles"], 1)
        self.assertEqual([c["id"] for c in amended["success_criteria"]], ["c1", "c2"])

        # Reject duplicate criterion ID and shrinking max_cycles
        with self.assertRaises(ValueError):
            amend_goal(
                self.repo,
                add_criteria=[{"id": "c1", "description": "Dup", "check_cmd": "true"}],
                state_dir=self.state,
            )
        with self.assertRaises(ValueError):
            amend_goal(self.repo, max_cycles=4, state_dir=self.state)

        # Resume -> active, continue_loop=True, history contains paused/amended/resumed
        resumed = resume_goal(self.repo, state_dir=self.state)
        self.assertEqual(resumed["status"], "active")
        self.assertTrue(resumed["continue_loop"])
        self.assertIsNone(resumed["paused_at"])
        hist_events = [e["event"] for e in get_goal_history(self.repo, limit=10, state_dir=self.state)["events"]]
        self.assertIn("paused", hist_events)
        self.assertIn("amended", hist_events)
        self.assertIn("resumed", hist_events)

        # CLI & MCP pause/resume/amend smoke check
        _run_mallet("goal", "pause", "--reason", "cli pause", "--repo", str(self.repo), "--state-dir", str(self.state))
        mcp_resumed = _dispatch_mallet_goal_manage({"action": "resume", "repo": str(self.repo), "state_dir": str(self.state)})
        self.assertEqual(mcp_resumed["status"], "active")
        mcp_amended = _dispatch_mallet_goal_manage(
            {
                "action": "amend",
                "repo": str(self.repo),
                "state_dir": str(self.state),
                "criteria": [{"id": "c3", "description": "Third", "check_cmd": "true"}],
                "max_cycles": 10,
            }
        )
        self.assertEqual(mcp_amended["max_cycles"], 10)
        self.assertEqual(len(mcp_amended["success_criteria"]), 3)

        # deferred_actions > 0 when > 5 actions generated (6 stalled workers -> 6 retire + 1 spawn = 7 -> deferred >= 2)
        for i in range(6):
            register_worker(
                self.repo,
                worker_id=f"w-def-{i}",
                role="implementer",
                objective_area=f"area-{i}",
                assigned_paths=[f"pkg_{i}/a.py"],
                retirement_threshold=1,
                state_dir=self.state,
            )
            heartbeat_worker(self.repo, worker_id=f"w-def-{i}", made_progress=False, state_dir=self.state)
        p_def = compute_pulse(self.repo, max_active_workers=8, state_dir=self.state)
        self.assertEqual(len(p_def["orchestrator_actions"]), 5)
        self.assertGreaterEqual(p_def["deferred_actions"], 2)

        # BrokenPipeError clean exit (0, no Python traceback on stderr)
        pipe_proc = subprocess.Popen(
            [sys.executable, str(MALLET_CLI), "status", "--repo", str(self.repo), "--state-dir", str(self.state), "--format", "json"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        assert pipe_proc.stdout is not None and pipe_proc.stderr is not None
        pipe_proc.stdout.close()
        err_text = pipe_proc.stderr.read()
        rc = pipe_proc.wait(timeout=10)
        pipe_proc.stderr.close()
        self.assertEqual(rc, 0, msg=f"BrokenPipeError did not exit 0: stderr={err_text!r}")
        self.assertNotIn("Traceback", err_text)
        self.assertNotIn("BrokenPipeError", err_text)

    def test_milestone_ownership_pulse_require_satisfied_and_meta_record_flags(self) -> None:
        from mallet_cli.campaign import add_milestone, init_campaign
        from mallet_cli.orchestrator import retire_worker

        init_campaign(
            campaign_id="camp-own",
            title="Milestone Ownership Campaign",
            area="orchestrator",
            north_star="Zero duplicate milestone claims",
            repo=self.repo,
            state_dir=self.state,
        )
        add_milestone(
            campaign_id="camp-own",
            title="First milestone",
            lens="architecture",
            verify_cmd="true",
            repo=self.repo,
            state_dir=self.state,
        )
        long_title = "Second milestone with a deliberately verbose title exceeding sixty characters total"
        add_milestone(
            campaign_id="camp-own",
            title=long_title,
            lens="architecture",
            verify_cmd="true",
            repo=self.repo,
            state_dir=self.state,
        )

        # Unclaimed -> pulse points to milestone #0
        p0 = compute_pulse(self.repo, state_dir=self.state)
        r0 = [a for a in p0["orchestrator_actions"] if a["action"] == "route_campaign" and a["target"] == "camp-own"]
        self.assertEqual(len(r0), 1)
        self.assertEqual(r0[0]["milestone_index"], 0)
        self.assertEqual(r0[0]["milestone_title"], "First milestone")

        # Claim milestone #0 via CLI -> pulse points to unclaimed milestone #1 with <=60-char title
        reg_proc = _run_mallet(
            "roster", "register",
            "--repo", str(self.repo),
            "--state-dir", str(self.state),
            "--worker-id", "impl-m0",
            "--role", "implementer",
            "--objective-area", "m0",
            "--assigned-path", "src/m0.py",
            "--campaign-id", "camp-own",
            "--milestone-index", "0",
            "--format", "json",
        )
        reg_doc = json.loads(reg_proc.stdout)
        self.assertEqual(reg_doc["campaign_id"], "camp-own")
        self.assertEqual(reg_doc["milestone_index"], 0)

        p1 = compute_pulse(self.repo, state_dir=self.state)
        r1 = [a for a in p1["orchestrator_actions"] if a["action"] == "route_campaign" and a["target"] == "camp-own"]
        self.assertEqual(len(r1), 1)
        self.assertEqual(r1[0]["milestone_index"], 1)
        self.assertLessEqual(len(r1[0]["milestone_title"]), 60)

        # Claim milestone #1 -> all pending milestones owned -> no redundant route_campaign
        register_worker(
            self.repo,
            worker_id="impl-m1",
            role="implementer",
            objective_area="m1",
            assigned_paths=["src/m1.py"],
            campaign_id="camp-own",
            milestone_index=1,
            state_dir=self.state,
        )
        p2 = compute_pulse(self.repo, state_dir=self.state)
        r2 = [a for a in p2["orchestrator_actions"] if a["action"] == "route_campaign" and a["target"] == "camp-own"]
        self.assertEqual(r2, [])

        # Retire impl-m0 -> milestone #0 surfaces again
        retire_worker(self.repo, worker_id="impl-m0", reason="handoff", state_dir=self.state)
        p3 = compute_pulse(self.repo, state_dir=self.state)
        r3 = [a for a in p3["orchestrator_actions"] if a["action"] == "route_campaign" and a["target"] == "camp-own"]
        self.assertEqual(len(r3), 1)
        self.assertEqual(r3[0]["milestone_index"], 0)

        # Fail-closed mallet goal check --require-satisfied
        set_goal(
            self.repo,
            goal_id="goal-req-fail",
            objective="Fail closed check",
            criteria=[{"id": "c-f", "description": "Fails", "check_cmd": "false"}],
            state_dir=self.state,
        )
        chk_no_req = _run_mallet(
            "goal", "check", "--repo", str(self.repo), "--state-dir", str(self.state), "--format", "json", check=False
        )
        self.assertEqual(chk_no_req.returncode, 0)
        chk_req_fail = _run_mallet(
            "goal", "check", "--require-satisfied", "--repo", str(self.repo), "--state-dir", str(self.state), "--format", "json", check=False
        )
        self.assertEqual(chk_req_fail.returncode, 1)

        set_goal(
            self.repo,
            goal_id="goal-req-pass",
            objective="Pass check",
            criteria=[{"id": "c-p", "description": "Passes", "check_cmd": "true"}],
            state_dir=self.state,
        )
        chk_req_pass = _run_mallet(
            "goal", "check", "--require-satisfied", "--repo", str(self.repo), "--state-dir", str(self.state), "--format", "json", check=False
        )
        self.assertEqual(chk_req_pass.returncode, 0)
        self.assertEqual(json.loads(chk_req_pass.stdout)["status"], "satisfied")

        # mallet meta record --outcome / --review-revisions / --ci-attempts CLI dispatch
        meta_proc = _run_mallet(
            "meta", "record",
            "--repo", str(self.repo),
            "--state-dir", str(self.state),
            "--campaign-id", "camp-own",
            "--lens", "architecture",
            "--outcome", "abstained_negative",
            "--review-revisions", "2",
            "--ci-attempts", "3",
            "--format", "json",
        )
        self.assertEqual(meta_proc.returncode, 0)
        meta_doc = json.loads(meta_proc.stdout)
        self.assertEqual(meta_doc["campaign_id"], "camp-own")
        self.assertEqual(meta_doc["outcome"], "abstained_negative")
        self.assertEqual(meta_doc["verified_win"], False)
        self.assertEqual(meta_doc["review_revisions"], 2)
        self.assertEqual(meta_doc["ci_attempts"], 3)


if __name__ == "__main__":
    unittest.main()
