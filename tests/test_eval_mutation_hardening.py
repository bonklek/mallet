"""Mutation-hardening boundary and invariant tests for eval_splits, eval_blind, and eval_meta."""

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

from mallet_cli.eval_blind import (  # noqa: E402
    _exact_two_sided_binomial_p,
    _wilson_ci_95,
    create_blind_pack,
    detect_goodhart_gap,
    score_blind_pack,
)
from mallet_cli.eval_meta import (  # noqa: E402
    _check_prob,
    calibrate_judge_score,
    check_invariance_bias,
    check_position_swap_bias,
    run_meta_eval_controls,
)
from mallet_cli.eval_splits import check_eval_splits, create_eval_split  # noqa: E402


class TestEvalSplitsMutationHardening(unittest.TestCase):
    def test_input_validation_zero_ratio_stratify_dir_and_jsonl_default_keys(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            repo = base / "repo"
            state = base / "state"
            (repo / "sub_a").mkdir(parents=True)
            (repo / "sub_b").mkdir(parents=True)
            for idx in range(4):
                (repo / "sub_a" / f"a{idx}.txt").write_text(f"alpha {idx}\n", encoding="utf-8")
                (repo / "sub_b" / f"b{idx}.txt").write_text(f"beta {idx}\n", encoding="utf-8")

            # M1: empty list and non-list input_paths both raise ValueError
            with self.assertRaises(ValueError):
                create_eval_split(repo, "bad-empty", [], state_dir=state)
            with self.assertRaises(ValueError):
                create_eval_split(repo, "bad-type", "sub_a/*.txt", state_dir=state)  # type: ignore[arg-type]

            # M11: ratio=0 is valid (r < 0 rejects negative only, not 0)
            zero_res = create_eval_split(
                repo, "zero-ratio", ["sub_a/*.txt", "sub_b/*.txt"], ratios=(0, 50, 50), state_dir=state
            )
            self.assertEqual(zero_res["counts"]["train"], 0)
            self.assertEqual(zero_res["counts"]["val"] + zero_res["counts"]["test"], 8)
            with self.assertRaises(ValueError):
                create_eval_split(repo, "neg-ratio", ["sub_a/*.txt"], ratios=(-1, 50, 50), state_dir=state)

            # M7: stratify_by == "dir" populates parent dir stratum; "" leaves stratum empty
            dir_res = create_eval_split(
                repo, "strat-dir", ["sub_a/*.txt", "sub_b/*.txt"], stratify_by="dir", state_dir=state
            )
            all_dir_items = sum(dir_res["splits"].values(), [])
            self.assertEqual({it["stratum"] for it in all_dir_items}, {"sub_a", "sub_b"})
            plain_res = create_eval_split(repo, "strat-none", ["sub_a/*.txt"], stratify_by="", state_dir=state)
            self.assertTrue(all(it["stratum"] == "" for it in sum(plain_res["splits"].values(), [])))

            # M6: JSONL rows without explicit 'id' fall back to '<rel>#L<line_no>'
            jl = repo / "cases.jsonl"
            jl.write_text('{"text": "one"}\n{"id": "custom-2", "text": "two"}\n{"text": "three"}\n', encoding="utf-8")
            jl_res = create_eval_split(repo, "jsonl-nokey", ["cases.jsonl"], state_dir=state)
            keys = {it["key"] for it in sum(jl_res["splits"].values(), [])}
            self.assertIn("cases.jsonl#L1", keys)
            self.assertIn("custom-2", keys)
            self.assertIn("cases.jsonl#L3", keys)

    def test_key_overlap_not_double_counted_as_near_duplicate_and_lock_baseline_bypass(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            repo = base / "repo"
            state = base / "state"
            (repo / "data").mkdir(parents=True)
            for idx in range(5):
                (repo / "data" / f"f{idx}.txt").write_text(f"unique content {idx}\n", encoding="utf-8")

            create_eval_split(repo, "lock-check", ["data/*.txt"], ratios=(60, 20, 20), state_dir=state)

            # M22: lock_test=True creates lock; even with unreachable baseline_commit, second check passes
            chk1 = check_eval_splits(repo, "lock-check", lock_test=True, state_dir=state)
            self.assertTrue(chk1["ok"])
            self.assertTrue(chk1["test_lock_ok"])
            lock_file = state / "locks" / "eval-split-lock-check-test.lock.json"
            lock_doc = json.loads(lock_file.read_text(encoding="utf-8"))
            lock_doc["baseline_commit"] = "deadbeef" * 5
            lock_doc["allowed_mutable_globs"] = ["data/*.txt"]
            lock_file.write_text(json.dumps(lock_doc, indent=2), encoding="utf-8")
            chk2 = check_eval_splits(repo, "lock-check", lock_test=True, state_dir=state)
            self.assertTrue(chk2["test_lock_ok"])

            # M20: key_overlap with same norm_sha256 (different exact sha) must NOT also emit near_duplicate
            mpath = state / "evals" / "splits" / "lock-check.json"
            mdoc = json.loads(mpath.read_text(encoding="utf-8"))
            train_item = dict(mdoc["splits"]["train"][0])
            test_dup = dict(train_item)
            test_dup["sha256"] = "0" * 64
            test_dup["path"] = "nonexistent_for_live_override.txt"
            mdoc["splits"]["test"].append(test_dup)
            mpath.write_text(json.dumps(mdoc, indent=2), encoding="utf-8")
            chk_dup = check_eval_splits(repo, "lock-check", lock_test=False, state_dir=state)
            self.assertFalse(chk_dup["ok"])
            self.assertTrue(any(o["kind"] == "key_overlap" for o in chk_dup["exact_overlaps"]))
            self.assertEqual(chk_dup["near_duplicate_leaks"], [])


class TestEvalBlindMutationHardening(unittest.TestCase):
    def test_binomial_wilson_jsonl_loader_slot_randomization_and_boundaries(self) -> None:
        # M11: exact binomial symmetry boundary (pi == p_obs)
        self.assertAlmostEqual(_exact_two_sided_binomial_p(2, 4), 1.0, places=6)
        # M12 & M13: exact Wilson 95% CI
        lo, hi = _wilson_ci_95(5, 10)
        self.assertAlmostEqual(lo, 0.2366, places=4)
        self.assertAlmostEqual(hi, 0.7634, places=4)

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            repo, state, pack_dir = base / "repo", base / "state", base / "pack"
            repo.mkdir()
            gold_jl = base / "gold.jsonl"
            cand_jl = base / "cand.jsonl"
            gold_jl.write_text(
                "\n".join(json.dumps({"id": f"g{i}", "content": f"gold {i}"}) for i in range(20)) + "\n",
                encoding="utf-8",
            )
            cand_jl.write_text(
                "\n".join(json.dumps({"id": f"c{i}", "content": f"cand {i}"}) for i in range(20)) + "\n",
                encoding="utf-8",
            )

            # M3: valid JSONL loads cleanly; non-dict JSONL line raises ValueError
            create_blind_pack(repo, gold_jl, cand_jl, pack_dir, seed=42, pack_id="jl-pack", state_dir=state)
            bad_jl = base / "bad.jsonl"
            bad_jl.write_text('"not-a-dict"\n', encoding="utf-8")
            with self.assertRaises(ValueError):
                create_blind_pack(repo, bad_jl, cand_jl, base / "pack2", seed=42, pack_id="jl-bad", state_dir=state)

            # M7: randomized slots must contain both A and B across 20 pairs
            key_doc = json.loads((state / "evals" / "blind-keys" / "jl-pack.json").read_text(encoding="utf-8"))
            gold_slots = {p["gold_slot"] for p in key_doc["pairs"]}
            self.assertEqual(gold_slots, {"A", "B"})

            # M19: p_value == alpha (1.0 == 1.0) -> indistinguishable
            half_guesses = [
                {
                    "pair_id": p["pair_id"],
                    "guessed_gold": p["gold_slot"] if i < 10 else p["candidate_slot"],
                }
                for i, p in enumerate(key_doc["pairs"])
            ]
            eq_alpha = score_blind_pack(repo, "jl-pack", half_guesses, alpha=1.0, state_dir=state)
            self.assertEqual(eq_alpha["classification"], "indistinguishable")

            # M20 & M21: accuracy < 0.5 with no preferences -> candidate_preferred; with pref_gold > pref_cand -> inferior
            low_acc_no_pref = [
                {
                    "pair_id": p["pair_id"],
                    "guessed_gold": p["gold_slot"] if i == 0 else p["candidate_slot"],
                }
                for i, p in enumerate(key_doc["pairs"])
            ]
            res_pref = score_blind_pack(repo, "jl-pack", low_acc_no_pref, alpha=0.05, state_dir=state)
            self.assertEqual(res_pref["classification"], "distinguishable_candidate_preferred")

            low_acc_gold_pref = [
                {
                    "pair_id": p["pair_id"],
                    "guessed_gold": p["gold_slot"] if i == 0 else p["candidate_slot"],
                    "preferred": p["gold_slot"] if i < 2 else None,
                }
                for i, p in enumerate(key_doc["pairs"])
            ]
            res_inf = score_blind_pack(repo, "jl-pack", low_acc_gold_pref, alpha=0.05, state_dir=state)
            self.assertEqual(res_inf["classification"], "distinguishable_candidate_inferior")

            # M23 & M25: detect_goodhart_gap scores list + exact auto_threshold boundary
            gh_scores = detect_goodhart_gap({"scores": [0.80, 0.80]}, res_inf, auto_threshold=0.80)
            self.assertTrue(gh_scores["goodhart_gap"])
            with self.assertRaises(ValueError):
                detect_goodhart_gap({"scores": []}, res_inf, auto_threshold=0.80)


class TestEvalMetaMutationHardening(unittest.TestCase):
    def test_prob_boundaries_all_negative_controls_and_exact_thresholds(self) -> None:
        # M1 & M2: _check_prob rejects bool/str/NaN/>1.0 and accepts exact 1.0
        self.assertEqual(_check_prob(1.0, "p"), 1.0)
        self.assertEqual(_check_prob(0.0, "p"), 0.0)
        for bad in (True, "0.5", float("nan"), 1.01, -0.01):
            with self.assertRaises(ValueError):
                _check_prob(bad, "p")

        with tempfile.TemporaryDirectory() as td:
            # M9 & M11: all-negative controls (pos_total == 0, pe == 1.0) -> no ZeroDivisionError
            neg_only = Path(td) / "neg_only.jsonl"
            neg_only.write_text(
                '{"id": "n1", "expected": false, "input": "BAD"}\n'
                '{"id": "n2", "expected": false, "input": "BAD"}\n',
                encoding="utf-8",
            )
            always_fail = f"{sys.executable} -c 'import sys; sys.exit(1)'"
            res_neg = run_meta_eval_controls(always_fail, neg_only, min_kappa=0.0, min_tpr=0.0, min_tnr=1.0)
            self.assertTrue(res_neg["ok"])
            self.assertEqual(res_neg["tpr"], 0.0)
            self.assertEqual(res_neg["tnr"], 1.0)
            self.assertEqual(res_neg["kappa"], 1.0)

            # M13: exact threshold match tpr == min_tpr, tnr == min_tnr, kappa == min_kappa -> ok=True
            exact_ctrl = Path(td) / "exact.jsonl"
            exact_ctrl.write_text(
                "\n".join(
                    [
                        '{"id": "p1", "expected": true, "input": "PASS"}',
                        '{"id": "p2", "expected": true, "input": "PASS"}',
                        '{"id": "p3", "expected": true, "input": "PASS"}',
                        '{"id": "p4", "expected": true, "input": "PASS"}',
                        '{"id": "p5", "expected": true, "input": "FAIL"}',
                        '{"id": "n1", "expected": false, "input": "FAIL"}',
                        '{"id": "n2", "expected": false, "input": "FAIL"}',
                        '{"id": "n3", "expected": false, "input": "FAIL"}',
                        '{"id": "n4", "expected": false, "input": "FAIL"}',
                        '{"id": "n5", "expected": false, "input": "PASS"}',
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            cmd = (
                f"{sys.executable} -c "
                "'import json,sys; d=json.load(sys.stdin); sys.exit(0 if d[\"input\"]==\"PASS\" else 1)'"
            )
            res_eq = run_meta_eval_controls(cmd, exact_ctrl, min_kappa=0.6, min_tpr=0.8, min_tnr=0.8)
            self.assertTrue(res_eq["ok"])
            self.assertEqual(res_eq["tpr"], 0.8)
            self.assertEqual(res_eq["tnr"], 0.8)
            self.assertEqual(res_eq["kappa"], 0.6)

    def test_bias_boundaries_malformed_ba_and_calibration_exact_ci(self) -> None:
        # M15 & M18: non-dict/missing pair_id in results_ba ignored; all-tie votes -> position_a_rate=0.5, ok=True
        ab_ties = [{"pair_id": "p1", "winner": "tie"}, {"pair_id": "p2", "winner": "tie"}]
        ba_ties = [{"pair_id": "p1", "winner": "tie"}, {"pair_id": "p2", "winner": "tie"}, "bad-row", {"winner": "A"}]
        res_tie = check_position_swap_bias(ab_ties, ba_ties, max_bias=0.0)
        self.assertTrue(res_tie["ok"])
        self.assertEqual(res_tie["position_a_rate"], 0.5)

        # M19: exact boundary inconsistency_rate == max_bias == 0.25 -> ok=True
        ab_b = [
            {"pair_id": "p1", "winner": "A"},
            {"pair_id": "p2", "winner": "B"},
            {"pair_id": "p3", "winner": "A"},
            {"pair_id": "p4", "winner": "A"},
        ]
        ba_b = [
            {"pair_id": "p1", "winner": "B"},
            {"pair_id": "p2", "winner": "A"},
            {"pair_id": "p3", "winner": "B"},
            {"pair_id": "p4", "winner": "A"},
        ]
        res_edge = check_position_swap_bias(ab_b, ba_b, max_bias=0.25)
        self.assertTrue(res_edge["ok"])
        self.assertEqual(res_edge["inconsistency_rate"], 0.25)

        # M23: exact invariance boundary mean_signed_drift == max_drift == 0.05 -> ok=True
        base_sc = [{"id": "c1", "score": 0.50}, {"id": "c2", "score": 0.50}]
        pert_sc = [{"id": "c1", "score": 0.55}, {"id": "c2", "score": 0.55}]
        inv_edge = check_invariance_bias(base_sc, pert_sc, max_drift=0.05)
        self.assertTrue(inv_edge["ok"])
        self.assertEqual(inv_edge["mean_signed_drift"], 0.05)

        # M24 & M25: degenerate error message reports t_pos + t_neg (1.0000); exact Rogan-Gladen CI
        with self.assertRaises(ValueError) as ctx:
            calibrate_judge_score(0.5, 100, 0.5, 0.5)
        self.assertIn("1.0000", str(ctx.exception))
        cal = calibrate_judge_score(0.82, 200, 0.92, 0.88, val_pos=60, val_neg=60)
        self.assertEqual(cal["calibrated_pass_rate"], 0.875)
        self.assertEqual(cal["ci_low"], 0.7738)
        self.assertEqual(cal["ci_high"], 0.9762)


if __name__ == "__main__":
    unittest.main()
