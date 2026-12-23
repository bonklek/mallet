"""Unit tests for deterministic eval splitting, leakage detection, test locking, and split path loading."""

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
    load_split_paths,
)
from mallet_cli.git_audit import init_repo  # noqa: E402


class TestEvalSplits(unittest.TestCase):
    def _make_file_repo(self) -> tuple[tempfile.TemporaryDirectory[str], Path, Path]:
        tmp = tempfile.TemporaryDirectory()
        root = Path(tmp.name) / "repo"
        state = Path(tmp.name) / "state"
        (root / "eval_cases").mkdir(parents=True)
        for i in range(10):
            (root / "eval_cases" / f"case_{i:02d}.txt").write_text(f"unique problem statement {i}\n", encoding="utf-8")
        init_repo(root, state_dir=state)
        return tmp, root, state

    def test_deterministic_file_split_load_paths_and_zero_home_leak(self) -> None:
        tmp, root, state = self._make_file_repo()
        try:
            r1 = create_eval_split(root, "bench-v1", ["eval_cases/*.txt"], seed=42, ratios=(60, 20, 20), state_dir=state)
            r2 = create_eval_split(root, "bench-v1", ["eval_cases/*.txt"], seed=42, ratios=(60, 20, 20), state_dir=state)
            self.assertEqual(r1["splits"], r2["splits"])
            self.assertEqual(r1["counts"], {"train": 6, "val": 2, "test": 2})
            self.assertEqual(r1["repo"], ".")

            # Verify zero home-path leakage in persisted manifest
            manifest_path = state / "evals" / "splits" / "bench-v1.json"
            raw = manifest_path.read_text(encoding="utf-8")
            self.assertNotIn("/Users/", raw)
            self.assertNotIn("/home/", raw)
            self.assertNotIn(str(root), raw)

            # Verify schema required keys
            schema = json.loads((REPO_ROOT / "schemas" / "eval-split.schema.json").read_text(encoding="utf-8"))
            for req in schema["required"]:
                self.assertIn(req, r1)

            # load_split_paths returns exact test paths (default and explicit)
            test_paths_default = load_split_paths(root, "bench-v1", state_dir=state)
            test_paths_explicit = load_split_paths(root, "bench-v1:test", state_dir=state)
            train_paths = load_split_paths(root, "bench-v1:train", state_dir=state)
            self.assertEqual(test_paths_default, test_paths_explicit)
            self.assertEqual(len(test_paths_explicit), 2)
            self.assertEqual(len(train_paths), 6)
            self.assertTrue(test_paths_explicit.isdisjoint(train_paths))

            # Clean check_eval_splits passes and lock_test creates & verifies lock
            chk = check_eval_splits(root, "bench-v1", lock_test=True, state_dir=state)
            self.assertTrue(chk["ok"])
            self.assertEqual(chk["exact_overlaps"], [])
            self.assertEqual(chk["near_duplicate_leaks"], [])
            self.assertTrue(chk["test_lock_ok"])
            self.assertEqual(chk["test_lock_id"], "eval-split-bench-v1-test")

            # Second check_eval_splits verifies existing lock cleanly
            chk2 = check_eval_splits(root, "bench-v1", lock_test=True, state_dir=state)
            self.assertTrue(chk2["ok"])
            self.assertTrue(chk2["test_lock_ok"])
        finally:
            tmp.cleanup()

    def test_stratified_jsonl_splitting_preserves_strata_balance(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "repo"
            state = Path(td) / "state"
            root.mkdir()
            init_repo(root, state_dir=state)

            rows = []
            for cat in ("math", "code"):
                for i in range(5):
                    rows.append(json.dumps({"id": f"{cat}-{i}", "category": cat, "prompt": f"Solve {cat} task {i}"}))
            (root / "dataset.jsonl").write_text("\n".join(rows) + "\n", encoding="utf-8")

            res = create_eval_split(
                root,
                "jsonl-strat",
                ["dataset.jsonl"],
                seed=7,
                ratios=(60, 20, 20),
                stratify_by="category",
                state_dir=state,
            )
            self.assertEqual(res["mode"], "jsonl")
            self.assertEqual(res["counts"], {"train": 6, "val": 2, "test": 2})
            test_strata = sorted(it["stratum"] for it in res["splits"]["test"])
            self.assertEqual(test_strata, ["code", "math"])

            chk = check_eval_splits(root, "jsonl-strat", lock_test=False, state_dir=state)
            self.assertTrue(chk["ok"])

    def test_exact_and_near_duplicate_leakage_fails_closed(self) -> None:
        tmp, root, state = self._make_file_repo()
        try:
            res = create_eval_split(root, "leak-test", ["eval_cases/*.txt"], seed=42, ratios=(60, 20, 20), state_dir=state)
            train_path = root / res["splits"]["train"][0]["path"]
            test_path = root / res["splits"]["test"][0]["path"]

            # 1. Exact duplicate content leak (train copied verbatim into test)
            test_path.write_text(train_path.read_text(encoding="utf-8"), encoding="utf-8")
            chk_exact = check_eval_splits(root, "leak-test", state_dir=state)
            self.assertFalse(chk_exact["ok"])
            self.assertTrue(any(o["kind"] == "sha256_overlap" for o in chk_exact["exact_overlaps"]))

            # 2. Near-duplicate leak (whitespace + case variation of train content in test)
            orig = train_path.read_text(encoding="utf-8").strip()
            test_path.write_text("   " + orig.upper().replace(" ", "   \n  ") + "\n", encoding="utf-8")
            chk_near = check_eval_splits(root, "leak-test", state_dir=state)
            self.assertFalse(chk_near["ok"])
            self.assertEqual(chk_near["exact_overlaps"], [])
            self.assertTrue(any(n["kind"] == "near_duplicate" for n in chk_near["near_duplicate_leaks"]))
        finally:
            tmp.cleanup()

    def test_split_reuse_tracking_across_restarts_and_branches(self) -> None:
        from mallet_cli.eval_splits import get_split_reuse_report, record_split_evaluation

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
