"""Tests for persistent eval-split reuse tracking across restarts and branches."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from mallet_cli.eval_splits import (  # noqa: E402
    check_eval_splits,
    create_eval_split,
    get_split_reuse_report,
    record_split_evaluation,
)


class TestEvalSplitReuse(unittest.TestCase):
    def _make_file_repo(self) -> tuple[tempfile.TemporaryDirectory[str], Path, Path]:
        tmp = tempfile.TemporaryDirectory()
        root = Path(tmp.name) / "repo"
        state = Path(tmp.name) / "state"
        (root / "eval_cases").mkdir(parents=True)
        state.mkdir(parents=True)
        for i in range(10):
            (root / "eval_cases" / f"case_{i:02d}.txt").write_text(
                f"synthetic case {i}\n", encoding="utf-8"
            )
        return tmp, root, state

    def test_split_reuse_tracking_across_restarts_and_branches(self) -> None:
        tmp, root, state = self._make_file_repo()
        try:
            create_eval_split(root, "reuse-exp", ["eval_cases/*.txt"], seed=42, ratios=(60, 20, 20), state_dir=state)
            chk_before = check_eval_splits(root, "reuse-exp", lock_test=True, state_dir=state)
            self.assertTrue(chk_before["ok"])

            # First evaluation on candidate A (not a replay, no warning)
            r1 = record_split_evaluation(root, "reuse-exp", "sha256:cand-a", branch="main", state_dir=state)
            self.assertFalse(r1["is_replay"])
            self.assertEqual(r1["distinct_candidates_count"], 1)
            self.assertEqual(r1["replays_count"], 0)
            self.assertFalse(r1["reuse_warning"])

            # Replay candidate A on another branch (replay, still 1 distinct, no warning)
            r2 = record_split_evaluation(root, "reuse-exp", "sha256:cand-a", branch="exp-a", state_dir=state)
            self.assertTrue(r2["is_replay"])
            self.assertEqual(r2["distinct_candidates_count"], 1)
            self.assertEqual(r2["replays_count"], 1)
            self.assertFalse(r2["reuse_warning"])

            # Fresh read simulating restart + evaluate candidate B -> 2 distinct, 1 replay, reuse warning
            r3 = record_split_evaluation(root, "reuse-exp", "sha256:cand-b", branch="exp-b", state_dir=state)
            self.assertFalse(r3["is_replay"])
            self.assertEqual(r3["distinct_candidates_count"], 2)
            self.assertEqual(r3["replays_count"], 1)
            self.assertTrue(r3["reuse_warning"])
            self.assertIn("exploratory", str(r3["warning_message"]))

            report = get_split_reuse_report(root, "reuse-exp", split_name="test", state_dir=state)
            self.assertEqual(report["distinct_candidates"], ["sha256:cand-a", "sha256:cand-b"])
            self.assertEqual(report["branches"], ["main", "exp-a", "exp-b"])
            self.assertEqual(report["total_evaluations"], 3)
            self.assertTrue(report["reuse_warning"])

            # Control: sidecar log must not invalidate the locked test split manifest
            chk_after = check_eval_splits(root, "reuse-exp", lock_test=True, state_dir=state)
            self.assertTrue(chk_after["ok"])

            # Control: invalid candidate digest and split name are rejected
            with self.assertRaises(ValueError):
                record_split_evaluation(root, "reuse-exp", "   ", state_dir=state)
            with self.assertRaises(ValueError):
                record_split_evaluation(root, "reuse-exp", "sha256:cand-c", split_name="holdout", state_dir=state)
        finally:
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
