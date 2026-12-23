"""Expose the existing holdout-reuse ledger through real CLI calls."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class TestSplitReuseCli(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name) / "repo"
        self.state = Path(tmp.name) / "state"
        self.repo.mkdir()
        rows = [{"id": f"case-{i}", "prompt": f"synthetic case {i}"} for i in range(10)]
        (self.repo / "cases.jsonl").write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")
        self.call("split", "--split-id", "heldout", "--inputs", "cases.jsonl")

    def call(self, *args: str, format: str = "json") -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, str(ROOT / "tools" / "mallet.py"), "eval", *args,
                               "--repo", str(self.repo), "--state-dir", str(self.state), "--format", format],
                              capture_output=True, text=True, timeout=20, check=True)

    def record(self, candidate: str, branch: str, split: str = "test") -> dict:
        digest = f"sha256:{hashlib.sha256(candidate.encode()).hexdigest()}"
        return json.loads(self.call(
            "record-split-evaluation", "--split-id", "heldout", "--candidate-digest", digest,
            "--split-name", split, "--branch", branch,
        ).stdout)

    def report(self, split: str = "test") -> dict:
        return json.loads(self.call("split-reuse-report", "--split-id", "heldout", "--split-name", split).stdout)

    def test_actual_cli_tracks_replays_and_distinct_test_candidates_across_processes(self) -> None:
        self.assertEqual(self.report()["total_evaluations"], 0)
        first = self.record("synthetic A", "main")
        self.assertFalse(first["reuse_warning"])
        self.assertFalse(first["is_replay"])
        replay = self.record("synthetic A", "alternate")
        self.assertTrue(replay["is_replay"])
        self.assertFalse(replay["reuse_warning"])
        second = self.record("synthetic B", "alternate")
        self.assertTrue(second["reuse_warning"])
        report = self.report()
        self.assertEqual(report["distinct_candidates_count"], 2)
        self.assertEqual(report["replays_count"], 1)
        self.assertEqual(report["total_evaluations"], 3)
        self.assertEqual(report["branches"], ["main", "alternate"])
        text = self.call("split-reuse-report", "--split-id", "heldout", format="text").stdout
        self.assertIn("exploratory", text)

    def test_validation_reuse_remains_separate_from_heldout_warning(self) -> None:
        self.record("synthetic A", "main", "val")
        self.record("synthetic B", "main", "val")
        self.assertFalse(self.report("val")["reuse_warning"])
        self.assertEqual(self.report()["total_evaluations"], 0)


if __name__ == "__main__":
    unittest.main()
