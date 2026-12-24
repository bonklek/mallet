"""Unit and CLI tests for `tools/mallet_cli/eval_runner.py` (`mallet eval run`)."""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MALLET_CLI = ROOT / "tools" / "mallet.py"
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

from mallet_cli.eval_registry import register_eval_suite  # noqa: E402
from mallet_cli.eval_runner import render_eval_run_text, run_eval_suites  # noqa: E402


class TestEvalRunner(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="mallet-eval-runner-")
        base = Path(self._tmp.name)
        self.repo = base / "repo"
        self.state = base / "state"
        self.repo.mkdir()
        self.state.mkdir()

        register_eval_suite(
            self.repo,
            eval_id="suite-pass",
            kind="deterministic-code",
            category="correctness",
            primary_metric="pass_rate",
            command="python3 -c 'from pathlib import Path; print(\"ok home=\" + str(Path.home()) + \"/secret\")'",
            state_dir=self.state,
        )
        register_eval_suite(
            self.repo,
            eval_id="suite-fail",
            kind="adversarial-redteam",
            category="safety-security",
            primary_metric="tnr",
            safety_floor=1.0,
            command="python3 -c 'import sys; sys.stderr.write(\"boom\\n\"); sys.exit(3)'",
            state_dir=self.state,
        )
        register_eval_suite(
            self.repo,
            eval_id="suite-slow",
            kind="statistical-benchmark",
            category="efficiency-cost",
            primary_metric="latency_ms",
            guardrails={"min_runs": 5, "interleaved": True},
            command="python3 -c 'import time; time.sleep(5)'",
            state_dir=self.state,
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_suite_selection_filtering_and_errors(self) -> None:
        with self.assertRaises(ValueError):
            run_eval_suites(self.repo, self.state)
        with self.assertRaises(ValueError):
            run_eval_suites(self.repo, self.state, suite_ids=["does-not-exist"])

        res_cat = run_eval_suites(self.repo, self.state, category="correctness")
        self.assertTrue(res_cat["passed"])
        self.assertEqual(res_cat["total"], 1)
        self.assertEqual(res_cat["results"][0]["suite_id"], "suite-pass")

        res_kind = run_eval_suites(self.repo, self.state, kind="adversarial-redteam")
        self.assertFalse(res_kind["passed"])
        self.assertEqual(res_kind["failed_count"], 1)
        self.assertEqual(res_kind["results"][0]["returncode"], 3)
        self.assertIn("boom", res_kind["results"][0]["stderr_tail"])
        self.assertIn("FAIL", render_eval_run_text(res_kind))

    def test_non_utf8_output_does_not_abort_batch(self) -> None:
        register_eval_suite(
            self.repo,
            eval_id="suite-bytes",
            kind="deterministic-code",
            category="correctness",
            primary_metric="pass_rate",
            command="python3 -c 'import os; os.write(1, bytes([255])); os.write(2, bytes([254]))'",
            state_dir=self.state,
        )
        result = run_eval_suites(
            self.repo, self.state, suite_ids=["suite-bytes", "suite-pass"], record=True
        )
        self.assertTrue(result["passed"])
        self.assertEqual(result["total"], 2)
        self.assertEqual(result["results"][0]["stdout_tail"], "\ufffd")
        self.assertEqual(result["results"][0]["stderr_tail"], "\ufffd")
        self.assertIn("ok home=~/secret", result["results"][1]["stdout_tail"])
        recorded = json.loads((self.state / "evals" / "runs.jsonl").read_text())
        self.assertEqual(recorded["results"], result["results"])

    def test_timeout_handling(self) -> None:
        res = run_eval_suites(self.repo, self.state, suite_ids=["suite-slow"], timeout_sec=1)
        self.assertFalse(res["passed"])
        self.assertEqual(res["failed_count"], 1)
        item = res["results"][0]
        self.assertTrue(item["timed_out"])
        self.assertEqual(item["returncode"], 124)
        self.assertIn("TIMEOUT", render_eval_run_text(res))

    @unittest.skipUnless(os.name == "posix", "POSIX process group test")
    def test_timeout_stops_shell_descendants(self) -> None:
        register_eval_suite(
            self.repo,
            eval_id="suite-late-write",
            kind="deterministic-code",
            category="correctness",
            primary_metric="pass_rate",
            command=(
                "python3 -c " + shlex.quote(
                    'import time; from pathlib import Path; '
                    'Path("started").touch(); time.sleep(2); Path("late").touch()'
                )
            ),
            state_dir=self.state,
        )
        res = run_eval_suites(self.repo, self.state, suite_ids=["suite-late-write"], timeout_sec=1)
        self.assertTrue(res["results"][0]["timed_out"])
        self.assertTrue((self.repo / "started").exists(), "child must have started")
        time.sleep(2)
        self.assertFalse((self.repo / "late").exists(), "timed-out child survived")

    def test_record_jsonl_and_home_path_redaction(self) -> None:
        home_str = str(Path.home())
        res = run_eval_suites(self.repo, self.state, suite_ids=["suite-pass"], record=True)
        self.assertTrue(res["passed"])
        self.assertTrue(res["recorded"])
        self.assertNotIn(home_str, res["results"][0]["stdout_tail"])
        self.assertIn("~/secret", res["results"][0]["stdout_tail"])

        runs_file = self.state / "evals" / "runs.jsonl"
        self.assertTrue(runs_file.is_file())
        raw = runs_file.read_text(encoding="utf-8")
        self.assertNotIn(home_str, raw)
        self.assertNotIn(str(self.repo), raw)
        lines = [json.loads(ln) for ln in raw.splitlines() if ln.strip()]
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0]["passed_count"], 1)

    def test_eval_output_redacts_secret_before_tail_and_recording(self) -> None:
        import shlex

        # Invent a token-shaped sentinel at runtime, not a real credential.
        token = "gh" + "p_" + "Z" * 36
        output = token + " " + "x" * 370
        command = "python3 -c " + shlex.quote(
            f"import sys; print({output!r}); print({token!r}, file=sys.stderr)"
        )
        register_eval_suite(
            self.repo, eval_id="suite-secret", kind="deterministic-code",
            category="correctness", primary_metric="pass_rate", command=command,
            state_dir=self.state,
        )
        report = run_eval_suites(
            self.repo, self.state, suite_ids=["suite-secret"], record=True,
        )
        result = report["results"][0]
        self.assertTrue(report["passed"])
        self.assertNotIn(token[-16:], result["stdout_tail"])
        self.assertEqual(result["stderr_tail"], "[REDACTED:github_token]")
        self.assertTrue(result["stdout_tail"].endswith("x" * 370))
        persisted = (self.state / "evals" / "runs.jsonl").read_text(encoding="utf-8")
        self.assertNotIn(token[-16:], persisted)
        self.assertIn("[REDACTED:github_token]", persisted)

    def test_cli_eval_run_pass_and_fail_exit_codes(self) -> None:
        proc_ok = subprocess.run(
            [
                sys.executable,
                str(MALLET_CLI),
                "eval",
                "run",
                "--repo",
                str(self.repo),
                "--state-dir",
                str(self.state),
                "--suite",
                "suite-pass",
                "--record",
                "--format",
                "json",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc_ok.returncode, 0, proc_ok.stderr)
        doc_ok = json.loads(proc_ok.stdout)
        self.assertTrue(doc_ok["passed"])
        self.assertEqual(doc_ok["total"], 1)

        proc_fail = subprocess.run(
            [
                sys.executable,
                str(MALLET_CLI),
                "eval",
                "run",
                "--repo",
                str(self.repo),
                "--state-dir",
                str(self.state),
                "--suite",
                "suite-pass",
                "--suite",
                "suite-fail",
                "--format",
                "text",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc_fail.returncode, 1)
        self.assertIn("Mallet Eval Run [FAIL]: 1/2 passed, 1 failed", proc_fail.stdout)


if __name__ == "__main__":
    unittest.main()
