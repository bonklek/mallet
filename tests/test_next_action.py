"""Tests for deterministic `mallet next` action router."""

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


class TestNextActionRouter(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name)
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.email", "t@example.com"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.name", "T"], check=True)
        (self.repo / "src").mkdir()
        (self.repo / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")
        (self.repo / "src" / "b.py").write_text("y = 2\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "."], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", "init"], check=True)
        run_mallet("init", "--repo", str(self.repo))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_next_routes_scan_issue_cap_and_stale_dead_ends(self) -> None:
        # 1. Default scan route returns audit_files with targets
        n1 = json.loads(
            run_mallet("next", "--lens", "bug-audit", "--repo", str(self.repo), "--format", "json").stdout
        )
        self.assertEqual(n1["action"], "audit_files")
        self.assertEqual(n1["lens"], "bug-audit")
        self.assertIn("src/a.py", n1["targets"])

        # 2. Issue cap reached in issue-only mode returns issue_cap_reached
        forge_file = self.repo / "forge.json"
        forge_file.write_text(json.dumps([{"number": i} for i in range(20)]), encoding="utf-8")
        n_cap = json.loads(
            run_mallet(
                "next", "--lens", "bug-audit", "--mode", "issue-only",
                "--forge-json", str(forge_file), "--repo", str(self.repo), "--format", "json",
            ).stdout
        )
        self.assertEqual(n_cap["action"], "issue_cap_reached")

        # 3. Stale dead_end takes priority and routes to revisit_dead_ends
        run_mallet(
            "research", "add", "--id", "perf/cache-test", "--title", "Cache test",
            "--dead-end", "Static dict", "--reason", "OOM", "--watch-files", "src/a.py",
            "--repo", str(self.repo),
        )
        (self.repo / "src" / "a.py").write_text("x = 2\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "src/a.py"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", "edit a"], check=True)

        n_stale = json.loads(
            run_mallet("next", "--lens", "bug-audit", "--repo", str(self.repo), "--format", "json").stdout
        )
        self.assertEqual(n_stale["action"], "revisit_dead_ends")
        self.assertIn("update-dead-end", n_stale["recommended_command"])


if __name__ == "__main__":
    unittest.main()
