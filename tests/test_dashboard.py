"""Unit tests for the self-contained Mission Control HTML dashboard (`mallet_cli.dashboard`)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from mallet_cli.dashboard import (  # noqa: E402
    build_mission_control_data,
    render_mission_control_html,
    render_step_summary_markdown,
    write_mission_control_dashboard,
    write_step_summary_markdown,
)
from mallet_cli.evolve import init_evolve_archive, record_evolve_candidate  # noqa: E402
from mallet_cli.git_audit import init_repo  # noqa: E402
from mallet_cli.orchestrator import (  # noqa: E402
    check_goal,
    heartbeat_worker,
    register_worker,
    retire_worker,
    set_goal,
)
from mallet_cli.playbooks import add_playbook  # noqa: E402
from mallet_cli.verifier_guard import create_lock  # noqa: E402


class TestMissionControlDashboard(unittest.TestCase):
    def _make_repo(self) -> tuple[tempfile.TemporaryDirectory[str], Path, Path]:
        tmp = tempfile.TemporaryDirectory()
        root = Path(tmp.name) / "repo"
        state = Path(tmp.name) / "state"
        root.mkdir(parents=True)
        (root / "app.py").write_text("def run():\n    return 42\n", encoding="utf-8")
        (root / "test_app.py").write_text("assert True\n", encoding="utf-8")
        init_repo(root, state_dir=state)
        return tmp, root, state

    def test_empty_state_resilience_and_zero_home_path_leak(self) -> None:
        tmp, root, state = self._make_repo()
        try:
            data = build_mission_control_data(root, state_dir=state)
            self.assertEqual(data["repo"], ".")
            self.assertIsNone(data["goal"])
            self.assertEqual(data["goal_history"], [])
            self.assertEqual(data["roster"], [])
            self.assertEqual(data["playbooks"], [])
            self.assertEqual(data["evolve"]["archive_count"], 0)
            self.assertTrue(data["locks"]["ok"])

            html_doc = render_mission_control_html(data)
            self.assertTrue(html_doc.startswith("<!DOCTYPE html>"))
            self.assertIn("No active Goal Contract configured", html_doc)
            self.assertIn("No workers registered in roster", html_doc)
            self.assertNotIn("/Users/", json.dumps(data))
            self.assertNotIn("/home/", json.dumps(data))
            self.assertNotIn("/Users/", html_doc)
            self.assertNotIn("/home/", html_doc)
            self.assertNotIn(str(root), html_doc)
            self.assertNotIn(str(state), html_doc)
        finally:
            tmp.cleanup()

    def test_populated_dashboard_html_aria_tabs_filters_and_write(self) -> None:
        tmp, root, state = self._make_repo()
        try:
            set_goal(
                root,
                goal_id="goal-mission-demo",
                objective="Verify Mission Control telemetry aggregation",
                criteria=[
                    {"id": "c-pass", "description": "Passing check", "check_cmd": "python3 -c 'import sys; sys.exit(0)'"},
                    {"id": "c-fail", "description": "Failing check", "check_cmd": "python3 -c 'import sys; sys.exit(1)'"},
                ],
                max_cycles=5,
                max_stalled_cycles=3,
                state_dir=state,
            )
            check_goal(root, advance_cycle=True, made_progress=True, state_dir=state)

            hist_file = state / "orchestrator" / "goal-history.jsonl"
            hist_file.parent.mkdir(parents=True, exist_ok=True)
            hist_file.write_text(
                json.dumps(
                    {
                        "goal_id": "goal-prior",
                        "event": "satisfied",
                        "status": "satisfied",
                        "cycles_completed": 2,
                        "timestamp": "2026-01-01T00:00:00Z",
                    }
                )
                + "\n",
                encoding="utf-8",
            )

            register_worker(
                root,
                worker_id="impl-1",
                role="implementer",
                objective_area="Core module optimization",
                state_dir=state,
            )
            heartbeat_worker(root, worker_id="impl-1", made_progress=True, summary="Landed win", state_dir=state)
            register_worker(
                root,
                worker_id="scout-1",
                role="autocritique-scout",
                objective_area="Explore greenfield",
                state_dir=state,
            )
            retire_worker(root, worker_id="scout-1", reason="Completed survey", state_dir=state)

            add_playbook(
                root,
                playbook_id="pb-smoke",
                title="Smoke check",
                command="python3 -c 'print(1)'",
                applies_to=["*.py"],
                state_dir=state,
            )
            create_lock("demo-lock", ["test_app.py"], repo=root, state_dir=state)
            init_evolve_archive(
                root,
                run_id="evo-demo",
                target_artifact="app.py",
                evaluator_lock="demo-lock",
                state_dir=state,
            )
            record_evolve_candidate(
                root,
                run_id="evo-demo",
                candidate_id="cand-1",
                quality=0.9,
                efficiency=0.8,
                safety=1.0,
                state_dir=state,
            )

            out_rel = Path("docs/mission-control.html")
            res = write_mission_control_dashboard(root, out_rel, state_dir=state)
            self.assertEqual(res["repo"], ".")
            self.assertEqual(res["output"], "docs/mission-control.html")
            self.assertGreater(res["bytes"], 2000)
            self.assertEqual(res["goal_id"], "goal-mission-demo")
            self.assertEqual(res["goal_status"], "active")
            self.assertEqual(res["active_workers"], 1)
            self.assertEqual(res["retired_workers"], 1)
            self.assertTrue(res["locks_ok"])
            self.assertEqual(res["playbooks_count"], 1)
            self.assertEqual(res["evolve_archives"], 1)

            html_doc = (root / out_rel).read_text(encoding="utf-8")
            # Zero CDN / external assets
            self.assertNotIn("http://", html_doc)
            self.assertNotIn("https://", html_doc)
            self.assertNotIn("<script src=", html_doc)
            # ARIA landmarks, tabs, theme toggle, roster filters
            self.assertIn('role="main"', html_doc)
            self.assertIn('role="tablist"', html_doc)
            self.assertIn('id="tab-overview"', html_doc)
            self.assertIn('id="tab-goal-roster"', html_doc)
            self.assertIn('id="tab-compounding"', html_doc)
            self.assertIn('id="theme-toggle"', html_doc)
            self.assertIn('data-filter="all"', html_doc)
            self.assertIn('data-filter="active"', html_doc)
            self.assertIn('data-filter="retired"', html_doc)
            # Goal, Roster, Compounding & Locks content
            self.assertIn("goal-mission-demo", html_doc)
            self.assertIn("[PASS]", html_doc)
            self.assertIn("[FAIL]", html_doc)
            self.assertIn("goal-prior", html_doc)
            self.assertIn("impl-1", html_doc)
            self.assertIn("scout-1", html_doc)
            self.assertIn("pb-smoke", html_doc)
            self.assertIn("demo-lock", html_doc)
            self.assertIn("evo-demo", html_doc)
            self.assertIn("Eval Health", html_doc)
            data_snap = build_mission_control_data(root, state_dir=state)
            self.assertEqual(data_snap["eval_summary"], {"suites_count": 0, "splits_count": 0, "valid": True})
            md_snap = render_step_summary_markdown(data_snap)
            self.assertIn("Eval Health", md_snap)
            # Zero home-path leakage
            self.assertNotIn("/Users/", html_doc)
            self.assertNotIn("/home/", html_doc)
            self.assertNotIn(str(root), html_doc)
        finally:
            tmp.cleanup()

    def test_xss_escaping_on_dynamic_strings(self) -> None:
        payload = {
            "version": "1.0",
            "repo": ".",
            "generated_at": "2026-01-01T00:00:00Z",
            "goal": {
                "goal_id": "goal-xss",
                "objective": '<script>alert("obj")</script>',
                "status": "active",
                "cycles_completed": 1,
                "max_cycles": 5,
                "stop_reason": None,
                "success_criteria": [
                    {"id": "c1", "description": '<img src=x onerror="alert(1)">', "passed": False}
                ],
            },
            "goal_history": [],
            "pulse": {
                "s_curve_phase": "steep_growth",
                "wrights_law_slope_b": -0.25,
                "fpar_pct": 95.0,
                "rework_rate_pct": 2.0,
                "portfolio": {"exploit_pct": 50, "explore_pct": 25, "compound_pct": 25, "s_curve_jump_needed": False},
                "orchestrator_actions": [
                    {"action": "spawn", "target": "<svg onload=alert(2)>", "role": "implementer", "reason": "<b>hi</b>"}
                ],
            },
            "roster": [
                {
                    "worker_id": "w1",
                    "role": "implementer",
                    "status": "active",
                    "objective_area": '<script>alert("worker")</script>',
                    "progress_events": 1,
                    "cycles_without_progress": 0,
                    "retirement_threshold": 3,
                }
            ],
            "playbooks": [{"playbook_id": "pb1", "title": '<script>alert("pb")</script>', "status": "active", "uses": 1, "passes": 1, "failures": 0}],
            "locks": {"ok": True, "locks": []},
            "evolve": {"archive_count": 0, "archives": []},
        }
        html_doc = render_mission_control_html(payload)
        self.assertNotIn('<script>alert("obj")</script>', html_doc)
        self.assertNotIn('<script>alert("worker")</script>', html_doc)
        self.assertNotIn('<script>alert("pb")</script>', html_doc)
        self.assertNotIn('<img src=x onerror="alert(1)">', html_doc)
        self.assertNotIn("<svg onload=alert(2)>", html_doc)
        self.assertIn("&lt;script&gt;alert(&quot;obj&quot;)&lt;/script&gt;", html_doc)
        self.assertIn("&lt;img src=x onerror=&quot;alert(1)&quot;&gt;", html_doc)

    def test_step_summary_markdown_empty_populated_write_and_zero_home_leak(self) -> None:
        tmp, root, state = self._make_repo()
        try:
            # 1. Empty state safety
            empty_data = build_mission_control_data(root, state_dir=state)
            empty_md = render_step_summary_markdown(empty_data)
            self.assertIn("# Mallet Mission Control", empty_md)
            self.assertIn("## Goal Contract", empty_md)
            self.assertIn("No active Goal Contract configured", empty_md)
            self.assertIn("## 3-Axis Portfolio & Guards", empty_md)
            self.assertNotIn("/Users/", empty_md)
            self.assertNotIn("/home/", empty_md)

            # 2. Populated state + write_step_summary_markdown + home-path redaction
            set_goal(
                root,
                goal_id="goal-ci-bridge",
                objective="Verify CI step summary",
                criteria=[
                    {"id": "c-ok", "description": "Passes cleanly in /Users/alice/repo", "check_cmd": "python3 -c 'import sys; sys.exit(0)'"},
                    {"id": "c-no", "description": "Fails cleanly in /home/bob/work", "check_cmd": "python3 -c 'import sys; sys.exit(1)'"},
                ],
                max_cycles=4,
                max_stalled_cycles=2,
                state_dir=state,
            )
            check_goal(root, advance_cycle=True, made_progress=True, state_dir=state)
            register_worker(root, worker_id="w-1", role="implementer", objective_area="CI", state_dir=state)
            add_playbook(root, playbook_id="pb-ci", title="CI check", command="python3 -c 'print(1)'", applies_to=["*.py"], state_dir=state)
            create_lock("ci-lock", ["test_app.py"], repo=root, state_dir=state)

            out_rel = Path("docs/step-summary.md")
            res = write_step_summary_markdown(root, out_rel, state_dir=state)
            self.assertEqual(res["repo"], ".")
            self.assertEqual(res["output"], "docs/step-summary.md")
            self.assertEqual(res["goal_id"], "goal-ci-bridge")
            self.assertTrue(res["locks_ok"])

            md = (root / out_rel).read_text(encoding="utf-8")
            self.assertIn("# Mallet Mission Control", md)
            self.assertIn("`goal-ci-bridge`", md)
            self.assertIn("| `c-ok` | `PASS` |", md)
            self.assertIn("| `c-no` | `FAIL` |", md)
            self.assertIn("`1` active / `0` retired", md)
            self.assertIn("| Playbooks | `1` |", md)
            self.assertIn("| Strict Verifier Locks | `1` (`OK`) |", md)
            self.assertNotIn("/Users/", md)
            self.assertNotIn("/home/", md)
            self.assertIn("~/repo", md)
            self.assertIn("~/work", md)
        finally:
            tmp.cleanup()

    def test_nan_inf_metrics_pipe_newline_injection_and_corrupt_history_resilience(self) -> None:
        # 1. NaN/Inf/None/bool/non-numeric metrics + pipe/CRLF injection in HTML & Markdown
        dirty_payload = {
            "version": "1.0",
            "repo": ".",
            "generated_at": "2026-12-13T00:00:00Z",
            "goal": {
                "goal_id": "goal|pipe\nid",
                "objective": "Obj | with\r\nnewlines",
                "status": "active",
                "cycles_completed": None,
                "max_cycles": float("nan"),
                "success_criteria": [
                    {"id": "c|1", "description": "Col1 | Col2\r\nLine2", "passed": True},
                ],
            },
            "goal_history": [],
            "pulse": {
                "s_curve_phase": "foothill",
                "wrights_law_slope_b": float("nan"),
                "fpar_pct": float("inf"),
                "rework_rate_pct": float("-inf"),
                "portfolio": {
                    "exploit_pct": float("nan"),
                    "explore_pct": "bad",
                    "compound_pct": None,
                    "recommended_axis": "compound",
                },
                "orchestrator_actions": [],
            },
            "roster": [{"worker_id": "w1", "role": "impl", "status": "active", "cycles_without_progress": None, "retirement_threshold": "bad"}],
            "playbooks": [],
            "locks": {"ok": True, "locks": []},
            "evolve": {"archive_count": 0, "archives": []},
        }
        html_doc = render_mission_control_html(dirty_payload)
        self.assertIn("n/a", html_doc)
        self.assertNotIn("nan%", html_doc.lower())
        self.assertNotIn("inf%", html_doc.lower())

        md_doc = render_step_summary_markdown(dirty_payload)
        self.assertIn("**Wright's Law `slope_b`:** `n/a`", md_doc)
        self.assertIn("`c\\|1`", md_doc)
        self.assertIn("Col1 \\| Col2  Line2", md_doc)
        # Ensure every table row stays on a single line
        for line in md_doc.splitlines():
            if line.startswith("| `c\\|1`"):
                self.assertNotIn("\n", line)

        # 2. Partially initialized state dir + corrupt/binary goal-history.jsonl still recovers valid entry
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "bare-repo"
            state = Path(tmp) / "partial-state"
            root.mkdir()
            (state / "orchestrator").mkdir(parents=True)
            valid_row = json.dumps({"goal_id": "goal-good", "event": "closed", "status": "closed", "cycles_completed": 2})
            (state / "orchestrator" / "goal-history.jsonl").write_bytes(
                b"\n{broken json\n[1,2,3]\n\xff\xfe\n" + valid_row.encode("utf-8") + b"\n"
            )
            data = build_mission_control_data(root, state_dir=state)
            self.assertEqual(len(data["goal_history"]), 1)
            self.assertEqual(data["goal_history"][0]["goal_id"], "goal-good")


if __name__ == "__main__":
    unittest.main()
