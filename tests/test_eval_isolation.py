"""Regression tests for split-aware context isolation (--exclude-split / exclude_paths)."""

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

from mallet_cli.git_audit import init_repo, scan_repo, scan_uncovered_files
from mallet_cli.next_action import compute_next_action
from mallet_cli.repo_graph import build_repo_graph, pack_context, pack_graph_context


def _git(repo: Path, *args: str) -> None:
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr}")


def _make_repo(tmp: Path) -> tuple[Path, Path]:
    repo = tmp / "repo"
    state_dir = tmp / "state"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "eval@example.com")
    _git(repo, "config", "user.name", "Eval Test")
    (repo / "src").mkdir()
    (repo / "src" / "secret_heldout.py").write_text(
        "def heldout_oracle(x):\n    return x * 42\n",
        encoding="utf-8",
    )
    (repo / "src" / "dev_target.py").write_text(
        "from src.secret_heldout import heldout_oracle\n\ndef solve(x):\n    return heldout_oracle(x)\n",
        encoding="utf-8",
    )
    (repo / "src" / "dev_helper.py").write_text(
        "from src.dev_target import solve\n\ndef run():\n    return solve(2)\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial commit")
    init_repo(repo=repo, state_dir=state_dir)
    return repo, state_dir


def _write_split_file(state_dir: Path, split_id: str, test_paths: list[str], dev_paths: list[str]) -> None:
    splits_dir = state_dir / "evals" / "splits"
    splits_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": 1,
        "split_id": split_id,
        "repo": ".",
        "seed": 42,
        "splits": {
            "dev": dev_paths,
            "val": [],
            "test": test_paths,
        },
    }
    (splits_dir / f"{split_id}.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")


class TestEvalSplitIsolation(unittest.TestCase):
    def test_exclude_paths_isolates_scan_graph_context_and_next(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo, state_dir = _make_repo(Path(td))
            heldout = {"src/secret_heldout.py"}

            # 1. scan_repo / scan_uncovered_files excludes held-out paths
            self.assertIs(scan_uncovered_files, scan_repo)
            scan = scan_repo(
                repo=repo,
                lens="bug-audit",
                state_dir=state_dir,
                exclude_paths=heldout,
            )
            scanned_paths = [f["path"] for f in scan["files"]]
            self.assertNotIn("src/secret_heldout.py", scanned_paths)
            self.assertIn("src/dev_target.py", scanned_paths)
            self.assertEqual(scan["excluded_heldout_count"], 1)
            self.assertEqual(scan["summary"]["excluded_heldout_count"], 1)

            # 2. pack_graph_context / pack_context excludes held-out neighbors and blocks held-out target
            self.assertIs(pack_context, pack_graph_context)
            build_repo_graph(repo=repo, state_dir=state_dir)
            ctx = pack_graph_context(
                repo=repo,
                target="src/dev_target.py",
                budget_lines=100,
                state_dir=state_dir,
                exclude_paths=heldout,
            )
            slice_paths = [s["path"] for s in ctx["slices"]]
            self.assertNotIn("src/secret_heldout.py", slice_paths)
            self.assertIn("src/dev_target.py", slice_paths)
            self.assertEqual(ctx["excluded_heldout_count"], 1)

            with self.assertRaises(ValueError):
                pack_graph_context(
                    repo=repo,
                    target="src/secret_heldout.py",
                    state_dir=state_dir,
                    exclude_paths=heldout,
                )

            # 3. compute_next_action excludes held-out paths from targets
            nxt = compute_next_action(
                lens="bug-audit",
                ambition="standard",
                repo=repo,
                state_dir=state_dir,
                exclude_paths=heldout,
            )
            self.assertEqual(nxt["action"], "audit_files")
            self.assertNotIn("src/secret_heldout.py", nxt["targets"])
            self.assertEqual(nxt["excluded_heldout_count"], 1)

    def test_cli_exclude_split_end_to_end_scan_and_next(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo, state_dir = _make_repo(Path(td))
            _write_split_file(
                state_dir,
                "eval-s1",
                test_paths=["src/secret_heldout.py"],
                dev_paths=["src/dev_target.py", "src/dev_helper.py"],
            )

            # Live CLI: mallet scan --exclude-split eval-s1:test
            scan_proc = subprocess.run(
                [
                    sys.executable,
                    str(MALLET_CLI),
                    "scan",
                    "--lens",
                    "bug-audit",
                    "--exclude-split",
                    "eval-s1:test",
                    "--repo",
                    str(repo),
                    "--state-dir",
                    str(state_dir),
                    "--format",
                    "json",
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            scan_data = json.loads(scan_proc.stdout)
            self.assertNotIn("src/secret_heldout.py", [f["path"] for f in scan_data["files"]])
            self.assertEqual(scan_data["excluded_heldout_count"], 1)

            # Live CLI: mallet next --exclude-split eval-s1:test
            next_proc = subprocess.run(
                [
                    sys.executable,
                    str(MALLET_CLI),
                    "next",
                    "--lens",
                    "bug-audit",
                    "--ambition",
                    "standard",
                    "--exclude-split",
                    "eval-s1:test",
                    "--repo",
                    str(repo),
                    "--state-dir",
                    str(state_dir),
                    "--format",
                    "json",
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            next_data = json.loads(next_proc.stdout)
            self.assertEqual(next_data["action"], "audit_files")
            self.assertNotIn("src/secret_heldout.py", next_data["targets"])
            self.assertEqual(next_data["excluded_heldout_count"], 1)


if __name__ == "__main__":
    unittest.main()
