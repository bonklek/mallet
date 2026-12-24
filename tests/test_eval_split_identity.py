"""Regression controls for durable split identities and evidence."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parents[1] / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from mallet_cli.eval_splits import (
    check_eval_splits, create_eval_split, get_split_reuse_report, record_split_evaluation,
)
from mallet_cli.git_audit import init_repo


class TestEvalSplitIdentity(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "repo"
        self.state = Path(self.tmp.name) / "state"
        (self.root / "cases").mkdir(parents=True)
        for i in range(10):
            (self.root / "cases" / f"{i}.txt").write_text(f"synthetic case {i}", encoding="utf-8")
        init_repo(self.root, state_dir=self.state)
        self.manifest = self.state / "evals" / "splits" / "bench.json"

    def create(self, split_id: str = "bench", seed: int = 42) -> dict:
        return create_eval_split(
            self.root, split_id, ["cases/*.txt"], seed=seed, state_dir=self.state,
        )

    def test_exact_repeat_preserves_lock_and_manifest_bytes(self) -> None:
        self.create()
        self.assertTrue(check_eval_splits(self.root, "bench", lock_test=True, state_dir=self.state)["ok"])
        before = self.manifest.read_bytes()
        result = self.create()
        self.assertEqual(result["test_lock_id"], "eval-split-bench-test")
        self.assertEqual(self.manifest.read_bytes(), before)
        self.assertTrue(check_eval_splits(self.root, "bench", lock_test=True, state_dir=self.state)["ok"])

    def test_split_id_cannot_be_rebound_to_new_seed_or_content(self) -> None:
        self.create()
        record_split_evaluation(self.root, "bench", "candidate-a", state_dir=self.state)
        before = self.manifest.read_bytes()
        with self.assertRaisesRegex(ValueError, "new split"):
            self.create(seed=43)
        (self.root / "cases" / "0.txt").write_text("changed synthetic case", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "new split"):
            self.create()
        self.assertEqual(self.manifest.read_bytes(), before)
        self.assertEqual(get_split_reuse_report(self.root, "bench", state_dir=self.state)["distinct_candidates_count"], 1)
        fresh = self.create(split_id="bench-v2")
        self.assertEqual(fresh["split_id"], "bench-v2")
        self.assertEqual(get_split_reuse_report(self.root, "bench-v2", state_dir=self.state)["total_evaluations"], 0)

    def test_missing_manifest_with_reuse_history_cannot_be_recreated(self) -> None:
        self.create()
        record_split_evaluation(self.root, "bench", "candidate-a", state_dir=self.state)
        self.manifest.unlink()
        with self.assertRaisesRegex(ValueError, "new split"):
            self.create()
        self.assertFalse(self.manifest.exists())

    def test_missing_manifest_with_test_lock_cannot_be_recreated(self) -> None:
        self.create()
        self.assertTrue(check_eval_splits(self.root, "bench", lock_test=True, state_dir=self.state)["ok"])
        self.manifest.unlink()
        with self.assertRaisesRegex(ValueError, "new split"):
            self.create()
        self.assertFalse(self.manifest.exists())


if __name__ == "__main__":
    unittest.main()
