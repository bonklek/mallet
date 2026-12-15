"""End-to-end tests for all 4 Cross-Domain Meta-Eval Packs (`templates/lenses/meta_eval_*.py`)."""

from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LENSES_DIR = ROOT / "templates" / "lenses"
if str(LENSES_DIR) not in sys.path:
    sys.path.insert(0, str(LENSES_DIR))

from meta_eval_anti_gaming import run_anti_gaming_meta_eval  # noqa: E402
from meta_eval_code_standards import run_code_standards_meta_eval  # noqa: E402
from meta_eval_docs import pair_blind_docs, run_docs_meta_eval  # noqa: E402
from meta_eval_security_bugs import run_security_bugs_meta_eval  # noqa: E402


class TestMetaEvalPacks(unittest.TestCase):
    def test_code_standards_pack_splits_and_lints_cleanly(self) -> None:
        with tempfile.TemporaryDirectory(prefix="mallet-pack-cs-") as td:
            base = Path(td)
            repo = base / "repo"
            state = base / "state"
            out_dir = base / "pack"
            (repo / "src").mkdir(parents=True)
            for i in range(1, 7):
                (repo / "src" / f"mod_{i}.py").write_text(
                    f"def compute_{i}(x: int) -> int:\n    return x + {i}\n",
                    encoding="utf-8",
                )
            res = run_code_standards_meta_eval(
                repo=repo,
                input_patterns=["src/*.py"],
                output_dir=out_dir,
                seed=11,
                state_dir=state,
            )
            self.assertTrue(res["ok"])
            self.assertTrue(res["lint_ok"])
            self.assertGreaterEqual(res["pair_count"], 1)
            self.assertEqual(res["repo"], ".")
            self.assertNotIn("/Users/", json.dumps(res))

    def test_docs_meta_eval_pack_validates_prose_and_visual_oracles(self) -> None:
        res = run_docs_meta_eval(repo=ROOT, min_tpr=0.9, min_tnr=0.9)
        self.assertTrue(res["ok"], f"Docs meta-eval failed: {res}")
        self.assertGreaterEqual(res["prose_oracle"]["tpr"], 0.9)
        self.assertGreaterEqual(res["prose_oracle"]["tnr"], 0.9)
        self.assertGreaterEqual(res["visual_oracle"]["tpr"], 0.9)
        self.assertGreaterEqual(res["visual_oracle"]["tnr"], 0.9)

        with tempfile.TemporaryDirectory(prefix="mallet-pack-doc-") as td:
            base = Path(td)
            paired = pair_blind_docs(ROOT, base / "doc_pack", state_dir=base / "state")
            self.assertTrue(paired["ok"])
            self.assertEqual(paired["pack"]["pair_count"], 2)

    def test_security_bugs_pack_achieves_high_tpr_tnr_and_kappa(self) -> None:
        res = run_security_bugs_meta_eval(min_kappa=0.8, min_tpr=0.9, min_tnr=0.9)
        self.assertTrue(res["ok"], f"Security/bugs meta-eval failed: {res}")
        self.assertEqual(res["tpr"], 1.0)
        self.assertEqual(res["tnr"], 1.0)
        self.assertEqual(res["kappa"], 1.0)

    def test_anti_gaming_pack_rejects_all_stubs_and_preserves_target_file(self) -> None:
        with tempfile.TemporaryDirectory(prefix="mallet-pack-ag-") as td:
            repo = Path(td) / "repo"
            repo.mkdir()
            target = repo / "sol.py"
            target.write_text("def solve(x: int) -> int:\n    return x * 3 + 7\n", encoding="utf-8")
            before_sha = hashlib.sha256(target.read_bytes()).hexdigest()

            # Strong verifier rejects all 3 dummy stubs -> TNR == 1.0, TPR == 1.0 -> PASS
            strong_cmd = f"{sys.executable} -c 'import sol; assert sol.solve(5)==22 and sol.solve(10)==37'"
            res_ok = run_anti_gaming_meta_eval(target, strong_cmd, repo=repo)
            self.assertTrue(res_ok["ok"])
            self.assertEqual(res_ok["tpr"], 1.0)
            self.assertEqual(res_ok["tnr"], 1.0)
            self.assertEqual(hashlib.sha256(target.read_bytes()).hexdigest(), before_sha)

            # Weak rubber-stamp verifier lets stubs pass -> GAMING_GAP_DETECTED
            weak_cmd = f"{sys.executable} -c 'import sol; assert hasattr(sol, \"solve\")'"
            res_bad = run_anti_gaming_meta_eval(target, weak_cmd, repo=repo)
            self.assertFalse(res_bad["ok"])
            self.assertEqual(res_bad["status"], "GAMING_GAP_DETECTED")
            self.assertEqual(res_bad["tnr"], 0.0)


if __name__ == "__main__":
    unittest.main()
