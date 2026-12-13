"""Regression tests for per-flow / partial-file audit coverage (`--flow FLOW_ID`)."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
MALLET_CLI = TOOLS_DIR / "mallet.py"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from mallet_cli.git_audit import (  # noqa: E402
    collect_audit_status,
    init_repo,
    record_audit,
    record_audit_manifest,
    scan_repo,
    scan_uncovered_files,
)


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True)


def _run_mallet(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(MALLET_CLI), *args],
        check=True,
        capture_output=True,
        text=True,
    )


class TestPartialFlowAudit(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="mallet-flow-audit-")
        base = Path(self._tmp.name)
        self.repo = base / "repo"
        self.state = base / "state"
        self.repo.mkdir()
        _git(self.repo, "init")
        _git(self.repo, "config", "user.email", "test@example.com")
        _git(self.repo, "config", "user.name", "Test User")
        (self.repo / "app.ts").write_text("export function run() { return 1; }\n", encoding="utf-8")
        _git(self.repo, "add", ".")
        _git(self.repo, "commit", "-m", "initial commit")
        init_repo(self.repo, state_dir=self.state)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_flow_audit_covers_matching_flow_only_and_not_other_flow_or_whole_file(self) -> None:
        self.assertIs(record_audit_manifest, record_audit)
        self.assertIs(scan_uncovered_files, scan_repo)

        rec = _run_mallet(
            "record-audit",
            "--lens",
            "efficiency",
            "--flow",
            "search",
            "--files",
            "app.ts",
            "--repo",
            str(self.repo),
            "--state-dir",
            str(self.state),
            "--format",
            "json",
        )
        rec_data = json.loads(rec.stdout)
        self.assertEqual(rec_data["flow"], "search")
        self.assertEqual(rec_data["scope_type"], "flow")
        manifest = json.loads(Path(rec_data["manifest_abs"]).read_text(encoding="utf-8"))
        self.assertEqual(manifest["flow"], "search")
        self.assertEqual(manifest["scope_type"], "flow")

        # 1. Scanning for `--flow search` -> app.ts IS covered (0 actionable)
        scan_search = json.loads(
            _run_mallet(
                "scan",
                "--lens",
                "efficiency",
                "--flow",
                "search",
                "--repo",
                str(self.repo),
                "--state-dir",
                str(self.state),
                "--format",
                "json",
            ).stdout
        )
        self.assertEqual(scan_search["flow"], "search")
        self.assertEqual(scan_search["summary"]["up_to_date"], 1)
        self.assertEqual(scan_search["summary"]["actionable"], 0)

        # 2. Scanning for `--flow navigation` -> app.ts is STILL UNCOVERED
        scan_nav = json.loads(
            _run_mallet(
                "scan",
                "--lens",
                "efficiency",
                "--flow",
                "navigation",
                "--repo",
                str(self.repo),
                "--state-dir",
                str(self.state),
                "--format",
                "json",
            ).stdout
        )
        self.assertEqual(scan_nav["summary"]["up_to_date"], 0)
        self.assertEqual([f["path"] for f in scan_nav["files"]], ["app.ts"])

        # 3. Whole-file scan (flow=None) -> app.ts is STILL UNCOVERED
        scan_whole = scan_repo(self.repo, lens="efficiency", state_dir=self.state, flow=None)
        self.assertEqual(scan_whole["summary"]["up_to_date"], 0)
        self.assertEqual([f["path"] for f in scan_whole["files"]], ["app.ts"])

        # 4. Status CLI with --flow navigation vs --flow search
        st_nav = json.loads(
            _run_mallet(
                "status",
                "--flow",
                "navigation",
                "--repo",
                str(self.repo),
                "--state-dir",
                str(self.state),
                "--format",
                "json",
            ).stdout
        )
        self.assertEqual(st_nav["flow"], "navigation")
        self.assertEqual(st_nav["audits"]["by_lens"]["efficiency"]["up_to_date_files"], 0)

        st_search = collect_audit_status(
            self.repo, lens="efficiency", flow="search", state_dir=self.state
        )
        self.assertEqual(st_search["up_to_date_files"], ["app.ts"])

    def test_whole_file_audit_covers_whole_file_and_all_flows(self) -> None:
        rec = record_audit(
            repo=self.repo,
            lens="efficiency",
            files=["app.ts"],
            state_dir=self.state,
            flow=None,
        )
        self.assertIsNone(rec["flow"])
        self.assertEqual(rec["scope_type"], "file")
        manifest = json.loads(Path(rec["manifest_abs"]).read_text(encoding="utf-8"))
        self.assertNotIn("flow", manifest)

        for target_flow in (None, "search", "navigation"):
            sc = scan_repo(self.repo, lens="efficiency", state_dir=self.state, flow=target_flow)
            self.assertEqual(sc["summary"]["up_to_date"], 1, f"Expected covered for flow={target_flow}")
            self.assertEqual(sc["summary"]["actionable"], 0)


if __name__ == "__main__":
    unittest.main()
