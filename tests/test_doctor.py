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

    def test_doctor_control_plane_v2_checks_and_codeowners(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.com"], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.name", "T"], check=True)
            (repo / "src").mkdir()
            (repo / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)
            run_mallet("init", "--repo", str(repo))

            # 1. Valid defaults without CODEOWNERS -> all 3 new checks PASS
            base = json.loads(run_mallet("doctor", "--repo", str(repo), "--format", "json").stdout)
            self.assertTrue(base["ok"])
            by_name = {c["name"]: c for c in base["checks"]}
            self.assertTrue(by_name["ambition_policy"]["ok"])
            self.assertIn("tier=standard", by_name["ambition_policy"]["detail"])
            self.assertTrue(by_name["contract_dependencies"]["ok"])
            self.assertEqual(by_name["contract_dependencies"]["detail"], "not configured")
            self.assertTrue(by_name["codeowners"]["ok"])
            self.assertEqual(by_name["codeowners"]["detail"], "not configured")

            # 2. Valid Control Plane v2 config + .github/CODEOWNERS -> PASS with counts/details
            (repo / ".github").mkdir()
            (repo / ".github" / "CODEOWNERS").write_text(
                "* @org/core\nsrc/ @org/app-team\n",
                encoding="utf-8",
            )
            cfg_path = repo / ".mallet" / "config.json"
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            cfg["default_ambition"] = "high"
            cfg["ambition_policy"] = {"strategy": "hardening"}
            cfg["path_policies"] = {"src/**": {"tier": "moonshot", "strategy": "speed"}}
            cfg["contract_dependencies"] = [
                {
                    "name": "shared-types",
                    "contracts": ["packages/shared/types.ts"],
                    "dependents": ["packages/web/**"],
                    "lenses": ["bug-audit", "compat-audit"],
                }
            ]
            cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")

            ok_v2 = json.loads(run_mallet("doctor", "--repo", str(repo), "--format", "json").stdout)
            self.assertTrue(ok_v2["ok"], ok_v2)
            v2_by_name = {c["name"]: c for c in ok_v2["checks"]}
            self.assertTrue(v2_by_name["ambition_policy"]["ok"])
            self.assertIn("tier=high", v2_by_name["ambition_policy"]["detail"])
            self.assertIn("strategy=hardening", v2_by_name["ambition_policy"]["detail"])
            self.assertIn("path_policies=1", v2_by_name["ambition_policy"]["detail"])
            self.assertTrue(v2_by_name["contract_dependencies"]["ok"])
            self.assertIn("1 contract dependency rule(s) valid", v2_by_name["contract_dependencies"]["detail"])
            self.assertTrue(v2_by_name["codeowners"]["ok"])
            self.assertEqual(v2_by_name["codeowners"]["detail"], ".github/CODEOWNERS (2 rule(s))")

            # 3. Malformed ambition_policy (invalid tier/strategy) + malformed contract_dependencies -> FAIL
            cfg["default_ambition"] = "ultra-invalid"
            cfg["ambition_policy"] = {"strategy": "warp-speed"}
            cfg["contract_dependencies"] = [{"name": "broken", "contracts": [], "dependents": "not-a-list"}]
            cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")

            bad_v2 = run_mallet("doctor", "--repo", str(repo), "--format", "json", check=False)
            self.assertEqual(bad_v2.returncode, 1)
            bad_data = json.loads(bad_v2.stdout)
            self.assertFalse(bad_data["ok"])
            bad_by_name = {c["name"]: c for c in bad_data["checks"]}
            self.assertFalse(bad_by_name["ambition_policy"]["ok"])
            self.assertFalse(bad_by_name["contract_dependencies"]["ok"])

    def test_doctor_strict_locks_and_require_lock_enforcement(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            state = Path(tmp) / "state"
            repo.mkdir()
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.com"], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.name", "T"], check=True)
            (repo / "eval.py").write_text("print(1)\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "eval.py"], check=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)
            run_mallet("init", "--repo", str(repo), "--state-dir", str(state))

            # 1. --strict-locks fails when 0 lockfiles exist
            strict_empty = run_mallet(
                "doctor", "--strict-locks", "--repo", str(repo), "--state-dir", str(state),
                "--format", "json", check=False,
            )
            self.assertEqual(strict_empty.returncode, 1)
            d_empty = json.loads(strict_empty.stdout)
            self.assertFalse(d_empty["ok"])
            empty_lock_check = {c["name"]: c for c in d_empty["checks"]}["active_locks"]
            self.assertFalse(empty_lock_check["ok"])
            self.assertIn("strict", empty_lock_check["detail"].lower())

            # 2. --require-lock fails when named lock is missing
            req_missing = run_mallet(
                "doctor", "--require-lock", "eval-main", "--repo", str(repo), "--state-dir", str(state),
                "--format", "json", check=False,
            )
            self.assertEqual(req_missing.returncode, 1)
            d_miss = json.loads(req_missing.stdout)
            self.assertFalse(d_miss["ok"])
            self.assertEqual(d_miss["missing_locks"], ["eval-main"])
            miss_check = {c["name"]: c for c in d_miss["checks"]}["active_locks"]
            self.assertFalse(miss_check["ok"])
            self.assertIn("eval-main", miss_check["detail"])

            # 3. Create valid lock -> --strict-locks --require-lock eval-main passes
            run_mallet(
                "verify-lock", "create", "--run-id", "eval-main", "eval.py",
                "--repo", str(repo), "--state-dir", str(state),
            )
            ok_proc = run_mallet(
                "doctor", "--strict-locks", "--require-lock", "eval-main",
                "--repo", str(repo), "--state-dir", str(state), "--format", "json",
            )
            d_ok = json.loads(ok_proc.stdout)
            self.assertTrue(d_ok["ok"])
            self.assertEqual(d_ok["active_locks"], 1)
            self.assertEqual(d_ok["missing_locks"], [])
            self.assertTrue({c["name"]: c for c in d_ok["checks"]}["active_locks"]["ok"])

            # 4. Repeatable --require-lock with one missing lock fails
            rep_miss = run_mallet(
                "doctor", "--strict-locks", "--require-lock", "eval-main", "--require-lock", "missing-extra",
                "--repo", str(repo), "--state-dir", str(state), "--format", "json", check=False,
            )
            self.assertEqual(rep_miss.returncode, 1)
            d_rep = json.loads(rep_miss.stdout)
            self.assertFalse(d_rep["ok"])
            self.assertEqual(d_rep["missing_locks"], ["missing-extra"])

            # 5. Tampering with locked file causes --strict-locks --require-lock eval-main to fail
            (repo / "eval.py").write_text("print(999)\n", encoding="utf-8")
            tampered = run_mallet(
                "doctor", "--strict-locks", "--require-lock", "eval-main",
                "--repo", str(repo), "--state-dir", str(state), "--format", "json", check=False,
            )
            self.assertEqual(tampered.returncode, 1)
            d_tamp = json.loads(tampered.stdout)
            self.assertFalse(d_tamp["ok"])
            self.assertEqual(len(d_tamp["broken_locks"]), 1)
            self.assertFalse({c["name"]: c for c in d_tamp["checks"]}["active_locks"]["ok"])

    def test_doctor_playbooks_check_valid_and_corrupt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            state = Path(tmp) / "state"
            repo.mkdir()
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.com"], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.name", "T"], check=True)
            (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "app.py"], check=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)
            run_mallet("init", "--repo", str(repo), "--state-dir", str(state))

            # 1. Empty playbooks -> passes with 0 playbook(s)
            d0 = json.loads(
                run_mallet("doctor", "--repo", str(repo), "--state-dir", str(state), "--format", "json").stdout
            )
            self.assertTrue(d0["ok"])
            pb0 = {c["name"]: c for c in d0["checks"]}["playbooks"]
            self.assertTrue(pb0["ok"])
            self.assertEqual(pb0["detail"], "0 playbook(s)")

            # 2. Valid active + retired playbooks -> passes with counts
            pb_dir = state / "playbooks"
            pb_dir.mkdir(parents=True, exist_ok=True)
            (pb_dir / "check-a.json").write_text(
                json.dumps({"playbook_id": "check-a", "command": "python3 -V", "status": "active"}),
                encoding="utf-8",
            )
            (pb_dir / "old-b.json").write_text(
                json.dumps({"playbook_id": "old-b", "command": "echo old", "status": "retired"}),
                encoding="utf-8",
            )
            d1 = json.loads(
                run_mallet("doctor", "--repo", str(repo), "--state-dir", str(state), "--format", "json").stdout
            )
            self.assertTrue(d1["ok"], d1)
            pb1 = {c["name"]: c for c in d1["checks"]}["playbooks"]
            self.assertTrue(pb1["ok"])
            self.assertIn("1 active, 1 retired playbook(s)", pb1["detail"])

            # 3. Missing required field (`command`) -> fails doctor cleanly
            (pb_dir / "missing-cmd.json").write_text(
                json.dumps({"playbook_id": "missing-cmd", "status": "active"}),
                encoding="utf-8",
            )
            bad_missing = run_mallet(
                "doctor", "--repo", str(repo), "--state-dir", str(state), "--format", "json", check=False
            )
            self.assertEqual(bad_missing.returncode, 1)
            d_miss = json.loads(bad_missing.stdout)
            self.assertFalse(d_miss["ok"])
            pb_miss = {c["name"]: c for c in d_miss["checks"]}["playbooks"]
            self.assertFalse(pb_miss["ok"])
            self.assertIn("missing-cmd.json", pb_miss["detail"])
            self.assertIn("command", pb_miss["detail"])

            # 4. Malformed JSON playbook -> fails doctor cleanly
            (pb_dir / "missing-cmd.json").unlink()
            (pb_dir / "broken.json").write_text("{not valid json", encoding="utf-8")
            bad_json = run_mallet(
                "doctor", "--repo", str(repo), "--state-dir", str(state), "--format", "json", check=False
            )
            self.assertEqual(bad_json.returncode, 1)
            d_bad = json.loads(bad_json.stdout)
            self.assertFalse(d_bad["ok"])
            pb_bad = {c["name"]: c for c in d_bad["checks"]}["playbooks"]
            self.assertFalse(pb_bad["ok"])
            self.assertIn("broken.json", pb_bad["detail"])


if __name__ == "__main__":
    unittest.main()
