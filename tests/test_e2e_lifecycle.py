"""Full-lifecycle cross-module E2E integration test and packaging entrypoint verification."""

from __future__ import annotations

import contextlib
import importlib
import io
import json
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from mallet_cli import cli


def run_git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def invoke_cli_json(argv: list[str], expected_rc: int = 0) -> dict[str, Any]:
    buf = io.StringIO()
    err = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
        rc = cli.main(argv)
    if rc != expected_rc:
        raise AssertionError(
            f"CLI {argv} exited {rc} (expected {expected_rc})\nSTDOUT: {buf.getvalue()}\nSTDERR: {err.getvalue()}"
        )
    return json.loads(buf.getvalue())


class TestE2ELifecycleAndPackaging(unittest.TestCase):
    def test_pyproject_console_script_entrypoint_is_importable_and_callable(self) -> None:
        pyproject = REPO_ROOT / "pyproject.toml"
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        spec = data["project"]["scripts"]["mallet"]
        mod_name, func_name = spec.split(":", 1)
        mod = importlib.import_module(mod_name)
        entry = getattr(mod, func_name)
        self.assertTrue(callable(entry))

        # Smoke-call --version via entrypoint
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            with self.assertRaises(SystemExit) as cm:
                entry(["--version"])
        self.assertEqual(cm.exception.code, 0)
        self.assertIn("mallet", buf.getvalue())

    def test_full_dual_mode_lifecycle_with_utf8_and_space_files_zero_pollution(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = base / "target_repo"
            state_dir = base / "external_state"
            repo.mkdir()

            run_git(repo, "init", "-q")
            run_git(repo, "config", "user.email", "e2e@example.com")
            run_git(repo, "config", "user.name", "E2E Tester")

            (repo / "src").mkdir()
            (repo / "src" / "café.py").write_text("def price(n): return n * 100\n", encoding="utf-8")
            (repo / "src" / "my module.py").write_text("def greet(): return 'hi'\n", encoding="utf-8")
            (repo / "src" / "obsolete.py").write_text("OLD = True\n", encoding="utf-8")
            run_git(repo, "add", ".")
            run_git(repo, "commit", "-q", "-m", "initial commit")

            common = ["--repo", str(repo), "--state-dir", str(state_dir), "--format", "json"]

            # 1. init -> doctor
            init_res = invoke_cli_json(["init", *common])
            self.assertTrue(init_res["config_created"])
            doc_res = invoke_cli_json(["doctor", *common])
            self.assertTrue(doc_res["ok"])

            # 2. issue create -> next --mode hybrid picks claim_issue
            iss_res = invoke_cli_json(
                [
                    "issue", "create",
                    "--lens", "bug-audit",
                    "--title", "Fix negative quantity in café pricing",
                    "--scope", "src/café.py",
                    "--evidence", "price(-1) returns -100",
                    "--acceptance", "Raise ValueError on negative n",
                    "--verify-cmd", "python3 -c 'assert True'",
                    "--priority", "P0",
                    "--repo", str(repo),
                    "--state-dir", str(state_dir),
                    "--format", "json",
                ]
            )
            self.assertTrue(iss_res["ok"])
            issue_path = iss_res["path"]

            next_claim = invoke_cli_json(["next", "--mode", "hybrid", "--lenses", "bug-audit,security", *common])
            self.assertEqual(next_claim["action"], "claim_issue")
            self.assertIn(issue_path, next_claim["targets"])

            # 3. issue claim -> record-audit (across 2 runs for compaction test) -> issue release --pr-url
            claim_res = invoke_cli_json(["issue", "claim", issue_path, "--worker", "e2e-worker", *common])
            self.assertTrue(claim_res["ok"])

            invoke_cli_json(
                [
                    "record-audit", "--lens", "bug-audit", "--files", "src/café.py", "src/obsolete.py",
                    "--run-id", "e2e-run-1", *common,
                ]
            )
            invoke_cli_json(
                [
                    "record-audit", "--lens", "bug-audit", "--files", "src/my module.py",
                    "--run-id", "e2e-run-2", *common,
                ]
            )

            rel_res = invoke_cli_json(
                [
                    "issue", "release", issue_path, "--worker", "e2e-worker",
                    "--pr-url", "https://github.com/org/repo/pull/101", *common,
                ]
            )
            self.assertTrue(rel_res["ok"])

            # 4. bug-audit is now 100% covered & issue is pr_linked -> next --lenses rotates to security!
            next_rot = invoke_cli_json(["next", "--mode", "hybrid", "--lenses", "bug-audit,security", *common])
            self.assertEqual(next_rot["action"], "audit_files")
            self.assertEqual(next_rot["lens"], "security")
            self.assertEqual(next_rot["details"]["checked_lenses"], ["bug-audit", "security"])

            # 5. Delete src/obsolete.py in HEAD, then audit-compact --prune-deleted
            run_git(repo, "rm", "-q", "src/obsolete.py")
            run_git(repo, "commit", "-q", "-m", "remove obsolete.py")
            comp_res = invoke_cli_json(["audit-compact", "--lens", "bug-audit", "--prune-deleted", *common])
            self.assertTrue(comp_res["compacted"])
            self.assertEqual(comp_res["pruned_deleted_count"], 1)
            self.assertEqual(comp_res["files_count"], 2)

            # 6. status reflects 100% live bug-audit coverage and 0 open issues (since pr_linked excluded)
            st_res = invoke_cli_json(["status", *common])
            self.assertEqual(st_res["audits"]["by_lens"]["bug-audit"]["coverage_pct"], 100.0)
            self.assertEqual(st_res["audits"]["by_lens"]["bug-audit"]["up_to_date_files"], 2)
            self.assertEqual(st_res["issues"]["open_count"], 0)

            # 7. Zero-pollution invariant: target repo working tree is completely clean
            self.assertEqual(run_git(repo, "status", "--porcelain"), "")


if __name__ == "__main__":
    unittest.main()
