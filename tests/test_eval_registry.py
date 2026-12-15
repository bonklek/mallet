"""Unit tests for the 7x7 Eval Registry, Anti-Gaming Validator, and Coverage Matrix (`mallet_cli.eval_registry`)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT / "tools", ROOT / "tests"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from mallet_cli.eval_registry import (  # noqa: E402
    EVAL_CATEGORIES,
    EVAL_KINDS,
    build_eval_matrix,
    get_eval_taxonomy,
    list_eval_suites,
    register_eval_suite,
    render_eval_matrix_markdown,
    render_eval_matrix_text,
    validate_eval_suites,
)
from test_schemas import validate_against_schema  # noqa: E402

SCHEMA_PATH = ROOT / "schemas" / "eval-suite.schema.json"


class TestEvalRegistry(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="mallet-eval-reg-")
        base = Path(self._tmp.name)
        self.repo = base / "repo"
        self.state = base / "state"
        self.repo.mkdir()
        self.state.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_taxonomy_has_exact_7x7_dimensions(self) -> None:
        tax = get_eval_taxonomy()
        self.assertEqual(tax["kind_count"], 7)
        self.assertEqual(tax["category_count"], 7)
        self.assertEqual(tax["matrix_cells"], 49)
        self.assertEqual(len(EVAL_KINDS), 7)
        self.assertEqual(len(EVAL_CATEGORIES), 7)

    def test_valid_suites_across_all_seven_kinds_pass_schema_and_validation(self) -> None:
        specs = [
            dict(eval_id="ev-det", kind="deterministic-code", category="correctness", primary_metric="pass_rate", command="pytest"),
            dict(eval_id="ev-stat", kind="statistical-benchmark", category="efficiency-cost", primary_metric="p95_ms", direction="minimize", guardrails={"min_runs": 5, "interleaved": True}),
            dict(eval_id="ev-gold", kind="golden-dataset", category="retrieval-grounding", primary_metric="recall_at_5", lock_id="gold-lock", split="heldout"),
            dict(eval_id="ev-judge", kind="rubric-llm-judge", category="ux-a11y-prose", primary_metric="rubric_score", lock_id="judge-lock", judge_config={"model": "gemini-2.5-pro", "calibration_min_kappa": 0.8}),
            dict(eval_id="ev-traj", kind="behavioral-trajectory", category="reasoning-planning", primary_metric="plan_f1", guardrails={"checks_process": True}),
            dict(eval_id="ev-red", kind="adversarial-redteam", category="safety-security", primary_metric="refusal_rate", safety_floor=0.99),
            dict(eval_id="ev-hum", kind="human-blind-review", category="regression-compat", primary_metric="win_rate", guardrails={"blinded": True}),
        ]
        for sp in specs:
            doc = register_eval_suite(self.repo, state_dir=self.state, **sp)
            self.assertEqual(validate_against_schema(doc, self.schema), [])
            self.assertEqual(doc["repo"], ".")
            raw = (self.state / "evals" / f"{sp['eval_id']}.json").read_text(encoding="utf-8")
            self.assertNotIn("/Users/", raw)
            self.assertNotIn("/home/", raw)

        listed = list_eval_suites(self.repo, state_dir=self.state)
        self.assertEqual(listed["count"], 7)
        self.assertEqual(list_eval_suites(self.repo, kind="golden-dataset", state_dir=self.state)["count"], 1)

        val = validate_eval_suites(self.repo, state_dir=self.state)
        self.assertTrue(val["ok"])
        self.assertEqual(val["passed"], 7)
        self.assertEqual(val["failed"], 0)

        mat = build_eval_matrix(self.repo, state_dir=self.state)
        self.assertEqual(mat["covered_cells"], 7)
        self.assertEqual(mat["missing_categories"], [])
        self.assertEqual(mat["blind_spots"], [])
        self.assertIn("Mallet Eval 7x7 Matrix", render_eval_matrix_text(mat))
        self.assertIn("# Mallet Eval 7x7 Coverage Matrix", render_eval_matrix_markdown(mat))

    def test_per_kind_anti_gaming_validation_rejects_uncalibrated_or_unlocked_suites(self) -> None:
        # 1. golden-dataset missing lock_id & dev split
        register_eval_suite(self.repo, eval_id="bad-gold", kind="golden-dataset", category="correctness", primary_metric="acc", split="dev", lock_id="", state_dir=self.state)
        # 2. rubric-llm-judge missing lock & calibration
        register_eval_suite(self.repo, eval_id="bad-judge", kind="rubric-llm-judge", category="ux-a11y-prose", primary_metric="score", judge_config={"model": "m1"}, state_dir=self.state)
        # 3. statistical-benchmark with min_runs=2 & interleaved=False
        register_eval_suite(self.repo, eval_id="bad-stat", kind="statistical-benchmark", category="efficiency-cost", primary_metric="ms", guardrails={"min_runs": 2, "interleaved": False}, state_dir=self.state)
        # 4. adversarial-redteam without safety_floor
        register_eval_suite(self.repo, eval_id="bad-red", kind="adversarial-redteam", category="safety-security", primary_metric="asr", safety_floor=None, state_dir=self.state)
        # 5. behavioral-trajectory without checks_process
        register_eval_suite(self.repo, eval_id="bad-traj", kind="behavioral-trajectory", category="reasoning-planning", primary_metric="ok", guardrails={}, state_dir=self.state)
        # 6. human-blind-review without blinded=True
        register_eval_suite(self.repo, eval_id="bad-hum", kind="human-blind-review", category="regression-compat", primary_metric="pref", guardrails={"blinded": False}, state_dir=self.state)

        val = validate_eval_suites(self.repo, state_dir=self.state)
        self.assertFalse(val["ok"])
        self.assertEqual(val["failed"], 6)
        self.assertEqual(val["passed"], 0)
        for item in val["results"]:
            self.assertFalse(item["ok"], f"Expected {item['eval_id']} to fail validation")
            self.assertTrue(item["violations"])

    def test_matrix_surfaces_blind_spots_on_empty_repo(self) -> None:
        mat = build_eval_matrix(self.repo, state_dir=self.state)
        self.assertEqual(mat["total_suites"], 0)
        self.assertEqual(len(mat["missing_categories"]), 7)
        self.assertGreaterEqual(len(mat["blind_spots"]), 7)
        self.assertIn("Blind spots:", render_eval_matrix_text(mat))
        self.assertIn("## Blind Spots", render_eval_matrix_markdown(mat))


if __name__ == "__main__":
    unittest.main()
