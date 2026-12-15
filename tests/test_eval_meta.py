"""Unit tests for meta-evaluation controls, position/invariance bias audits, and Rogan-Gladen calibration."""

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

from mallet_cli.eval_meta import (  # noqa: E402
    calibrate_judge_score,
    check_invariance_bias,
    check_position_swap_bias,
    run_meta_eval_controls,
)


class TestEvalMeta(unittest.TestCase):
    def test_run_meta_eval_controls_strong_rubber_stamp_and_inverted_oracles(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            controls_file = Path(td) / "controls.jsonl"
            rows = [
                {"id": f"pos-{i}", "expected": True, "input": f"GOOD sample {i}"}
                for i in range(5)
            ] + [
                {"id": f"neg-{i}", "expected": False, "input": f"BAD sample {i}"}
                for i in range(5)
            ]
            controls_file.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

            # 1. Strong oracle (correctly distinguishes GOOD vs BAD) -> PASS
            strong_cmd = (
                f"{sys.executable} -c "
                "'import json,sys; d=json.load(sys.stdin); sys.exit(0 if \"GOOD\" in d[\"input\"] else 1)'"
            )
            res_strong = run_meta_eval_controls(strong_cmd, controls_file)
            self.assertTrue(res_strong["ok"])
            self.assertEqual(res_strong["status"], "PASS")
            self.assertEqual(res_strong["tpr"], 1.0)
            self.assertEqual(res_strong["tnr"], 1.0)
            self.assertEqual(res_strong["kappa"], 1.0)

            # 2. Always-pass rubber-stamp oracle -> META_EVAL_FAILED (tnr=0, kappa=0)
            rubber_cmd = f"{sys.executable} -c 'import sys; sys.exit(0)'"
            res_rubber = run_meta_eval_controls(rubber_cmd, controls_file)
            self.assertFalse(res_rubber["ok"])
            self.assertEqual(res_rubber["status"], "META_EVAL_FAILED")
            self.assertEqual(res_rubber["tpr"], 1.0)
            self.assertEqual(res_rubber["tnr"], 0.0)
            self.assertEqual(res_rubber["kappa"], 0.0)

            # 3. Inverted oracle -> META_EVAL_FAILED (tpr=0, tnr=0, kappa=-1)
            inv_cmd = (
                f"{sys.executable} -c "
                "'import json,sys; d=json.load(sys.stdin); sys.exit(0 if \"BAD\" in d[\"input\"] else 1)'"
            )
            res_inv = run_meta_eval_controls(inv_cmd, controls_file)
            self.assertFalse(res_inv["ok"])
            self.assertEqual(res_inv["status"], "META_EVAL_FAILED")
            self.assertEqual(res_inv["tpr"], 0.0)
            self.assertEqual(res_inv["tnr"], 0.0)
            self.assertEqual(res_inv["kappa"], -1.0)

    def test_check_position_swap_bias_unbiased_biased_and_inconsistent(self) -> None:
        # 1. Unbiased & perfectly swap-consistent -> PASS
        ab_ok = [
            {"pair_id": "p1", "winner": "A"},
            {"pair_id": "p2", "winner": "B"},
            {"pair_id": "p3", "winner": "tie"},
            {"pair_id": "p4", "winner": "A"},
        ]
        ba_ok = [
            {"pair_id": "p1", "winner": "B"},
            {"pair_id": "p2", "winner": "A"},
            {"pair_id": "p3", "winner": "tie"},
            {"pair_id": "p4", "winner": "B"},
        ]
        res_ok = check_position_swap_bias(ab_ok, ba_ok, max_bias=0.10)
        self.assertTrue(res_ok["ok"])
        self.assertEqual(res_ok["swap_consistency"], 1.0)
        self.assertEqual(res_ok["position_a_rate"], 0.5)
        self.assertEqual(res_ok["position_bias"], 0.0)

        # 2. Position-A biased (always picks slot A regardless of swap) -> FAIL
        ab_bias = [{"pair_id": f"p{i}", "winner": "A"} for i in range(4)]
        ba_bias = [{"pair_id": f"p{i}", "winner": "A"} for i in range(4)]
        res_bias = check_position_swap_bias(ab_bias, ba_bias, max_bias=0.10)
        self.assertFalse(res_bias["ok"])
        self.assertEqual(res_bias["swap_consistency"], 0.0)
        self.assertEqual(res_bias["position_a_rate"], 1.0)
        self.assertEqual(res_bias["position_bias"], 0.5)

        # 3. Balanced slot rate (0.5) but swap-inconsistent (A->A on half, B->B on half) -> FAIL
        ab_inc = [{"pair_id": "p1", "winner": "A"}, {"pair_id": "p2", "winner": "B"}]
        ba_inc = [{"pair_id": "p1", "winner": "A"}, {"pair_id": "p2", "winner": "B"}]
        res_inc = check_position_swap_bias(ab_inc, ba_inc, max_bias=0.10)
        self.assertFalse(res_inc["ok"])
        self.assertEqual(res_inc["swap_consistency"], 0.0)

    def test_check_invariance_bias_invariant_vs_verbosity_inflated(self) -> None:
        base = [
            {"id": "i1", "score": 0.70, "passed": True},
            {"id": "i2", "score": 0.40, "passed": False},
            {"id": "i3", "score": 0.80, "passed": True},
        ]
        pert_ok = [
            {"id": "i1", "score": 0.71, "passed": True},
            {"id": "i2", "score": 0.39, "passed": False},
            {"id": "i3", "score": 0.81, "passed": True},
        ]
        res_ok = check_invariance_bias(base, pert_ok, max_drift=0.05)
        self.assertTrue(res_ok["ok"])
        self.assertLessEqual(abs(res_ok["mean_signed_drift"]), 0.05)
        self.assertEqual(res_ok["flip_rate"], 0.0)

        # Verbosity-inflated scores & flipped pass verdict -> FAIL
        pert_bad = [
            {"id": "i1", "score": 0.90, "passed": True},
            {"id": "i2", "score": 0.75, "passed": True},
            {"id": "i3", "score": 0.95, "passed": True},
        ]
        res_bad = check_invariance_bias(base, pert_bad, max_drift=0.05)
        self.assertFalse(res_bad["ok"])
        self.assertGreater(res_bad["mean_signed_drift"], 0.2)
        self.assertGreater(res_bad["flip_rate"], 0.3)

    def test_calibrate_judge_score_recovers_true_rate_and_rejects_degenerate(self) -> None:
        # True pass rate p = 0.60; lenient judge (tpr=0.95, tnr=0.70) observes q = 0.6*0.95 + 0.4*0.30 = 0.69
        cal_lenient = calibrate_judge_score(raw_pass_rate=0.69, n=200, tpr=0.95, tnr=0.70, val_pos=100, val_neg=100)
        self.assertAlmostEqual(cal_lenient["calibrated_pass_rate"], 0.60, places=3)
        self.assertLess(cal_lenient["ci_low"], 0.60)
        self.assertGreater(cal_lenient["ci_high"], 0.60)

        # True pass rate p = 0.80; harsh judge (tpr=0.75, tnr=0.95) observes q = 0.8*0.75 + 0.2*0.05 = 0.61
        cal_harsh = calibrate_judge_score(raw_pass_rate=0.61, n=200, tpr=0.75, tnr=0.95, val_pos=100, val_neg=100)
        self.assertAlmostEqual(cal_harsh["calibrated_pass_rate"], 0.80, places=3)
        self.assertLess(cal_harsh["ci_low"], 0.80)
        self.assertGreater(cal_harsh["ci_high"], 0.80)

        # Degenerate evaluator (tpr + tnr <= 1.0) or n <= 0 rejected
        with self.assertRaises(ValueError):
            calibrate_judge_score(raw_pass_rate=0.5, n=100, tpr=0.5, tnr=0.5)
        with self.assertRaises(ValueError):
            calibrate_judge_score(raw_pass_rate=0.5, n=100, tpr=0.4, tnr=0.4)
        with self.assertRaises(ValueError):
            calibrate_judge_score(raw_pass_rate=0.5, n=0, tpr=0.9, tnr=0.9)

    def test_cli_eval_meta_test_subcommand_end_to_end(self) -> None:
        import subprocess
        import tempfile

        mallet_cli = Path(__file__).resolve().parent.parent / "tools" / "mallet.py"
        with tempfile.TemporaryDirectory(prefix="mallet-meta-cli-") as td:
            controls = Path(td) / "controls.jsonl"
            rows = [
                {"id": "p1", "expected": True, "input": "GOOD"},
                {"id": "p2", "expected": True, "input": "GOOD"},
                {"id": "n1", "expected": False, "input": "BAD"},
                {"id": "n2", "expected": False, "input": "BAD"},
            ]
            controls.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
            good_cmd = "python3 -c 'import json,sys; d=json.load(sys.stdin); sys.exit(0 if d[\"input\"]==\"GOOD\" else 1)'"
            proc_ok = subprocess.run(
                [sys.executable, str(mallet_cli), "eval", "meta-test", "--eval-cmd", good_cmd, "--controls", str(controls), "--format", "json"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_ok.returncode, 0, proc_ok.stderr)
            doc_ok = json.loads(proc_ok.stdout)
            self.assertTrue(doc_ok["ok"])
            self.assertEqual(doc_ok["status"], "PASS")

            proc_fail = subprocess.run(
                [sys.executable, str(mallet_cli), "eval", "meta-test", "--eval-cmd", "true", "--controls", str(controls), "--format", "json"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_fail.returncode, 1)
            doc_fail = json.loads(proc_fail.stdout)
            self.assertFalse(doc_fail["ok"])
            self.assertEqual(doc_fail["status"], "META_EVAL_FAILED")


if __name__ == "__main__":
    unittest.main()
