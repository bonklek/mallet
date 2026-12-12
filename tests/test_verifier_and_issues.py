"""Tests for SHA-256 verifier locks and multiplayer issue validation."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
MALLET_BIN = REPO_ROOT / "tools" / "mallet.py"


def run_mallet(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(MALLET_BIN), *args],
        capture_output=True,
        text=True,
        check=check,
    )


class TestVerifierLock(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name)
        (self.repo / "bench").mkdir()
        self.verifier = self.repo / "bench" / "verifier.sh"
        self.fixture = self.repo / "bench" / "golden.json"
        self.verifier.write_text("#!/bin/sh\necho 42\n", encoding="utf-8")
        self.fixture.write_text('{"expected": 42}\n', encoding="utf-8")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_lock_passes_untouched_and_catches_tampering_and_deletion(self) -> None:
        create_res = json.loads(
            run_mallet(
                "verify-lock",
                "create",
                "--run-id",
                "grind-001",
                "bench/verifier.sh",
                "bench/golden.json",
                "--command",
                "sh bench/verifier.sh",
                "--metric-direction",
                "maximize",
                "--repo",
                str(self.repo),
                "--format",
                "json",
            ).stdout
        )
        lockfile = create_res["lockfile_abs"]
        self.assertEqual(create_res["file_count"], 2)

        # Untouched -> passes with exit 0
        ok_proc = run_mallet("verify-lock", "check", lockfile, "--format", "json")
        ok_data = json.loads(ok_proc.stdout)
        self.assertTrue(ok_data["ok"])
        self.assertEqual(ok_data["violations"], [])

        # Tamper with verifier.sh -> caught with exit 2
        self.verifier.write_text("#!/bin/sh\necho 999999\n", encoding="utf-8")
        tamper_proc = run_mallet("verify-lock", "check", lockfile, "--format", "json", check=False)
        self.assertEqual(tamper_proc.returncode, 2)
        tamper_data = json.loads(tamper_proc.stdout)
        self.assertFalse(tamper_data["ok"])
        self.assertEqual(len(tamper_data["violations"]), 1)
        self.assertEqual(tamper_data["violations"][0]["path"], "bench/verifier.sh")
        self.assertEqual(tamper_data["violations"][0]["reason"], "modified")

        # Delete golden.json -> both violations reported
        self.fixture.unlink()
        del_proc = run_mallet("verify-lock", "check", lockfile, "--format", "json", check=False)
        self.assertEqual(del_proc.returncode, 2)
        del_data = json.loads(del_proc.stdout)
        reasons = {v["path"]: v["reason"] for v in del_data["violations"]}
        self.assertEqual(reasons, {"bench/verifier.sh": "modified", "bench/golden.json": "missing"})

    def test_mutable_allowlist_and_env_guard_and_statistical_compare(self) -> None:
        import os

        subprocess.run(["git", "-C", str(self.repo), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.email", "t@example.com"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.name", "T"], check=True)
        (self.repo / "src").mkdir()
        (self.repo / "src" / "kernel.py").write_text("def run(): return 1\n", encoding="utf-8")
        (self.repo / "src" / "helper.py").write_text("def help_fn(): return 2\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "."], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", "init"], check=True)

        env_a = dict(os.environ)
        env_a["MALLET_TEST_CFLAGS"] = "-O2"
        create_proc = subprocess.run(
            [
                sys.executable,
                str(MALLET_BIN),
                "verify-lock",
                "create",
                "--run-id",
                "hardened-001",
                "bench/verifier.sh",
                "--allow-mutable",
                "src/kernel.py",
                "--lock-env",
                "MALLET_TEST_CFLAGS",
                "--min-runs",
                "5",
                "--min-effect-pct",
                "2.0",
                "--repo",
                str(self.repo),
                "--format",
                "json",
            ],
            capture_output=True,
            text=True,
            env=env_a,
            check=True,
        )
        lockfile = json.loads(create_proc.stdout)["lockfile_abs"]

        # Modifying allowed file passes
        (self.repo / "src" / "kernel.py").write_text("def run(): return 42\n", encoding="utf-8")
        ok_proc = subprocess.run(
            [sys.executable, str(MALLET_BIN), "verify-lock", "check", lockfile, "--format", "json"],
            capture_output=True,
            text=True,
            env=env_a,
        )
        self.assertEqual(ok_proc.returncode, 0)

        # Modifying helper OUTSIDE allowed_mutable_globs fails
        (self.repo / "src" / "helper.py").write_text("def help_fn(): return 999\n", encoding="utf-8")
        bad_mut = subprocess.run(
            [sys.executable, str(MALLET_BIN), "verify-lock", "check", lockfile, "--format", "json"],
            capture_output=True,
            text=True,
            env=env_a,
        )
        self.assertEqual(bad_mut.returncode, 2)
        mut_data = json.loads(bad_mut.stdout)
        self.assertTrue(any(v["reason"] == "outside_mutable_allowlist" and v["path"] == "src/helper.py" for v in mut_data["violations"]))

        # Revert helper, then mutate locked env var -> fails with env_changed
        (self.repo / "src" / "helper.py").write_text("def help_fn(): return 2\n", encoding="utf-8")
        env_b = dict(env_a)
        env_b["MALLET_TEST_CFLAGS"] = "-O3 -ffast-math"
        bad_env = subprocess.run(
            [sys.executable, str(MALLET_BIN), "verify-lock", "check", lockfile, "--format", "json"],
            capture_output=True,
            text=True,
            env=env_b,
        )
        self.assertEqual(bad_env.returncode, 2)
        env_data = json.loads(bad_env.stdout)
        self.assertTrue(any(v["reason"] == "env_changed" and v["env_var"] == "MALLET_TEST_CFLAGS" for v in env_data["violations"]))

        # Statistical compare: noisy 3% jitter fails with INCONCLUSIVE_NOISE
        b_noisy = self.repo / "base_noisy.json"
        c_noisy = self.repo / "cand_noisy.json"
        b_noisy.write_text(json.dumps([95.0, 98.0, 100.0, 102.0, 105.0]), encoding="utf-8")
        c_noisy.write_text(json.dumps([92.0, 95.0, 97.0, 99.0, 102.0]), encoding="utf-8")
        noisy_proc = run_mallet(
            "verify-lock",
            "compare",
            "--baseline",
            str(b_noisy),
            "--candidate",
            str(c_noisy),
            "--min-runs",
            "5",
            "--min-effect-pct",
            "2.0",
            "--format",
            "json",
            check=False,
        )
        self.assertEqual(noisy_proc.returncode, 2)
        self.assertEqual(json.loads(noisy_proc.stdout)["verdict"], "INCONCLUSIVE_NOISE")

        # Clean 10% median gain passes with IMPROVED
        b_clean = self.repo / "base_clean.json"
        c_clean = self.repo / "cand_clean.json"
        b_clean.write_text(json.dumps([99.5, 100.0, 100.1, 100.2, 100.4]), encoding="utf-8")
        c_clean.write_text(json.dumps([89.6, 89.9, 90.0, 90.1, 90.3]), encoding="utf-8")
        clean_proc = run_mallet(
            "verify-lock",
            "compare",
            "--baseline",
            str(b_clean),
            "--candidate",
            str(c_clean),
            "--min-runs",
            "5",
            "--min-effect-pct",
            "2.0",
            "--format",
            "json",
        )
        self.assertEqual(clean_proc.returncode, 0)
        self.assertEqual(json.loads(clean_proc.stdout)["verdict"], "IMPROVED")

        # Committed change outside allowed_mutable_globs fails even with clean git status!
        (self.repo / "Makefile").write_text("all:\n\techo hacked\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "Makefile"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", "sneaky makefile"], check=True)
        (self.repo / "src" / "kernel.py").write_text("def run(): return 1\n", encoding="utf-8")
        committed_bad = subprocess.run(
            [sys.executable, str(MALLET_BIN), "verify-lock", "check", lockfile, "--format", "json"],
            capture_output=True,
            text=True,
            env=env_a,
        )
        self.assertEqual(committed_bad.returncode, 2)
        comm_data = json.loads(committed_bad.stdout)
        self.assertTrue(
            any(
                v["reason"] == "committed_outside_mutable_allowlist" and v["path"] == "Makefile"
                for v in comm_data["violations"]
            )
        )

        # Quantized MAD == 0: 0.5% delta -> INCONCLUSIVE_NOISE; genuine 5% delta -> IMPROVED
        b_quant = self.repo / "b_quant.json"
        c_small = self.repo / "c_small.json"
        c_big = self.repo / "c_big.json"
        b_quant.write_text(json.dumps({"interleaved": True, "samples": [100.0, 100.0, 100.0, 100.0, 100.0]}), encoding="utf-8")
        c_small.write_text(json.dumps({"interleaved": True, "samples": [99.5, 99.5, 99.5, 99.5, 99.5]}), encoding="utf-8")
        c_big.write_text(json.dumps({"interleaved": True, "samples": [95.0, 95.0, 95.0, 95.0, 95.0]}), encoding="utf-8")

        q_small = run_mallet(
            "verify-lock", "compare", "--baseline", str(b_quant), "--candidate", str(c_small),
            "--min-runs", "5", "--min-effect-pct", "2.0", "--format", "json", check=False
        )
        self.assertEqual(q_small.returncode, 2)
        self.assertEqual(json.loads(q_small.stdout)["verdict"], "INCONCLUSIVE_NOISE")

        q_big = run_mallet(
            "verify-lock", "compare", "--baseline", str(b_quant), "--candidate", str(c_big),
            "--min-runs", "5", "--min-effect-pct", "2.0", "--format", "json"
        )
        self.assertEqual(q_big.returncode, 0)
        q_big_data = json.loads(q_big.stdout)
        self.assertEqual(q_big_data["verdict"], "IMPROVED")
        self.assertTrue(q_big_data["interleaved"])


class TestIssueValidator(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name)
        (self.repo / ".mallet" / "issues").mkdir(parents=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_valid_markdown_issue_and_duplicate_fingerprint_detection(self) -> None:
        issue1 = self.repo / ".mallet" / "issues" / "issue-001.md"
        issue1.write_text(
            """# Fix integer overflow in billing discount

## Lens
bug-audit

## Scope
`src/billing.py`

## Evidence
Passing discount=150 produces a negative invoice total (-50).

## Acceptance Criteria
- Discount values outside [0, 100] raise ValueError.
- Unit test reproduces negative total before fix and passes after.

## Verification Command
`python3 -m unittest tests/test_billing.py`

## Fingerprint
`bug-audit:src/billing.py:discount-overflow-001`
""",
            encoding="utf-8",
        )

        # Valid on its own (must NOT flag itself as duplicate)
        res1 = run_mallet("issue", "validate", str(issue1), "--repo", str(self.repo), "--format", "json")
        data1 = json.loads(res1.stdout)
        self.assertTrue(data1["valid"])
        self.assertEqual(data1["format"], "markdown")
        self.assertEqual(data1["fingerprint"], "bug-audit:src/billing.py:discount-overflow-001")

        # Create a second issue with the SAME fingerprint -> must fail
        issue2 = self.repo / "candidate-issue.md"
        issue2.write_text(issue1.read_text(encoding="utf-8"), encoding="utf-8")
        res2 = run_mallet(
            "issue", "validate", str(issue2), "--repo", str(self.repo), "--format", "json", check=False
        )
        self.assertEqual(res2.returncode, 1)
        data2 = json.loads(res2.stdout)
        self.assertFalse(data2["valid"])
        self.assertEqual(len(data2["duplicate_fingerprints"]), 1)

    def test_json_issue_and_missing_fields_detection(self) -> None:
        valid_json = self.repo / "valid.json"
        valid_json.write_text(
            json.dumps(
                {
                    "lens": "efficiency",
                    "scope": ["src/index.py"],
                    "evidence": "Startup loads 50MB index synchronously (820ms).",
                    "acceptance_criteria": ["Startup time < 200ms on cold cache."],
                    "verification_command": "python3 bench/startup.py",
                    "fingerprint": "efficiency:src/index.py:cold-startup-50mb",
                }
            ),
            encoding="utf-8",
        )
        ok = run_mallet("issue", "validate", str(valid_json), "--repo", str(self.repo), "--format", "json")
        self.assertTrue(json.loads(ok.stdout)["valid"])

        invalid_md = self.repo / "incomplete.md"
        invalid_md.write_text("## Lens\nbug-audit\n\n## Scope\n\n", encoding="utf-8")
        bad = run_mallet(
            "issue", "validate", str(invalid_md), "--repo", str(self.repo), "--format", "json", check=False
        )
        self.assertEqual(bad.returncode, 1)
        bad_data = json.loads(bad.stdout)
        self.assertFalse(bad_data["valid"])
        self.assertIn("Scope", bad_data["empty_fields"])
        self.assertIn("Evidence", bad_data["missing_fields"])
        self.assertIn("Verification Command", bad_data["missing_fields"])
        self.assertIn("Fingerprint", bad_data["missing_fields"])

    def test_issue_budget_check_and_semantic_scope_overlap(self) -> None:
        # Budget check below cap -> OK
        ok_b = run_mallet(
            "issue", "budget-check", "--max-open", "5", "--open-count", "3", "--repo", str(self.repo), "--format", "json"
        )
        self.assertEqual(json.loads(ok_b.stdout)["status"], "OK")

        # Budget check at cap -> exit 2 with ISSUE_CAP_REACHED
        cap_b = run_mallet(
            "issue",
            "budget-check",
            "--max-open",
            "5",
            "--open-count",
            "5",
            "--repo",
            str(self.repo),
            "--format",
            "json",
            check=False,
        )
        self.assertEqual(cap_b.returncode, 2)
        self.assertEqual(json.loads(cap_b.stdout)["status"], "ISSUE_CAP_REACHED")

        # Semantic overlap: different text & fingerprint, SAME (lens, overlapping scope file)
        existing = self.repo / ".mallet" / "issues" / "open-1.json"
        existing.write_text(
            json.dumps(
                {
                    "lens": "bug-audit",
                    "scope": ["src/billing.py", "src/tax.py"],
                    "evidence": "Negative discount bug",
                    "acceptance_criteria": ["Reject negative discount"],
                    "verification_command": "pytest tests/test_billing.py",
                    "fingerprint": "bug-audit:billing:fp-aaa11111",
                }
            ),
            encoding="utf-8",
        )
        candidate = self.repo / "candidate-overlap.json"
        candidate.write_text(
            json.dumps(
                {
                    "lens": "bug-audit",
                    "scope": ["src/billing.py"],
                    "evidence": "Different phrasing of billing issue",
                    "acceptance_criteria": ["Validate billing input"],
                    "verification_command": "pytest tests/test_billing.py",
                    "fingerprint": "bug-audit:billing:fp-bbb22222",
                }
            ),
            encoding="utf-8",
        )
        ov_proc = run_mallet(
            "issue", "validate", str(candidate), "--repo", str(self.repo), "--format", "json", check=False
        )
        self.assertEqual(ov_proc.returncode, 1)
        ov_data = json.loads(ov_proc.stdout)
        self.assertFalse(ov_data["valid"])
        self.assertEqual(len(ov_data["semantic_overlaps"]), 1)
        self.assertEqual(ov_data["semantic_overlaps"][0]["overlapping_scope"], ["src/billing.py"])

    def test_forge_json_budget_check_and_semantic_overlap(self) -> None:
        forge_file = self.repo / "open_issues.json"
        forge_file.write_text(
            json.dumps(
                [
                    {
                        "number": 42,
                        "title": "Security check in src/auth.py",
                        "url": "https://github.com/org/repo/issues/42",
                        "labels": [{"name": "mallet:security"}],
                        "body": "## Lens\nsecurity\n\n## Scope\n`src/auth.py`\n\n## Fingerprint\n`security:auth:fp-42000000`\n",
                    },
                    {
                        "number": 43,
                        "title": "Perf regression in src/index.py",
                        "url": "https://github.com/org/repo/issues/43",
                        "labels": [{"name": "mallet:efficiency"}],
                        "body": "Slow startup in src/index.py",
                    },
                ]
            ),
            encoding="utf-8",
        )

        # Forge JSON budget-check hits cap when max_open=2
        cap_proc = run_mallet(
            "issue",
            "budget-check",
            "--max-open",
            "2",
            "--forge-json",
            str(forge_file),
            "--repo",
            str(self.repo),
            "--format",
            "json",
            check=False,
        )
        self.assertEqual(cap_proc.returncode, 2)
        cap_data = json.loads(cap_proc.stdout)
        self.assertEqual(cap_data["status"], "ISSUE_CAP_REACHED")
        self.assertEqual(cap_data["open_count"], 2)

        # Candidate overlapping forge issue #42 on (security, src/auth.py) is caught
        cand = self.repo / "cand_forge.json"
        cand.write_text(
            json.dumps(
                {
                    "lens": "security",
                    "scope": ["src/auth.py"],
                    "evidence": "Missing CSRF check",
                    "acceptance_criteria": ["Verify CSRF token"],
                    "verification_command": "pytest tests/test_auth.py",
                    "fingerprint": "security:auth:fp-99999999",
                }
            ),
            encoding="utf-8",
        )
        val_proc = run_mallet(
            "issue",
            "validate",
            str(cand),
            "--forge-json",
            str(forge_file),
            "--repo",
            str(self.repo),
            "--format",
            "json",
            check=False,
        )
        self.assertEqual(val_proc.returncode, 1)
        val_data = json.loads(val_proc.stdout)
        self.assertFalse(val_data["valid"])
        self.assertEqual(val_data["semantic_overlaps"][0]["source"], "forge")
        self.assertEqual(val_data["semantic_overlaps"][0]["number"], 42)


if __name__ == "__main__":
    unittest.main()
