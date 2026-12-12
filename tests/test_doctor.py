"""Tests for `mallet doctor` pre-flight environment readiness checks."""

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


class TestDoctor(unittest.TestCase):
    def test_doctor_reports_structured_readiness_checks_and_detects_bad_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.com"], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.name", "T"], check=True)
            (repo / "a.py").write_text("x = 1\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "a.py"], check=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)

            run_mallet("init", "--repo", str(repo))
            res = run_mallet("doctor", "--repo", str(repo), "--format", "json")
            data = json.loads(res.stdout)
            self.assertTrue(data["ok"])
            check_names = {c["name"]: c["ok"] for c in data["checks"]}
            self.assertTrue(check_names["python_version"])
            self.assertTrue(check_names["git_cli"])
            self.assertTrue(check_names["git_repo"])
            self.assertTrue(check_names["state_dir_writable"])
            self.assertTrue(check_names["config_json"])
            self.assertIn("gh", data["toolchains"])

            # Corrupt config.json -> doctor reports ok=False and exits 1
            (repo / ".mallet" / "config.json").write_text("{not valid json", encoding="utf-8")
            bad = run_mallet("doctor", "--repo", str(repo), "--format", "json", check=False)
            self.assertEqual(bad.returncode, 1)
            bad_data = json.loads(bad.stdout)
            self.assertFalse(bad_data["ok"])
            bad_checks = {c["name"]: c["ok"] for c in bad_data["checks"]}
            self.assertFalse(bad_checks["config_json"])


if __name__ == "__main__":
    unittest.main()
