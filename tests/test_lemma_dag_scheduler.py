"""Unit tests for templates/math-proof/lemma_dag_scheduler.py."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCHEDULER_PATH = REPO_ROOT / "templates" / "math-proof" / "lemma_dag_scheduler.py"
LEMMA_DAG_STARTER = REPO_ROOT / "templates" / "math-proof" / "lemma_dag_starter.lean"


def _load_scheduler_module():
    spec = importlib.util.spec_from_file_location("lemma_dag_scheduler", SCHEDULER_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _run_cli(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCHEDULER_PATH), *args],
        capture_output=True,
        text=True,
        check=False,
    )


class TestLemmaDagScheduler(unittest.TestCase):
    def test_diamond_dag_waves_ready_leaves_and_critical_path(self) -> None:
        lean_src = """
namespace Demo

/-- Already proved helper (must NOT appear as incomplete dependency). -/
lemma proved_helper (n : Nat) : n = n := rfl

lemma leaf_a (n : Nat) : n + 0 = n := by
  have _ := proved_helper n
  sorry

lemma leaf_b (n : Nat) : 0 + n = n := by
  admit

lemma mid_step (n : Nat) : n + 0 = 0 + n := by
  have h1 := leaf_a n
  have h2 := leaf_b n
  sorry

theorem root_thm (n : Nat) : n + 0 = 0 + n := by
  have h := mid_step n
  sorry

end Demo
"""
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "Diamond.lean"
            p.write_text(lean_src, encoding="utf-8")

            proc = _run_cli(["--json", str(p)])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            data = json.loads(proc.stdout)

            self.assertEqual(data["files_scanned"], 1)
            self.assertEqual(data["total_declarations"], 5)
            self.assertEqual(data["completed_declarations"], 1)
            self.assertEqual(data["incomplete_declarations"], 4)
            self.assertFalse(data["has_cycles"])
            self.assertEqual(data["cycles"], [])

            ready_ids = [item["id"] for item in data["ready_leaves"]]
            self.assertEqual(ready_ids, ["leaf_a", "leaf_b"])

            blocked_map = {item["id"]: item for item in data["blocked"]}
            self.assertEqual(set(blocked_map.keys()), {"mid_step", "root_thm"})
            self.assertEqual(blocked_map["mid_step"]["unmet_dependencies"], ["leaf_a", "leaf_b"])
            self.assertEqual(blocked_map["mid_step"]["wave"], 1)
            self.assertEqual(blocked_map["root_thm"]["unmet_dependencies"], ["mid_step"])
            self.assertEqual(blocked_map["root_thm"]["wave"], 2)

            self.assertEqual(
                data["waves"],
                [
                    {"wave": 0, "declarations": ["leaf_a", "leaf_b"]},
                    {"wave": 1, "declarations": ["mid_step"]},
                    {"wave": 2, "declarations": ["root_thm"]},
                ],
            )
            self.assertEqual(data["critical_path"], ["leaf_a", "mid_step", "root_thm"])

    def test_cross_file_directory_scan_and_comment_string_stripping(self) -> None:
        lemmas_src = """
/- block comment mentioning root_thm and sorry -/
def base_bound (n : Nat) : Prop := True

lemma helper_one : base_bound 1 := by
  -- comment mentioning helper_two
  have _ : String := "helper_two sorry"
  sorry

lemma helper_two : base_bound 2 := by
  sorry
"""
        main_src = """
import Lemmas

theorem main_result : base_bound 1 := by
  have _ := helper_one
  have _ := helper_two
  sorry
"""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "Lemmas.lean").write_text(lemmas_src, encoding="utf-8")
            (root / "Main.lean").write_text(main_src, encoding="utf-8")

            mod = _load_scheduler_module()
            report = mod.build_lemma_dag([root])

            self.assertEqual(report["files_scanned"], 2)
            self.assertEqual(report["completed_declarations"], 1)
            self.assertEqual(report["incomplete_declarations"], 3)
            self.assertFalse(report["has_cycles"])
            self.assertEqual([x["id"] for x in report["ready_leaves"]], ["helper_one", "helper_two"])
            self.assertEqual([x["id"] for x in report["blocked"]], ["main_result"])
            self.assertEqual(report["blocked"][0]["unmet_dependencies"], ["helper_one", "helper_two"])

    def test_cycle_detection_and_fail_on_cycles(self) -> None:
        cyclic_src = """
lemma independent_leaf : True := by
  sorry

lemma cyc_a : True := by
  have _ := cyc_b
  sorry

lemma cyc_b : True := by
  have _ := cyc_a
  sorry

theorem downstream_of_cycle : True := by
  have _ := cyc_a
  sorry
"""
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "Cycle.lean"
            p.write_text(cyclic_src, encoding="utf-8")

            proc = _run_cli(["--json", "--fail-on-cycles", str(p)])
            self.assertEqual(proc.returncode, 1)
            data = json.loads(proc.stdout)

            self.assertTrue(data["has_cycles"])
            self.assertEqual(data["cycles"], [["cyc_a", "cyc_b", "cyc_a"]])
            self.assertEqual([x["id"] for x in data["ready_leaves"]], ["independent_leaf"])

            blocked_map = {x["id"]: x for x in data["blocked"]}
            self.assertEqual(set(blocked_map.keys()), {"cyc_a", "cyc_b", "downstream_of_cycle"})
            for nid in ("cyc_a", "cyc_b", "downstream_of_cycle"):
                self.assertIsNone(blocked_map[nid]["wave"])

    def test_complete_file_has_empty_schedule_and_text_mode_works(self) -> None:
        proc_json = _run_cli(["--json", str(LEMMA_DAG_STARTER)])
        self.assertEqual(proc_json.returncode, 0, proc_json.stderr)
        data = json.loads(proc_json.stdout)
        self.assertEqual(data["incomplete_declarations"], 0)
        self.assertEqual(data["ready_leaves"], [])
        self.assertEqual(data["blocked"], [])
        self.assertEqual(data["waves"], [])
        self.assertEqual(data["critical_path"], [])
        self.assertFalse(data["has_cycles"])

        proc_text = _run_cli([str(LEMMA_DAG_STARTER)])
        self.assertEqual(proc_text.returncode, 0)
        self.assertIn("Ready leaves: (none)", proc_text.stdout)


if __name__ == "__main__":
    unittest.main()
