"""JSONL holdout checks require the current dataset, not stale manifest rows."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from mallet_cli.eval_splits import create_eval_split, check_eval_splits
from mallet_cli.mcp_server import call_tool


class TestLiveJsonlSplit(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name) / "repo"
        self.state = Path(tmp.name) / "state"
        self.repo.mkdir()
        self.dataset = self.repo / "cases.jsonl"
        self.rows = [{"id": f"case-{i}", "prompt": f"synthetic row {i}"} for i in range(10)]
        self.write(self.rows)
        self.split = create_eval_split(self.repo, "holdout", ["cases.jsonl"], state_dir=self.state)

    def write(self, rows: list[dict]) -> None:
        self.dataset.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")

    def check(self, lock_test: bool = False) -> dict:
        return check_eval_splits(self.repo, "holdout", lock_test=lock_test, state_dir=self.state)

    def test_live_cross_split_duplicate_does_not_pass_stale_manifest(self) -> None:
        train = self.split["splits"]["train"][0]["key"]
        test = self.split["splits"]["test"][0]["key"]
        replacement = next(row for row in self.rows if row["id"] == train)
        self.write([replacement if row["id"] == test else row for row in self.rows])
        result = subprocess.run(
            [sys.executable, str(ROOT / "tools" / "mallet.py"), "eval", "check-splits",
             "--split-id", "holdout", "--repo", str(self.repo), "--state-dir", str(self.state), "--format", "json"],
            capture_output=True, text=True, timeout=20,
        )
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertTrue(json.loads(result.stdout)["input_drift"])
        mcp = call_tool("mallet_eval_check_splits", {
            "repo": str(self.repo), "state_dir": str(self.state), "split_id": "holdout",
        })
        self.assertFalse(mcp["isError"])
        payload = json.loads(mcp["content"][0]["text"])
        self.assertFalse(payload["ok"])
        self.assertTrue(payload["input_drift"])

    def test_mutated_rows_cannot_be_sealed_as_original_holdout(self) -> None:
        self.rows[0]["prompt"] += " changed"
        self.write(self.rows)
        res = self.check(lock_test=True)
        self.assertFalse(res["ok"])
        self.assertTrue(res["input_drift"])
        self.assertFalse((self.state / "locks" / "eval-split-holdout-test.lock.json").exists())

    def test_missing_dataset_fails_closed(self) -> None:
        self.dataset.unlink()
        res = self.check()
        self.assertFalse(res["ok"])
        self.assertTrue(res["input_drift"])

    def test_clean_and_reordered_explicit_ids_still_pass(self) -> None:
        self.assertTrue(self.check()["ok"])
        self.write(list(reversed(self.rows)))
        self.assertTrue(self.check()["ok"])


if __name__ == "__main__":
    unittest.main()
