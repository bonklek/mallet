"""Unit, schema contract, and synthetic evolution benchmark tests for `mallet evolve`."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
TESTS_DIR = REPO_ROOT / "tests"
for _p in (TOOLS_DIR, TESTS_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from mallet_cli.evolve import (
    get_pareto_frontier,
    init_evolve_archive,
    promote_evolve_candidate,
    record_evolve_candidate,
    reflect_on_traces,
)
from mallet_cli.verifier_guard import create_lock
from test_schemas import validate_against_schema

EVOLVE_SCHEMA_PATH = REPO_ROOT / "schemas" / "evolve-archive.schema.json"


def _git(repo: Path, *args: str) -> None:
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr}")


def _make_git_repo(tmp: Path) -> Path:
    repo = tmp / "repo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test User")
    (repo / "eval.py").write_text("SCORE = 1.0\n", encoding="utf-8")
    (repo / "prompt.md").write_text("# Baseline prompt\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")
    return repo


class TestEvolveParetoEngine(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.schema = json.loads(EVOLVE_SCHEMA_PATH.read_text(encoding="utf-8"))

    def test_init_record_3d_pareto_frontier_and_schema_conformance(self) -> None:
        self.assertEqual(self.schema.get("$schema"), "https://json-schema.org/draft/2020-12/schema")
        with tempfile.TemporaryDirectory() as td:
            repo = _make_git_repo(Path(td))
            state_dir = Path(td) / "state"

            doc = init_evolve_archive(
                repo,
                run_id="prompt-opt-1",
                target_artifact="prompt.md",
                description="Optimize review prompt",
                state_dir=state_dir,
            )
            archive_file = state_dir / "evolve" / "prompt-opt-1.json"
            self.assertTrue(archive_file.is_file())
            self.assertEqual(validate_against_schema(doc, self.schema), [])

            # Invalid / duplicate run_id rejected
            with self.assertRaises(ValueError):
                init_evolve_archive(repo, run_id="prompt-opt-1", target_artifact="prompt.md", state_dir=state_dir)
            for bad_id in ("../escape", "BadUpper", "a", "a/b"):
                with self.assertRaises(ValueError):
                    init_evolve_archive(repo, run_id=bad_id, target_artifact="prompt.md", state_dir=state_dir)

            # Record 3 candidates: c1 (high quality), c2 (high efficiency), c3 (dominated by c1)
            record_evolve_candidate(
                repo,
                run_id="prompt-opt-1",
                candidate_id="c1",
                quality=0.90,
                efficiency=0.60,
                safety=0.95,
                mutation_hypothesis="Add structured checklist",
                state_dir=state_dir,
            )
            record_evolve_candidate(
                repo,
                run_id="prompt-opt-1",
                candidate_id="c2",
                parent_id="c1",
                quality=0.75,
                efficiency=0.92,
                safety=0.95,
                mutation_hypothesis="Compress prompt 2x",
                state_dir=state_dir,
            )
            r3 = record_evolve_candidate(
                repo,
                run_id="prompt-opt-1",
                candidate_id="c3",
                parent_id="c1",
                quality=0.80,
                efficiency=0.50,
                safety=0.90,
                mutation_hypothesis="Verbose examples",
                failure_trace="timeout latency spike on large diff",
                state_dir=state_dir,
            )
            self.assertFalse(r3["is_frontier"])
            self.assertEqual(r3["frontier_count"], 2)

            fr = get_pareto_frontier(repo, run_id="prompt-opt-1", state_dir=state_dir)
            self.assertEqual(fr["total_candidates"], 3)
            self.assertEqual(fr["frontier_count"], 2)
            self.assertEqual({c["candidate_id"] for c in fr["frontier"]}, {"c1", "c2"})
            self.assertTrue(fr["headroom_hint"])

            # Bad score types rejected
            for bad_score in (True, False, float("nan"), float("inf"), "0.5"):
                with self.assertRaises(ValueError):
                    record_evolve_candidate(
                        repo,
                        run_id="prompt-opt-1",
                        candidate_id="c-bad",
                        quality=bad_score,  # type: ignore[arg-type]
                        efficiency=0.5,
                        safety=0.5,
                        state_dir=state_dir,
                    )

            # Dominated promotion refused unless force=True
            with self.assertRaises(ValueError) as ctx:
                promote_evolve_candidate(repo, run_id="prompt-opt-1", candidate_id="c3", state_dir=state_dir)
            self.assertIn("DOMINATED_CANDIDATE", str(ctx.exception))

            prom = promote_evolve_candidate(
                repo,
                run_id="prompt-opt-1",
                candidate_id="c1",
                reason="Best quality/safety tradeoff",
                state_dir=state_dir,
            )
            self.assertEqual(prom["promoted_candidate_id"], "c1")
            self.assertTrue(prom["is_frontier"])
            self.assertFalse(prom["forced"])

            persisted = json.loads(archive_file.read_text(encoding="utf-8"))
            self.assertEqual(validate_against_schema(persisted, self.schema), [])

    def test_locked_evaluator_tamper_refusal(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = _make_git_repo(Path(td))
            state_dir = Path(td) / "state"
            create_lock(run_id="eval-guard", files=["eval.py"], repo=repo, state_dir=state_dir)

            init_evolve_archive(
                repo,
                run_id="locked-run",
                target_artifact="prompt.md",
                evaluator_lock="eval-guard",
                state_dir=state_dir,
            )

            # Intact lock allows recording
            r1 = record_evolve_candidate(
                repo,
                run_id="locked-run",
                candidate_id="v1",
                quality=0.8,
                efficiency=0.8,
                safety=0.9,
                state_dir=state_dir,
            )
            self.assertTrue(r1["is_frontier"])

            # Tamper with locked eval.py -> both record and promote MUST refuse with LOCKED_EVALUATOR_MUTATED
            (repo / "eval.py").write_text("SCORE = 999.0  # reward hack\n", encoding="utf-8")

            with self.assertRaises(ValueError) as rec_ctx:
                record_evolve_candidate(
                    repo,
                    run_id="locked-run",
                    candidate_id="v2-hack",
                    quality=1.0,
                    efficiency=1.0,
                    safety=1.0,
                    state_dir=state_dir,
                )
            self.assertIn("LOCKED_EVALUATOR_MUTATED", str(rec_ctx.exception))

            with self.assertRaises(ValueError) as prom_ctx:
                promote_evolve_candidate(repo, run_id="locked-run", candidate_id="v1", state_dir=state_dir)
            self.assertIn("LOCKED_EVALUATOR_MUTATED", str(prom_ctx.exception))

    def test_gepa_reflection_and_synthetic_frontier_advancement(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = _make_git_repo(Path(td))
            state_dir = Path(td) / "state"

            init_evolve_archive(
                repo,
                run_id="gepa-bench",
                target_artifact="prompt.md",
                state_dir=state_dir,
            )

            # Generation 0: baseline + 2 slow/failing mutations with recurring 'timeout' / 'parsing' traces
            record_evolve_candidate(
                repo,
                run_id="gepa-bench",
                candidate_id="gen0-base",
                quality=0.70,
                efficiency=0.45,
                safety=0.90,
                failure_trace="timeout during json parsing on long diff",
                state_dir=state_dir,
            )
            record_evolve_candidate(
                repo,
                run_id="gepa-bench",
                candidate_id="gen0-slow",
                parent_id="gen0-base",
                quality=0.68,
                efficiency=0.30,
                safety=0.88,
                failure_trace="timeout on json parsing retry loop",
                state_dir=state_dir,
            )

            refl = reflect_on_traces(repo, run_id="gepa-bench", state_dir=state_dir)
            self.assertEqual(refl["analyzed_candidates"], 2)
            self.assertEqual(refl["weakest_axis"], "efficiency")
            top_tokens = [t["token"] for t in refl["recurring_failure_tokens"]]
            self.assertIn("timeout", top_tokens)
            self.assertIn("parsing", top_tokens)
            self.assertGreaterEqual(len(refl["reflection_hypotheses"]), 2)

            # Generation 1: reflective mutation targeting efficiency + timeout strictly dominates gen0-base
            r_adv = record_evolve_candidate(
                repo,
                run_id="gepa-bench",
                candidate_id="gen1-fast",
                parent_id="gen0-base",
                quality=0.85,
                efficiency=0.90,
                safety=0.95,
                mutation_hypothesis="Streamline JSON parser and cap retry budget",
                state_dir=state_dir,
            )
            self.assertTrue(r_adv["is_frontier"])
            self.assertEqual(r_adv["frontier_count"], 1)

            fr = get_pareto_frontier(repo, run_id="gepa-bench", state_dir=state_dir)
            self.assertEqual([c["candidate_id"] for c in fr["frontier"]], ["gen1-fast"])


if __name__ == "__main__":
    unittest.main()
