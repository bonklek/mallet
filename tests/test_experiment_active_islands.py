"""Unstarted default islands must not suppress real plateau escalation."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from mallet_cli.experiment_ledger import init_experiment, record_experiment, get_experiment_status
from mallet_cli.git_audit import init_repo


class TestExperimentActiveIslands(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name) / "repo"
        self.state = Path(tmp.name) / "state"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        init_repo(self.repo, state_dir=self.state)

    def init(self) -> dict:
        return init_experiment("synthetic-grind", "synthetic-score", "maximize", plateau_threshold=2,
                               repo=self.repo, state_dir=self.state)

    def record(self, island: str | None, score: float, status: str) -> dict:
        return record_experiment("synthetic-grind", score, status, island=island,
                                 repo=self.repo, state_dir=self.state)

    def next_action(self) -> dict:
        result = subprocess.run(
            [sys.executable, str(ROOT / "tools" / "mallet.py"), "next",
             "--repo", str(self.repo), "--state-dir", str(self.state), "--format", "json"],
            capture_output=True, text=True, timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def stall(self) -> dict:
        self.record("alternate", 10, "keep")
        self.record("alternate", 9, "revert")
        return self.record("alternate", 8, "revert")

    def test_only_started_alternate_island_can_trigger_next_escalation(self) -> None:
        self.init()
        self.stall()
        action = self.next_action()
        self.assertEqual(action["action"], "escalate_experiment")
        self.assertEqual(action["details"]["stalled_islands"], ["alternate"])

    def test_default_lane_participates_once_it_records_an_iteration(self) -> None:
        self.init()
        self.assertTrue(self.stall()["plateau_triggered"])
        r = self.record(None, 11, "keep")
        self.assertFalse(r["plateau_triggered"])
        self.assertEqual(set(r["islands"]), {"main", "alternate"})
        self.assertEqual(r["stalled_islands"], ["alternate"])

    def test_legacy_placeholder_removed_on_next_explicit_record(self) -> None:
        self.init()
        path = self.state / "experiments" / "synthetic-grind.json"
        ledger = json.loads(path.read_text(encoding="utf-8"))
        ledger["islands"]["main"] = {
            "best_score": None, "best_commit": None, "best_iteration": None,
            "iterations_count": 0, "consecutive_non_improving": 0,
            "plateau_triggered": False, "recommended_escalation": "continue",
        }
        path.write_text(json.dumps(ledger), encoding="utf-8")
        r = self.stall()
        self.assertTrue(r["plateau_triggered"])
        self.assertNotIn("main", r["islands"])
        self.assertEqual(get_experiment_status("synthetic-grind", repo=self.repo, state_dir=self.state)["stalled_islands"],
                         ["alternate"])


if __name__ == "__main__":
    unittest.main()
