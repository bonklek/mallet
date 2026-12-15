"""Tests for reusable Goal Contract templates and append-only goal lifecycle history."""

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
from mallet_cli.orchestrator import check_goal, close_goal, get_goal_status, set_goal
from mallet_cli.orchestrator_templates import (
    append_goal_history,
    apply_goal_template,
    get_goal_history,
    list_goal_templates,
)


def _run_mallet(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(MALLET_CLI), *args],
        capture_output=True,
        text=True,
        check=check,
    )


class TestOrchestratorTemplatesAndHistory(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="mallet-goal-tpl-test-")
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

    def test_list_and_apply_goal_templates_and_reject_unknown(self) -> None:
        listing = list_goal_templates()
        ids = {t["template_id"] for t in listing["templates"]}
        self.assertEqual(listing["count"], 7)
        self.assertEqual(
            ids,
            {"sub-700-loc", "visual-docs", "ci-and-locks", "coverage-hardening", "mutation-gate", "code-golf", "meta-eval-gate"},
        )

        applied_meta = apply_goal_template(
            self.repo,
            "meta-eval-gate",
            goal_id="goal-custom-meta-eval",
            max_cycles=4,
            max_stalled_cycles=2,
            state_dir=self.state,
        )
        self.assertEqual(applied_meta["goal_id"], "goal-custom-meta-eval")
        self.assertEqual(applied_meta["template_id"], "meta-eval-gate")
        self.assertIn("eval validate", applied_meta["success_criteria"][0]["check_cmd"])
        self.assertIn("playbook verify", applied_meta["success_criteria"][1]["check_cmd"])

        applied_golf = apply_goal_template(
            self.repo,
            "code-golf",
            goal_id="goal-custom-golf",
            max_cycles=4,
            max_stalled_cycles=2,
            state_dir=self.state,
        )
        self.assertEqual(applied_golf["goal_id"], "goal-custom-golf")
        self.assertEqual(applied_golf["template_id"], "code-golf")
        self.assertEqual(len(applied_golf["success_criteria"]), 2)
        self.assertIn("golf score", applied_golf["success_criteria"][0]["check_cmd"])
        self.assertIn("--max-bytes", applied_golf["success_criteria"][0]["check_cmd"])
        self.assertIn("verify-lock check-all", applied_golf["success_criteria"][1]["check_cmd"])

        applied_mut = apply_goal_template(
            self.repo,
            "mutation-gate",
            goal_id="goal-custom-mut",
            max_cycles=4,
            max_stalled_cycles=2,
            state_dir=self.state,
        )
        self.assertEqual(applied_mut["goal_id"], "goal-custom-mut")
        self.assertEqual(applied_mut["template_id"], "mutation-gate")
        self.assertEqual(len(applied_mut["success_criteria"]), 2)
        self.assertIn("--fail-below 0.75", applied_mut["success_criteria"][0]["check_cmd"])

        applied = apply_goal_template(
            self.repo,
            "sub-700-loc",
            goal_id="goal-custom-loc",
            max_cycles=4,
            max_stalled_cycles=2,
            state_dir=self.state,
        )
        self.assertEqual(applied["goal_id"], "goal-custom-loc")
        self.assertEqual(applied["template_id"], "sub-700-loc")
        self.assertEqual(applied["max_cycles"], 4)
        self.assertEqual(applied["max_stalled_cycles"], 2)
        self.assertEqual(applied["repo"], ".")
        self.assertEqual(len(applied["success_criteria"]), 2)

        persisted = get_goal_status(self.repo, state_dir=self.state)
        self.assertIsNotNone(persisted)
        self.assertEqual(persisted["goal_id"], "goal-custom-loc")

        with self.assertRaises(ValueError):
            apply_goal_template(self.repo, "nonexistent-template", state_dir=self.state)

    def test_goal_history_records_replaced_satisfied_stalled_max_cycles_and_closed(self) -> None:
        # 1. Initial goal -> replaced when second goal is set
        set_goal(
            self.repo,
            goal_id="goal-first",
            objective="First objective",
            criteria=[{"id": "c1", "description": "Always true", "check_cmd": "true"}],
            max_cycles=3,
            max_stalled_cycles=2,
            state_dir=self.state,
        )
        # 2. Check -> satisfied (records 'satisfied')
        sat = check_goal(self.repo, advance_cycle=True, made_progress=True, state_dir=self.state)
        self.assertEqual(sat["status"], "satisfied")

        # 3. Replace with a failing goal (records 'replaced' for goal-first) -> stall to plateau (records 'stalled')
        set_goal(
            self.repo,
            goal_id="goal-second",
            objective="Second objective",
            criteria=[{"id": "c-fail", "description": "Always false", "check_cmd": "false"}],
            max_cycles=5,
            max_stalled_cycles=1,
            state_dir=self.state,
        )
        stalled = check_goal(self.repo, advance_cycle=True, made_progress=False, state_dir=self.state)
        self.assertEqual(stalled["status"], "plateau_stopped")

        # 4. Replace with max_cycles=1 goal -> exhaust budget (records 'max_cycles')
        set_goal(
            self.repo,
            goal_id="goal-third",
            objective="Third objective",
            criteria=[{"id": "c-fail", "description": "Always false", "check_cmd": "false"}],
            max_cycles=1,
            max_stalled_cycles=3,
            state_dir=self.state,
        )
        exhausted = check_goal(self.repo, advance_cycle=True, made_progress=True, state_dir=self.state)
        self.assertEqual(exhausted["status"], "budget_exhausted")

        # 5. Close goal (records 'closed')
        closed = close_goal(self.repo, reason="Wrap up", state_dir=self.state)
        self.assertEqual(closed["status"], "closed")

        # Inject a corrupt line into goal-history.jsonl to verify graceful resilience
        hist_file = self.state / "orchestrator" / "goal-history.jsonl"
        with hist_file.open("a", encoding="utf-8") as fh:
            fh.write("{corrupt json line\n")

        hist = get_goal_history(self.repo, limit=10, state_dir=self.state)
        self.assertEqual(hist["repo"], ".")
        self.assertEqual(hist["total_events"], 6)
        events = [e["event"] for e in hist["events"]]
        self.assertEqual(events, ["closed", "max_cycles", "replaced", "stalled", "replaced", "satisfied"])
        # Verify portable repo="." and zero local home path leaks
        raw_text = hist_file.read_text(encoding="utf-8")
        self.assertNotIn(str(self.repo), raw_text)
        self.assertNotIn(str(self.state), raw_text)

        # Limit parameter works cleanly
        limited = get_goal_history(self.repo, limit=2, state_dir=self.state)
        self.assertEqual(limited["count"], 2)
        self.assertEqual([e["event"] for e in limited["events"]], ["closed", "max_cycles"])

    def test_cli_and_mcp_goal_templates_and_history(self) -> None:
        # CLI: mallet goal template list --format json
        list_proc = _run_mallet("goal", "template", "list", "--format", "json")
        list_data = json.loads(list_proc.stdout)
        self.assertEqual(list_data["count"], 7)

        # CLI: mallet goal template apply --template ci-and-locks
        apply_proc = _run_mallet(
            "goal", "template", "apply",
            "--template", "ci-and-locks",
            "--goal-id", "goal-cli-ci",
            "--max-cycles", "5",
            "--repo", str(self.repo),
            "--state-dir", str(self.state),
            "--format", "json",
        )
        apply_data = json.loads(apply_proc.stdout)
        self.assertEqual(apply_data["goal_id"], "goal-cli-ci")
        self.assertEqual(apply_data["template_id"], "ci-and-locks")

        # CLI: close + history
        _run_mallet("goal", "close", "--reason", "done", "--repo", str(self.repo), "--state-dir", str(self.state))
        hist_proc = _run_mallet(
            "goal", "history", "--limit", "5", "--repo", str(self.repo), "--state-dir", str(self.state), "--format", "json"
        )
        hist_data = json.loads(hist_proc.stdout)
        self.assertGreaterEqual(hist_data["count"], 1)
        self.assertEqual(hist_data["events"][0]["event"], "closed")

        # MCP: mallet_goal_manage template_list, template_apply, history
        mcp_list = _dispatch_mallet_goal_manage({"action": "template_list"})
        self.assertEqual(mcp_list["count"], 7)

        mcp_apply = _dispatch_mallet_goal_manage(
            {
                "action": "template_apply",
                "template_id": "visual-docs",
                "goal_id": "goal-mcp-docs",
                "max_cycles": 4,
                "repo": str(self.repo),
                "state_dir": str(self.state),
            }
        )
        self.assertEqual(mcp_apply["goal_id"], "goal-mcp-docs")
        self.assertEqual(mcp_apply["template_id"], "visual-docs")

        mcp_hist = _dispatch_mallet_goal_manage(
            {"action": "history", "limit": 5, "repo": str(self.repo), "state_dir": str(self.state)}
        )
        self.assertGreaterEqual(mcp_hist["count"], 2)
        self.assertEqual(mcp_hist["events"][0]["event"], "replaced")

        # Direct append_goal_history validation
        with self.assertRaises(ValueError):
            append_goal_history(self.repo, {}, "closed", state_dir=self.state)

    def test_corrupt_binary_history_invalid_limits_and_invalid_template_ids(self) -> None:
        # Invalid limit values rejected
        for bad_limit in (0, -1, True, False, "5"):
            with self.assertRaises(ValueError):
                get_goal_history(self.repo, limit=bad_limit, state_dir=self.state)  # type: ignore[arg-type]

        # Invalid/unknown template_id values rejected
        for bad_tpl in ("", "   ", "unknown-tpl", None, 123):
            with self.assertRaises(ValueError):
                apply_goal_template(self.repo, bad_tpl, state_dir=self.state)  # type: ignore[arg-type]

        # append_goal_history tolerates None numeric fields and non-list criteria
        rec = append_goal_history(
            self.repo,
            {
                "goal_id": "goal-none-fields",
                "cycles_completed": None,
                "max_cycles": None,
                "stalled_cycles": None,
                "success_criteria": None,
            },
            "closed",
            state_dir=self.state,
        )
        self.assertEqual(rec["cycles_completed"], 0)
        self.assertEqual(rec["criteria_total"], 0)

        # Corrupt / blank / non-dict / non-UTF-8 lines in goal-history.jsonl are skipped cleanly
        hist_file = self.state / "orchestrator" / "goal-history.jsonl"
        existing = hist_file.read_bytes()
        hist_file.write_bytes(b"\n   \n{bad json\n[1,2,3]\n\xff\xfe\x00\n" + existing)
        hist = get_goal_history(self.repo, limit=10, state_dir=self.state)
        self.assertEqual(hist["count"], 1)
        self.assertEqual(hist["events"][0]["goal_id"], "goal-none-fields")


if __name__ == "__main__":
    unittest.main()
