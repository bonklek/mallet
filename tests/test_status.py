"""Tests for `mallet status` cross-lens dashboard and PEP 621 `pyproject.toml` packaging."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import tomllib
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


class TestStatusAndPackaging(unittest.TestCase):
    def test_pyproject_toml_parses_with_tomllib(self) -> None:
        pyproject = REPO_ROOT / "pyproject.toml"
        self.assertTrue(pyproject.is_file())
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        self.assertEqual(data["project"]["name"], "mallet-cli")
        self.assertEqual(data["project"]["dependencies"], [])
        self.assertEqual(data["project"]["scripts"]["mallet"], "mallet_cli.cli:main")

    def test_status_reports_audits_research_locks_and_issues(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.com"], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.name", "T"], check=True)
            (repo / "app.py").write_text("print('ok')\n", encoding="utf-8")
            (repo / "verify.sh").write_text("#!/bin/sh\necho 1\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)

            run_mallet("init", "--repo", str(repo))
            run_mallet("record-audit", "--lens", "bug-audit", "--files", "app.py", "verify.sh", "--run-id", "st-1", "--repo", str(repo))
            run_mallet(
                "research", "add", "--id", "perf/sample", "--title", "Sample perf note",
                "--evidence", "Measured 2x win", "--dead-end", "Bad idea", "--reason", "Regressed",
                "--repo", str(repo),
            )
            run_mallet("verify-lock", "create", "--run-id", "lk-1", "verify.sh", "--repo", str(repo))
            run_mallet("experiment", "init", "--run-id", "exp-1", "--metric", "rps", "--direction", "maximize", "--repo", str(repo))

            st = json.loads(run_mallet("status", "--repo", str(repo), "--format", "json").stdout)
            self.assertTrue(st["initialized"])
            self.assertEqual(st["audits"]["total_runs"], 1)
            self.assertEqual(st["audits"]["total_tracked_files"], 2)
            self.assertEqual(st["audits"]["unique_covered_files"], 2)
            self.assertEqual(st["audits"]["by_lens"]["bug-audit"]["up_to_date_files"], 2)
            self.assertEqual(st["audits"]["by_lens"]["bug-audit"]["coverage_pct"], 100.0)
            self.assertEqual(st["research"]["entries"], 1)
            self.assertEqual(st["research"]["evidence_items"], 1)
            self.assertEqual(st["research"]["dead_ends_active"], 1)
            self.assertEqual(st["locks"]["active_count"], 1)
            self.assertEqual(st["experiments"]["active_count"], 1)
            self.assertEqual(st["issues"]["budget_status"], "OK")

            # Editing an audited file immediately reduces live up_to_date_files and coverage_pct
            (repo / "app.py").write_text("print('modified')\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "app.py"], check=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "edit app"], check=True)

            st2 = json.loads(run_mallet("status", "--repo", str(repo), "--format", "json").stdout)
            self.assertEqual(st2["audits"]["by_lens"]["bug-audit"]["up_to_date_files"], 1)
            self.assertEqual(st2["audits"]["by_lens"]["bug-audit"]["stale_or_deleted_files"], 1)
            self.assertEqual(st2["audits"]["by_lens"]["bug-audit"]["coverage_pct"], 50.0)

            # status --forge-json reflects live forge open issue count
            forge_file = repo / "forge.json"
            forge_file.write_text(json.dumps([{"number": i} for i in range(16)]), encoding="utf-8")
            st3 = json.loads(
                run_mallet("status", "--forge-json", str(forge_file), "--repo", str(repo), "--format", "json").stdout
            )
            self.assertEqual(st3["issues"]["open_count"], 16)
            self.assertEqual(st3["issues"]["budget_status"], "ISSUE_CAP_REACHED")


if __name__ == "__main__":
    unittest.main()
