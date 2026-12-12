"""Tests for Control Plane v2: path_policies, strategy profiles, risk envelope, explain, and close-the-loop gates."""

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


class TestControlPlaneV2(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name) / "repo"
        self.state = Path(self._tmp.name) / "state"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.email", "t@example.com"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.name", "T"], check=True)

        (self.repo / "packages" / "billing").mkdir(parents=True)
        (self.repo / "packages" / "search").mkdir(parents=True)
        (self.repo / "packages" / "billing" / "ledger.ts").write_text("export const x = 1;\n", encoding="utf-8")
        (self.repo / "packages" / "search" / "rank.ts").write_text("export const y = 2;\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "."], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", "init"], check=True)

        self.common = ["--repo", str(self.repo), "--state-dir", str(self.state), "--format", "json"]
        run_mallet("init", *self.common)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_override_only_and_reset_only_on_plain_init_json_and_text(self) -> None:
        # Regression: plain `mallet init` (no default_ambition key) -> `ambition set --min-churn 3` must not KeyError
        res_json = json.loads(run_mallet("ambition", "set", "--min-churn", "3", *self.common).stdout)
        self.assertTrue(res_json["ok"])
        self.assertEqual(res_json["default_ambition"], "standard")
        self.assertEqual(res_json["effective_policy"]["min_churn_90d"], 3)

        # Text mode override-only and reset-only
        txt_set = run_mallet(
            "ambition", "set", "--min-churn", "4", "--repo", str(self.repo), "--state-dir", str(self.state)
        ).stdout
        self.assertIn("min_churn_90d:", txt_set)
        self.assertIn("4", txt_set)

        res_reset = json.loads(run_mallet("ambition", "set", "--reset-overrides", *self.common).stdout)
        self.assertEqual(res_reset["overrides"], {})
        self.assertEqual(res_reset["effective_policy"]["min_churn_90d"], 0)

        txt_reset = run_mallet(
            "ambition", "set", "--reset-overrides", "--repo", str(self.repo), "--state-dir", str(self.state)
        ).stdout
        self.assertIn("Mallet Ambition Policy", txt_reset)

    def test_path_policies_explain_and_rm_path(self) -> None:
        # Configure conservative hardening on packages/billing/** and moonshot speed on packages/search/**
        sp_bill = json.loads(
            run_mallet(
                "ambition", "set-path", "packages/billing/**",
                "--tier", "conservative",
                "--strategy", "hardening",
                "--max-files-per-pr", "3",
                "--allow-public-api-break", "false",
                *self.common,
            ).stdout
        )
        self.assertTrue(sp_bill["ok"])
        self.assertEqual(sp_bill["effective_policy"]["tier"], "conservative")
        self.assertEqual(sp_bill["effective_policy"]["strategy"], "hardening")
        self.assertEqual(sp_bill["effective_policy"]["max_files_per_pr"], 3)
        self.assertEqual(sp_bill["effective_policy"]["prioritize_lenses"][0], "security")

        run_mallet(
            "ambition", "set-path", "packages/search/**",
            "--tier", "moonshot",
            "--strategy", "speed",
            *self.common,
        )

        # Explain for packages/billing/ledger.ts shows exact path_overlay provenance
        exp_bill = json.loads(
            run_mallet("ambition", "explain", "--path", "packages/billing/ledger.ts", *self.common).stdout
        )
        self.assertEqual(exp_bill["matched_path_policy"], "packages/billing/**")
        self.assertEqual(exp_bill["sources"]["tier"], "path_overlay:packages/billing/**")
        self.assertEqual(exp_bill["sources"]["max_files_per_pr"], "path_overlay:packages/billing/**")

        # next --path packages/billing stays conservative (audit_files, security lens first)
        nxt_bill = json.loads(run_mallet("next", "--path", "packages/billing", *self.common).stdout)
        self.assertEqual(nxt_bill["action"], "audit_files")
        self.assertEqual(nxt_bill["lens"], "security")
        self.assertEqual(nxt_bill["ambition"], "conservative")

        # next --path packages/search activates moonshot speed overlay (run_autocritique, speed strategy)
        nxt_search = json.loads(run_mallet("next", "--path", "packages/search", *self.common).stdout)
        self.assertEqual(nxt_search["action"], "run_autocritique")
        self.assertEqual(nxt_search["ambition"], "moonshot")
        self.assertEqual(nxt_search["strategy"], "speed")
        self.assertEqual(nxt_search["matched_path_policy"], "packages/search/**")

        # rm-path removes overlay cleanly
        rm = json.loads(run_mallet("ambition", "rm-path", "packages/search/**", *self.common).stdout)
        self.assertTrue(rm["removed"])
        exp_after = json.loads(
            run_mallet("ambition", "explain", "--path", "packages/search/rank.ts", *self.common).stdout
        )
        self.assertIsNone(exp_after["matched_path_policy"])

    def test_issue_validator_and_experiment_ledger_enforce_policy(self) -> None:
        # Switch repo to high tier (min_impact=major, min_blast_radius=subsystem, plateau_escalation_after=2)
        run_mallet("ambition", "set", "--tier", "high", *self.common)

        # 1. issue create rejects incremental/file issue automatically (no explicit --min-impact needed!)
        bad_iss = run_mallet(
            "issue", "create",
            "--lens", "bug-audit",
            "--title", "Minor lint fix",
            "--scope", "packages/billing/ledger.ts",
            "--evidence", "Tiny nit",
            "--acceptance", "Clean",
            "--verify-cmd", "echo ok",
            "--impact-tier", "incremental",
            "--blast-radius", "file",
            *self.common,
            check=False,
        )
        self.assertEqual(bad_iss.returncode, 2)
        self.assertIn("ISSUE_TOO_MARGINAL", bad_iss.stdout)

        # 2. issue create rejects major/file issue for narrow blast radius
        narrow_iss = run_mallet(
            "issue", "create",
            "--lens", "bug-audit",
            "--title", "Single file major",
            "--scope", "packages/billing/ledger.ts",
            "--evidence", "Repro",
            "--acceptance", "Pass",
            "--verify-cmd", "echo ok",
            "--impact-tier", "major",
            "--blast-radius", "file",
            *self.common,
            check=False,
        )
        self.assertEqual(narrow_iss.returncode, 2)
        self.assertIn("ISSUE_BLAST_RADIUS_TOO_NARROW", narrow_iss.stdout)

        # 3. experiment init automatically inherits plateau_threshold=2 from high tier!
        exp = json.loads(
            run_mallet(
                "experiment", "init",
                "--run-id", "exp-policy-plateau",
                "--metric", "latency_ms",
                "--direction", "minimize",
                *self.common,
            ).stdout
        )
        self.assertEqual(exp["ledger"]["plateau_threshold"], 2)

    def test_anti_drift_auto_ratchet_forces_autocritique(self) -> None:
        # Standard tier with max_consecutive_incremental=2
        run_mallet("ambition", "set", "--tier", "standard", "--max-consecutive-incremental", "2", *self.common)
        # Before 2 file audits -> normal audit_files
        nxt0 = json.loads(run_mallet("next", *self.common).stdout)
        self.assertEqual(nxt0["action"], "audit_files")

        # Record 2 file-level audits
        run_mallet(
            "record-audit", "--lens", "bug-audit", "--run-id", "r1",
            "--files", "packages/billing/ledger.ts", *self.common,
        )
        run_mallet(
            "record-audit", "--lens", "efficiency", "--run-id", "r2",
            "--files", "packages/search/rank.ts", *self.common,
        )

        # Now anti-drift auto-ratchet triggers run_autocritique even in standard tier!
        nxt1 = json.loads(run_mallet("next", *self.common).stdout)
        self.assertEqual(nxt1["action"], "run_autocritique")
        self.assertTrue(nxt1["details"]["auto_ratchet_triggered"])
        self.assertGreaterEqual(nxt1["details"]["consecutive_file_audits"], 2)


if __name__ == "__main__":
    unittest.main()
