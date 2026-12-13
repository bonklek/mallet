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

    def test_status_unborn_head_and_corrupt_manifests_and_locks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "unborn"
            state = Path(tmp) / "state"
            repo.mkdir()
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            (repo / "draft.py").write_text("x = 1\n", encoding="utf-8")

            run_mallet("init", "--repo", str(repo), "--state-dir", str(state))

            # Unborn HEAD (0 commits) succeeds under both --snapshot head and --snapshot worktree
            st_head = json.loads(
                run_mallet("status", "--repo", str(repo), "--state-dir", str(state), "--snapshot", "head", "--format", "json").stdout
            )
            self.assertEqual(st_head["audits"]["total_tracked_files"], 0)
            self.assertEqual(st_head["audits"]["total_runs"], 0)

            st_wt = json.loads(
                run_mallet("status", "--repo", str(repo), "--state-dir", str(state), "--snapshot", "worktree", "--format", "json").stdout
            )
            self.assertEqual(st_wt["audits"]["total_tracked_files"], 1)

            # Corrupt/non-JSON/non-dict/non-UTF-8 files in audits/ and locks/ must not crash or pollute by_lens
            audits_dir = state / "audits"
            (audits_dir / "broken.json").write_text("{not valid json", encoding="utf-8")
            (audits_dir / "list.json").write_text("[1, 2, 3]", encoding="utf-8")
            (audits_dir / "binary.json").write_bytes(b"\xff\xfe\x00\x01")
            (audits_dir / "non_manifest.json").write_text(json.dumps({"oops": True}), encoding="utf-8")

            locks_dir = state / "locks"
            (locks_dir / "list_lock.json").write_text("[]", encoding="utf-8")
            (locks_dir / "bin_lock.json").write_bytes(b"\xff\xfe")

            st_corrupt = json.loads(
                run_mallet("status", "--repo", str(repo), "--state-dir", str(state), "--snapshot", "worktree", "--format", "json").stdout
            )
            self.assertEqual(st_corrupt["audits"]["total_runs"], 0)
            self.assertEqual(st_corrupt["audits"]["by_lens"], {})
            self.assertEqual(st_corrupt["locks"]["active_count"], 2)

    def test_status_matches_scan_on_contract_dependency_invalidation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "mono"
            state = Path(tmp) / "state"
            repo.mkdir()
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.com"], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.name", "T"], check=True)
            (repo / "packages" / "shared").mkdir(parents=True)
            (repo / "packages" / "web").mkdir(parents=True)
            (repo / "packages" / "shared" / "types.ts").write_text("export type Id = string;\n", encoding="utf-8")
            (repo / "packages" / "web" / "app.ts").write_text("export const x = 1;\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)

            common = ["--repo", str(repo), "--state-dir", str(state)]
            run_mallet("init", *common)
            cfg_path = state / "config.json"
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            cfg["contract_dependencies"] = [
                {
                    "name": "shared-types",
                    "contracts": ["packages/shared/types.ts"],
                    "dependents": ["packages/web/**"],
                    "lenses": ["bug-audit"],
                }
            ]
            cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")

            run_mallet(
                "record-audit", "--lens", "bug-audit",
                "--files", "packages/shared/types.ts", "packages/web/app.ts",
                "--run-id", "c-1", *common,
            )

            # Mutate shared contract only -> web/app.ts becomes stale_dependency!
            (repo / "packages" / "shared" / "types.ts").write_text("export type Id = number;\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "packages/shared/types.ts"], check=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "update contract"], check=True)

            scan = json.loads(run_mallet("scan", "--lens", "bug-audit", "--include-up-to-date", "--format", "json", *common).stdout)
            st = json.loads(run_mallet("status", "--format", "json", *common).stdout)
            lens_st = st["audits"]["by_lens"]["bug-audit"]

            self.assertEqual(scan["summary"]["up_to_date"], 0)
            self.assertEqual(scan["summary"]["stale_dependency"], 1)
            self.assertEqual(lens_st["up_to_date_files"], 0)
            self.assertEqual(lens_st["stale_dependency_files"], 1)
            self.assertEqual(lens_st["coverage_pct"], 0.0)


if __name__ == "__main__":
    unittest.main()
