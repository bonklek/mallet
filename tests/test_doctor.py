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

    def test_doctor_nested_uninitialized_state_dir_and_tampered_lock_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.com"], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.name", "T"], check=True)
            (repo / "verifier.sh").write_text("#!/bin/sh\necho 1\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "verifier.sh"], check=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)

            # 1. Nested non-existent state_dir passes ancestor writability check
            deep_state = Path(tmp) / "nonexistent" / "deep" / "state"
            res = run_mallet("doctor", "--repo", str(repo), "--state-dir", str(deep_state), "--format", "json")
            data = json.loads(res.stdout)
            self.assertTrue(data["ok"])
            self.assertTrue({c["name"]: c["ok"] for c in data["checks"]}["state_dir_writable"])

            # 2. Active tampered lockfile causes doctor to fail (ok=False, exit 1)
            run_mallet("init", "--repo", str(repo), "--state-dir", str(deep_state))
            run_mallet(
                "verify-lock", "create", "--run-id", "doc-lk-1", "verifier.sh",
                "--repo", str(repo), "--state-dir", str(deep_state),
            )
            (repo / "verifier.sh").write_text("#!/bin/sh\necho 999\n", encoding="utf-8")

            tampered = run_mallet(
                "doctor", "--repo", str(repo), "--state-dir", str(deep_state), "--format", "json", check=False
            )
            self.assertEqual(tampered.returncode, 1)
            tdata = json.loads(tampered.stdout)
            self.assertFalse(tdata["ok"])
            self.assertFalse({c["name"]: c["ok"] for c in tdata["checks"]}["active_locks"])
            self.assertEqual(len(tdata["broken_locks"]), 1)

    def test_doctor_flags_invalid_config_types_and_corrupt_state_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.com"], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.name", "T"], check=True)
            (repo / "a.py").write_text("x = 1\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "a.py"], check=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)
            run_mallet("init", "--repo", str(repo))

            # 1. Invalid config field types (string max_open_issues, non-list lenses)
            cfg_path = repo / ".mallet" / "config.json"
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            cfg["max_open_issues"] = "fifteen"
            cfg["lenses"] = "bug-audit"
            cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")

            bad_cfg = run_mallet("doctor", "--repo", str(repo), "--format", "json", check=False)
            self.assertEqual(bad_cfg.returncode, 1)
            cdata = json.loads(bad_cfg.stdout)
            self.assertFalse(cdata["ok"])
            self.assertFalse({c["name"]: c["ok"] for c in cdata["checks"]}["config_json"])

            # 2. Restore valid config, then add a corrupt JSON file in audits/
            cfg["max_open_issues"] = 15
            cfg["lenses"] = ["bug-audit"]
            cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
            (repo / ".mallet" / "audits" / "broken.json").write_text("{truncated", encoding="utf-8")

            bad_state = run_mallet("doctor", "--repo", str(repo), "--format", "json", check=False)
            self.assertEqual(bad_state.returncode, 1)
            sdata = json.loads(bad_state.stdout)
            self.assertFalse(sdata["ok"])
            self.assertFalse({c["name"]: c["ok"] for c in sdata["checks"]}["state_json_integrity"])
            self.assertEqual(len(sdata["corrupt_state_files"]), 1)

    def test_doctor_nonexistent_repo_reports_git_cli_ok_and_git_repo_failed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing_repo = Path(tmp) / "does_not_exist"
            proc = run_mallet("doctor", "--repo", str(missing_repo), "--format", "json", check=False)
            data = json.loads(proc.stdout)
            checks = {c["name"]: c["ok"] for c in data["checks"]}
            self.assertTrue(checks["git_cli"], "git_cli must not fail just because --repo does not exist")
            self.assertFalse(checks["git_repo"])


if __name__ == "__main__":
    unittest.main()
