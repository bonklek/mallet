"""Unit tests for formal-verification and math-proof helper scripts under templates/."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SORRY_COUNTER = REPO_ROOT / "templates" / "math-proof" / "sorry_counter.py"
AXIOM_CHECK = REPO_ROOT / "templates" / "math-proof" / "axiom_check.py"
FALSIFY_STARTER = REPO_ROOT / "templates" / "math-proof" / "falsify_starter.py"
LEMMA_DAG_STARTER = REPO_ROOT / "templates" / "math-proof" / "lemma_dag_starter.lean"
MUTATION_GATE = REPO_ROOT / "templates" / "formal-verify" / "mutation_gate.py"


def _run_py(script: Path, args: list[str], *, stdin: str | None = None, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(script), *args],
        input=stdin,
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        check=False,
    )


class TestSorryCounter(unittest.TestCase):
    def test_clean_lemma_dag_starter(self) -> None:
        proc = _run_py(SORRY_COUNTER, ["--fail-on-nonzero", str(LEMMA_DAG_STARTER)])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertTrue(data["clean"])
        self.assertEqual(data["total_sorry"], 0)
        self.assertEqual(data["total_admit"], 0)
        self.assertEqual(data["total_axioms"], 0)

        score_proc = _run_py(SORRY_COUNTER, ["--score-only", str(LEMMA_DAG_STARTER)])
        self.assertEqual(score_proc.returncode, 0)
        self.assertEqual(score_proc.stdout.strip(), "0")

    def test_counts_real_sorry_admit_axiom_ignoring_comments_and_strings(self) -> None:
        lean_src = (
            "/- outer /- nested sorry admit axiom -/ comment -/\n"
            "-- line comment sorry admit axiom\n"
            "axiom custom_unsound : False\n"
            "theorem t : True := by\n"
            '  have s : String := "sorry admit axiom"\n'
            "  have h1 : True := by admit\n"
            "  sorry\n"
        )
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "Proof.lean"
            p.write_text(lean_src, encoding="utf-8")

            proc = _run_py(SORRY_COUNTER, ["--fail-on-nonzero", str(p)])
            self.assertEqual(proc.returncode, 1)
            data = json.loads(proc.stdout)
            self.assertFalse(data["clean"])
            self.assertEqual(data["total_sorry"], 1)
            self.assertEqual(data["total_admit"], 1)
            self.assertEqual(data["total_axioms"], 1)
            self.assertEqual(data["remaining_obligations"], 2)

            score_proc = _run_py(SORRY_COUNTER, ["--score-only", str(p)])
            self.assertEqual(score_proc.returncode, 0)
            self.assertEqual(score_proc.stdout.strip(), "2")

    def test_char_literal_quote_attribute_axiom_and_primed_identifiers(self) -> None:
        """Repro: char literal '\"' must not swallow file; @[simp]/local axiom caught; sorry'/Foo.sorry ignored."""
        lean_src = (
            "def quoteChar : Char := '\"'\n"
            "def sorry' : Nat := 1\n"
            "def useField (x : Nat) : Nat := Foo.sorry\n"
            "@[simp] axiom sneaky_attr_axiom : False\n"
            "local axiom sneaky_local_axiom : False\n"
            "theorem real_hole : True := by\n"
            "  sorry\n"
        )
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "EdgeCases.lean"
            p.write_text(lean_src, encoding="utf-8")

            proc = _run_py(SORRY_COUNTER, ["--fail-on-nonzero", str(p)])
            self.assertEqual(proc.returncode, 1)
            data = json.loads(proc.stdout)
            self.assertEqual(data["total_sorry"], 1, data)
            self.assertEqual(data["total_axioms"], 2, data)
            self.assertFalse(data["clean"])


class TestAxiomCheck(unittest.TestCase):
    def test_accepts_standard_and_zero_axioms(self) -> None:
        inp = (
            "'MalletMathProof.main_theorem' depends on axioms: [propext, Classical.choice, Quot.sound]\n"
            "'MalletMathProof.trivial' does not depend on any axioms\n"
        )
        proc = _run_py(
            AXIOM_CHECK,
            ["--theorem", "MalletMathProof.main_theorem", "--theorem", "MalletMathProof.trivial"],
            stdin=inp,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout)
        data = json.loads(proc.stdout)
        self.assertTrue(data["ok"])
        self.assertEqual(data["theorems_checked"], 2)
        self.assertEqual(data["forbidden_axioms"], [])

    def test_rejects_sorry_and_custom_axioms(self) -> None:
        proc_sorry = _run_py(
            AXIOM_CHECK,
            [],
            stdin="'Foo.bar' depends on axioms: [propext, sorryAx]\n",
        )
        self.assertEqual(proc_sorry.returncode, 1)
        data_sorry = json.loads(proc_sorry.stdout)
        self.assertFalse(data_sorry["ok"])
        self.assertIn("sorryAx", data_sorry["forbidden_axioms"])

        proc_custom = _run_py(
            AXIOM_CHECK,
            [],
            stdin="'Foo.baz' depends on axioms: [propext, MyCustomAxiom, Lean.ofReduceBool]\n",
        )
        self.assertEqual(proc_custom.returncode, 1)
        data_custom = json.loads(proc_custom.stdout)
        self.assertFalse(data_custom["ok"])
        self.assertEqual(set(data_custom["forbidden_axioms"]), {"MyCustomAxiom", "Lean.ofReduceBool"})

    def test_fails_closed_on_empty_or_missing_theorem(self) -> None:
        proc_empty = _run_py(AXIOM_CHECK, [], stdin="")
        self.assertEqual(proc_empty.returncode, 1)
        data_empty = json.loads(proc_empty.stdout)
        self.assertFalse(data_empty["ok"])
        self.assertEqual(data_empty["theorems_checked"], 0)

        proc_missing = _run_py(
            AXIOM_CHECK,
            ["--theorem", "Expected.thm"],
            stdin="'Other.thm' does not depend on any axioms\n",
        )
        self.assertEqual(proc_missing.returncode, 1)
        data_missing = json.loads(proc_missing.stdout)
        self.assertFalse(data_missing["ok"])

    def test_parses_lean_cli_info_prefix_and_multiline_axiom_lists(self) -> None:
        """Repro: real `lean` CLI output includes `file:line:col: info:` prefixes and wrapped axiom lists."""
        clean_cli = (
            "Proof.lean:42:0: info: 'MalletMathProof.main_theorem' depends on axioms: [propext,\n"
            " Classical.choice,\n"
            " Quot.sound]\n"
            "info: Proof.lean:45:0: 'MalletMathProof.trivial' does not depend on any axioms\n"
        )
        proc = _run_py(
            AXIOM_CHECK,
            ["--theorem", "MalletMathProof.main_theorem", "--theorem", "MalletMathProof.trivial"],
            stdin=clean_cli,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout)
        data = json.loads(proc.stdout)
        self.assertTrue(data["ok"])
        self.assertEqual(data["theorems_checked"], 2)

        bad_cli = (
            "Proof.lean:99:0: info: 'MalletMathProof.broken' depends on axioms: [propext,\n"
            " sorryAx]\n"
        )
        proc_bad = _run_py(AXIOM_CHECK, [], stdin=bad_cli)
        self.assertEqual(proc_bad.returncode, 1, proc_bad.stdout)
        data_bad = json.loads(proc_bad.stdout)
        self.assertFalse(data_bad["ok"])
        self.assertIn("sorryAx", data_bad["forbidden_axioms"])


class TestFalsifyStarter(unittest.TestCase):
    def test_runs_cleanly_with_no_counterexample(self) -> None:
        proc = _run_py(FALSIFY_STARTER, ["--max-n", "25", "--trials", "100", "--seed", "42"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["verdict"], "NO_COUNTEREXAMPLE_FOUND")
        self.assertGreater(data["checked"], 100)


class TestMutationGate(unittest.TestCase):
    def _make_sample_project(self, root: Path) -> tuple[Path, str]:
        target = root / "ledger.py"
        target.write_text(
            "def transfer(src: int, dst: int, amt: int) -> tuple[int, int]:\n"
            "    if amt < 0 or amt > src:\n"
            "        raise ValueError('invalid')\n"
            "    new_src = src - amt\n"
            "    new_dst = dst + amt\n"
            "    return new_src, new_dst\n",
            encoding="utf-8",
        )
        checker = root / "check_inv.py"
        checker.write_text(
            "import sys\n"
            "from ledger import transfer\n"
            "for s in range(5):\n"
            "    for d in range(5):\n"
            "        for a in range(s + 1):\n"
            "            ns, nd = transfer(s, d, a)\n"
            "            if ns + nd != s + d:\n"
            "                print('VIOLATION: ConservationOfValue', file=sys.stderr)\n"
            "                sys.exit(1)\n"
            "print('ALL INVARIANTS OK')\n",
            encoding="utf-8",
        )
        orig_sha = hashlib.sha256(target.read_bytes()).hexdigest()
        return target, orig_sha

    def test_stage4_pass_and_restores_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            target, orig_sha = self._make_sample_project(root)
            proc = _run_py(
                MUTATION_GATE,
                [
                    "--target", str(target),
                    "--search", "new_dst = dst + amt",
                    "--replace", "new_dst = dst + amt + 1",
                    "--syntax-check-cmd", f"{sys.executable} -m py_compile ledger.py",
                    "--expect-fail-regex", "ConservationOfValue",
                    "--verifier-cmd", f"{sys.executable} check_inv.py",
                    "--cwd", str(root),
                ],
            )
            self.assertEqual(proc.returncode, 0, proc.stdout)
            data = json.loads(proc.stdout)
            self.assertTrue(data["ok"])
            self.assertEqual(data["verdict"], "STAGE4_PASS")
            self.assertTrue(data["mutant_killed"])
            self.assertTrue(data["restored_cleanly"])
            self.assertEqual(hashlib.sha256(target.read_bytes()).hexdigest(), orig_sha)

    def test_mutant_timeout_rejected_and_restores_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            target, orig_sha = self._make_sample_project(root)
            proc = _run_py(
                MUTATION_GATE,
                [
                    "--target", str(target),
                    "--search", "new_dst = dst + amt",
                    "--replace", "import time; time.sleep(5); new_dst = dst + amt",
                    "--verifier-cmd", f"{sys.executable} check_inv.py",
                    "--timeout", "1",
                    "--cwd", str(root),
                ],
            )
            self.assertEqual(proc.returncode, 1)
            data = json.loads(proc.stdout)
            self.assertFalse(data["ok"])
            self.assertEqual(data["verdict"], "MUTANT_TIMEOUT")
            self.assertFalse(data["mutant_killed"])
            self.assertTrue(data["restored_cleanly"])
            self.assertEqual(hashlib.sha256(target.read_bytes()).hexdigest(), orig_sha)

    def test_mutant_invalid_syntax_rejected_and_restores_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            target, orig_sha = self._make_sample_project(root)
            proc = _run_py(
                MUTATION_GATE,
                [
                    "--target", str(target),
                    "--search", "new_dst = dst + amt",
                    "--replace", "new_dst = (dst + amt",
                    "--syntax-check-cmd", f"{sys.executable} -m py_compile ledger.py",
                    "--verifier-cmd", f"{sys.executable} check_inv.py",
                    "--cwd", str(root),
                ],
            )
            self.assertEqual(proc.returncode, 1)
            data = json.loads(proc.stdout)
            self.assertFalse(data["ok"])
            self.assertEqual(data["verdict"], "MUTANT_INVALID_SYNTAX")
            self.assertFalse(data["mutant_killed"])
            self.assertTrue(data["restored_cleanly"])
            self.assertEqual(hashlib.sha256(target.read_bytes()).hexdigest(), orig_sha)

    def test_mutant_unexpected_error_and_vacuous_spec_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            target, orig_sha = self._make_sample_project(root)

            # Unmatched --expect-fail-regex -> MUTANT_UNEXPECTED_ERROR
            proc_unexp = _run_py(
                MUTATION_GATE,
                [
                    "--target", str(target),
                    "--search", "new_dst = dst + amt",
                    "--replace", "new_dst = dst + amt + 1",
                    "--expect-fail-regex", "NonExistentInvariant",
                    "--verifier-cmd", f"{sys.executable} check_inv.py",
                    "--cwd", str(root),
                ],
            )
            self.assertEqual(proc_unexp.returncode, 1)
            data_unexp = json.loads(proc_unexp.stdout)
            self.assertFalse(data_unexp["ok"])
            self.assertEqual(data_unexp["verdict"], "MUTANT_UNEXPECTED_ERROR")
            self.assertFalse(data_unexp["mutant_killed"])
            self.assertEqual(hashlib.sha256(target.read_bytes()).hexdigest(), orig_sha)

            # Vacuous verifier (always exits 0) -> VACUOUS_SPEC_MUTANT_SURVIVED
            proc_vac = _run_py(
                MUTATION_GATE,
                [
                    "--target", str(target),
                    "--search", "new_dst = dst + amt",
                    "--replace", "new_dst = dst + amt + 1",
                    "--verifier-cmd", f"{sys.executable} -c \"print('ok')\"",
                    "--cwd", str(root),
                ],
            )
            self.assertEqual(proc_vac.returncode, 1)
            data_vac = json.loads(proc_vac.stdout)
            self.assertFalse(data_vac["ok"])
            self.assertEqual(data_vac["verdict"], "VACUOUS_SPEC_MUTANT_SURVIVED")
            self.assertFalse(data_vac["mutant_killed"])
            self.assertTrue(data_vac["restored_cleanly"])
            self.assertEqual(hashlib.sha256(target.read_bytes()).hexdigest(), orig_sha)

            # No-op search -> MUTATION_NOOP
            proc_noop = _run_py(
                MUTATION_GATE,
                [
                    "--target", str(target),
                    "--search", "DOES_NOT_EXIST",
                    "--replace", "WHATEVER",
                    "--verifier-cmd", f"{sys.executable} check_inv.py",
                    "--cwd", str(root),
                ],
            )
            self.assertEqual(proc_noop.returncode, 1)
            data_noop = json.loads(proc_noop.stdout)
            self.assertEqual(data_noop["verdict"], "MUTATION_NOOP")
            self.assertEqual(hashlib.sha256(target.read_bytes()).hexdigest(), orig_sha)

    def test_mutant_cmd_deleting_target_restores_cleanly_with_json(self) -> None:
        """Repro: --mutant-cmd deleting target must restore file and emit JSON rather than crashing."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            target, orig_sha = self._make_sample_project(root)
            proc = _run_py(
                MUTATION_GATE,
                [
                    "--target", str(target),
                    "--mutant-cmd", f"{sys.executable} -c \"import pathlib; pathlib.Path('ledger.py').unlink()\"",
                    "--verifier-cmd", f"{sys.executable} check_inv.py",
                    "--cwd", str(root),
                ],
            )
            self.assertEqual(proc.returncode, 1)
            data = json.loads(proc.stdout)
            self.assertFalse(data["ok"])
            self.assertEqual(data["verdict"], "MUTATION_NOOP")
            self.assertTrue(data["restored_cleanly"])
            self.assertTrue(target.is_file())
            self.assertEqual(hashlib.sha256(target.read_bytes()).hexdigest(), orig_sha)


if __name__ == "__main__":
    unittest.main()
