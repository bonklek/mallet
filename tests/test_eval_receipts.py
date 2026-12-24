"""Tests for per-seed completion receipts and mixed evaluator-version rejection."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from mallet_cli.eval_receipts import plan_batch_resume, record_seed_receipt  # noqa: E402


class TestEvalReceipts(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name) / "repo"
        self.state = Path(self._tmp.name) / "state"
        self.repo.mkdir()
        self.state.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write_artifact(self, seed: int, content: str) -> Path:
        p = self.repo / f"seed_{seed}.json"
        p.write_text(content, encoding="utf-8")
        return p

    def test_interrupt_four_seed_batch_revalidate_and_refuse_mixed_evaluator(self) -> None:
        seeds = [1, 2, 3, 4]
        art1 = self._write_artifact(1, '{"score": 0.91}')
        art2 = self._write_artifact(2, '{"score": 0.92}')
        # Seed 3 wrote a file before interruption but missed its receipt
        art3 = self._write_artifact(3, '{"score": 0.93}')

        record_seed_receipt(
            self.repo,
            "batch-4",
            candidate_digest="sha256:cand-a",
            split_name="test",
            seed=1,
            input_digest="sha256:in-v1",
            evaluator_digest="sha256:eval-v1",
            artifact_path=art1,
            state_dir=self.state,
        )
        record_seed_receipt(
            self.repo,
            "batch-4",
            candidate_digest="sha256:cand-a",
            split_name="test",
            seed=2,
            input_digest="sha256:in-v1",
            evaluator_digest="sha256:eval-v1",
            artifact_path=art2,
            state_dir=self.state,
        )

        # Resume: 1 & 2 complete, 3 needs revalidation (no receipt), 4 is missing
        plan = plan_batch_resume(
            self.repo,
            "batch-4",
            candidate_digest="sha256:cand-a",
            split_name="test",
            seeds=seeds,
            input_digest="sha256:in-v1",
            evaluator_digest="sha256:eval-v1",
            artifact_paths_by_seed={1: art1, 2: art2, 3: art3},
            state_dir=self.state,
        )
        self.assertTrue(plan["ok"])
        self.assertEqual(plan["completed_seeds"], [1, 2])
        self.assertEqual(plan["revalidate_seeds"], [3])
        self.assertEqual(plan["missing_seeds"], [4])
        self.assertFalse(plan["requires_new_comparison"])

        # Control: tampered artifact invalidates receipt for seed 2 -> moves to revalidate
        art2.write_text('{"score": 0.99}', encoding="utf-8")
        tampered = plan_batch_resume(
            self.repo,
            "batch-4",
            candidate_digest="sha256:cand-a",
            split_name="test",
            seeds=seeds,
            input_digest="sha256:in-v1",
            evaluator_digest="sha256:eval-v1",
            artifact_paths_by_seed={1: art1, 2: art2, 3: art3},
            state_dir=self.state,
        )
        self.assertEqual(tampered["completed_seeds"], [1])
        self.assertEqual(tampered["revalidate_seeds"], [2, 3])
        self.assertEqual(tampered["missing_seeds"], [4])

        # Control: changing evaluator digest refuses to pool old receipts
        mixed = plan_batch_resume(
            self.repo,
            "batch-4",
            candidate_digest="sha256:cand-a",
            split_name="test",
            seeds=seeds,
            input_digest="sha256:in-v1",
            evaluator_digest="sha256:eval-v2",
            artifact_paths_by_seed={1: art1, 2: art2, 3: art3},
            state_dir=self.state,
        )
        self.assertFalse(mixed["ok"])
        self.assertTrue(mixed["requires_new_comparison"])
        self.assertEqual(mixed["completed_seeds"], [])
        self.assertEqual(mixed["missing_seeds"], [1, 2, 3, 4])
        self.assertEqual(len(mixed["evaluator_mismatches"]), 2)

    def test_receipt_without_live_artifact_is_not_completed(self) -> None:
        art1 = self._write_artifact(1, '{"score": 0.91}')
        art2 = self._write_artifact(2, '{"score": 0.92}')
        art3 = self._write_artifact(3, '{"score": 0.93}')
        args = dict(
            repo=self.repo, batch_id="batch-missing", candidate_digest="sha256:cand-a",
            split_name="test", input_digest="sha256:in-v1", evaluator_digest="sha256:eval-v1",
            state_dir=self.state,
        )
        for seed, path in enumerate([art1, art2, art3], 1):
            record_seed_receipt(**args, seed=seed, artifact_path=path)

        art2.unlink()
        plan = plan_batch_resume(
            **args, seeds=[1, 2, 3], artifact_paths_by_seed={1: art1, 2: art2}
        )
        self.assertEqual(plan["completed_seeds"], [1])
        self.assertEqual(plan["missing_seeds"], [2, 3])
        self.assertEqual(plan["revalidate_seeds"], [])

        unmapped = plan_batch_resume(**args, seeds=[1, 2, 3])
        self.assertEqual(unmapped["completed_seeds"], [])
        self.assertEqual(unmapped["missing_seeds"], [1, 2, 3])

    def test_artifact_digest_mismatch_on_record_rejected(self) -> None:
        art = self._write_artifact(1, '{"ok": true}')
        with self.assertRaises(ValueError):
            record_seed_receipt(
                self.repo,
                "batch-bad",
                candidate_digest="sha256:cand-a",
                split_name="test",
                seed=1,
                input_digest="sha256:in-v1",
                evaluator_digest="sha256:eval-v1",
                artifact_path=art,
                artifact_digest="sha256:0000000000000000000000000000000000000000000000000000000000000000",
                state_dir=self.state,
            )


if __name__ == "__main__":
    unittest.main()
