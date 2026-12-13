"""Tests for pure-planning ticket engine (`tools/mallet_cli/ticket_planner.py`) and `mallet plan` CLI."""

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


def _run_mallet(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(MALLET_CLI), *args],
        capture_output=True,
        text=True,
        check=check,
    )


class TestTicketPlanner(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="mallet-plan-test-")
        base = Path(self._tmp.name)
        self.repo = base / "repo"
        self.state = base / "state"
        self.repo.mkdir()
        self.state.mkdir()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.email", "t@example.com"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.name", "T"], check=True)
        (self.repo / "src").mkdir()
        (self.repo / "src" / "alpha.py").write_text("def a():\n    return 1\n", encoding="utf-8")
        (self.repo / "src" / "beta.py").write_text("def b():\n    return 2\n", encoding="utf-8")
        (self.repo / "lib").mkdir()
        (self.repo / "lib" / "gamma.py").write_text("def c():\n    return 3\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "."], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", "init"], check=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _git_porcelain(self) -> str:
        return subprocess.run(
            ["git", "-C", str(self.repo), "status", "--porcelain"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()

    def test_pure_planning_immutability_dedup_and_idempotent_publish(self) -> None:
        # 1. detect (defaults to local-json when no tracker markers exist)
        det = _run_mallet("plan", "detect", "--repo", str(self.repo), "--state-dir", str(self.state), "--format", "json")
        det_doc = json.loads(det.stdout)
        self.assertEqual(det_doc["repo"], ".")
        self.assertEqual(det_doc["recommended"], "local-json")

        # 2. generate plan (pure planning -> repo stays 100% clean)
        gen = _run_mallet(
            "plan", "generate",
            "--repo", str(self.repo),
            "--state-dir", str(self.state),
            "--lens", "bugs",
            "--max-tickets", "10",
            "--tracker", "local-json",
            "--format", "json",
        )
        plan = json.loads(gen.stdout)
        self.assertEqual(plan["repo"], ".")
        self.assertEqual(plan["execution_mode"], "plan_only")
        self.assertEqual(plan["tracker"], "local-json")
        self.assertGreaterEqual(len(plan["tickets"]), 1)
        self.assertEqual(self._git_porcelain(), "")

        # Verify zero home-path leakage in persisted plan JSON
        plan_file = self.state / "plans" / f"{plan['plan_id']}.json"
        self.assertTrue(plan_file.is_file())
        raw_plan = plan_file.read_text(encoding="utf-8")
        self.assertNotIn("/Users/", raw_plan)
        self.assertNotIn("/home/", raw_plan)
        self.assertNotIn(str(self.repo), raw_plan)

        # 3. Repeated generate deduplicates ALL previously planned fingerprints
        gen2 = _run_mallet(
            "plan", "generate",
            "--repo", str(self.repo),
            "--state-dir", str(self.state),
            "--lens", "bugs",
            "--max-tickets", "10",
            "--tracker", "local-json",
            "--format", "json",
        )
        plan2 = json.loads(gen2.stdout)
        self.assertEqual(len(plan2["tickets"]), 0)
        self.assertGreaterEqual(plan2["skipped_duplicates"], len(plan["tickets"]))

        # 4. publish default (dry-run) writes ZERO issues
        pub_dry = _run_mallet(
            "plan", "publish",
            "--repo", str(self.repo),
            "--state-dir", str(self.state),
            "--plan-id", plan["plan_id"],
            "--format", "json",
        )
        dry_doc = json.loads(pub_dry.stdout)
        self.assertTrue(dry_doc["dry_run"])
        self.assertEqual(dry_doc["published_count"], 0)
        self.assertEqual(dry_doc["dry_run_count"], len(plan["tickets"]))
        issues_dir = self.state / "issues"
        self.assertFalse(issues_dir.exists() and list(issues_dir.glob("*.json")))

        # 5. publish --apply writes issues and marks tickets published
        pub_apply = _run_mallet(
            "plan", "publish",
            "--repo", str(self.repo),
            "--state-dir", str(self.state),
            "--plan-id", plan["plan_id"],
            "--apply",
            "--format", "json",
        )
        app_doc = json.loads(pub_apply.stdout)
        self.assertTrue(app_doc["apply"])
        self.assertEqual(app_doc["published_count"], len(plan["tickets"]))
        self.assertEqual(app_doc["error_count"], 0)
        self.assertEqual(len(list(issues_dir.glob("*.json"))), len(plan["tickets"]))

        # 6. Second --apply is 100% idempotent
        pub_again = _run_mallet(
            "plan", "publish",
            "--repo", str(self.repo),
            "--state-dir", str(self.state),
            "--plan-id", plan["plan_id"],
            "--apply",
            "--format", "json",
        )
        again_doc = json.loads(pub_again.stdout)
        self.assertEqual(again_doc["published_count"], 0)
        self.assertEqual(again_doc["skipped_already_published"], len(plan["tickets"]))

        # 7. list subcommand + markdown output + repo still 100% clean
        lst = _run_mallet("plan", "list", "--repo", str(self.repo), "--state-dir", str(self.state), "--format", "json")
        lst_doc = json.loads(lst.stdout)
        self.assertEqual(lst_doc["count"], 2)
        self.assertEqual(self._git_porcelain(), "")

    def test_budget_cap_and_markdown_rendering(self) -> None:
        from mallet_cli.ticket_planner import generate_ticket_plan, render_ticket_plan_markdown, render_ticket_plan_text

        (self.state / "config.json").write_text(
            json.dumps({"issues": {"max_open": 1}}),
            encoding="utf-8",
        )
        plan = generate_ticket_plan(
            self.repo,
            lenses=["bugs", "security"],
            max_tickets=5,
            tracker="local-json",
            state_dir=self.state,
        )
        self.assertEqual(len(plan["tickets"]), 1)
        self.assertGreaterEqual(plan["budget_capped"], 1)
        self.assertIn("Mallet Ticket Plan:", render_ticket_plan_text(plan))
        md = render_ticket_plan_markdown(plan)
        self.assertIn("# Mallet Ticket Plan", md)
        self.assertIn("plan_only", md)
        self.assertEqual(self._git_porcelain(), "")


if __name__ == "__main__":
    unittest.main()
