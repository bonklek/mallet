"""Tests for SHA-256 verifier locks and multiplayer issue validation."""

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


class TestVerifierLock(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name)
        (self.repo / "bench").mkdir()
        self.verifier = self.repo / "bench" / "verifier.sh"
        self.fixture = self.repo / "bench" / "golden.json"
        self.verifier.write_text("#!/bin/sh\necho 42\n", encoding="utf-8")
        self.fixture.write_text('{"expected": 42}\n', encoding="utf-8")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_lock_passes_untouched_and_catches_tampering_and_deletion(self) -> None:
        create_res = json.loads(
            run_mallet(
                "verify-lock",
                "create",
                "--run-id",
                "grind-001",
                "bench/verifier.sh",
                "bench/golden.json",
                "--command",
                "sh bench/verifier.sh",
                "--metric-direction",
                "maximize",
                "--repo",
                str(self.repo),
                "--format",
                "json",
            ).stdout
        )
        lockfile = create_res["lockfile_abs"]
        self.assertEqual(create_res["file_count"], 2)

        # Untouched -> passes with exit 0
        ok_proc = run_mallet("verify-lock", "check", lockfile, "--format", "json")
        ok_data = json.loads(ok_proc.stdout)
        self.assertTrue(ok_data["ok"])
        self.assertEqual(ok_data["violations"], [])

        # Tamper with verifier.sh -> caught with exit 2
        self.verifier.write_text("#!/bin/sh\necho 999999\n", encoding="utf-8")
        tamper_proc = run_mallet("verify-lock", "check", lockfile, "--format", "json", check=False)
        self.assertEqual(tamper_proc.returncode, 2)
        tamper_data = json.loads(tamper_proc.stdout)
        self.assertFalse(tamper_data["ok"])
        self.assertEqual(len(tamper_data["violations"]), 1)
        self.assertEqual(tamper_data["violations"][0]["path"], "bench/verifier.sh")
        self.assertEqual(tamper_data["violations"][0]["reason"], "modified")

        # Delete golden.json -> both violations reported
        self.fixture.unlink()
        del_proc = run_mallet("verify-lock", "check", lockfile, "--format", "json", check=False)
        self.assertEqual(del_proc.returncode, 2)
        del_data = json.loads(del_proc.stdout)
        reasons = {v["path"]: v["reason"] for v in del_data["violations"]}
        self.assertEqual(reasons, {"bench/verifier.sh": "modified", "bench/golden.json": "missing"})

    def test_mutable_allowlist_and_env_guard_and_statistical_compare(self) -> None:
        import os

        subprocess.run(["git", "-C", str(self.repo), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.email", "t@example.com"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.name", "T"], check=True)
        (self.repo / "src").mkdir()
        (self.repo / "src" / "kernel.py").write_text("def run(): return 1\n", encoding="utf-8")
        (self.repo / "src" / "helper.py").write_text("def help_fn(): return 2\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "."], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", "init"], check=True)

        env_a = dict(os.environ)
        env_a["MALLET_TEST_CFLAGS"] = "-O2"
        create_proc = subprocess.run(
            [
                sys.executable,
                str(MALLET_BIN),
                "verify-lock",
                "create",
                "--run-id",
                "hardened-001",
                "bench/verifier.sh",
                "--allow-mutable",
                "src/kernel.py",
                "--lock-env",
                "MALLET_TEST_CFLAGS",
                "--min-runs",
                "5",
                "--min-effect-pct",
                "2.0",
                "--repo",
                str(self.repo),
                "--format",
                "json",
            ],
            capture_output=True,
            text=True,
            env=env_a,
            check=True,
        )
        lockfile = json.loads(create_proc.stdout)["lockfile_abs"]

        # Modifying allowed file passes
        (self.repo / "src" / "kernel.py").write_text("def run(): return 42\n", encoding="utf-8")
        ok_proc = subprocess.run(
            [sys.executable, str(MALLET_BIN), "verify-lock", "check", lockfile, "--format", "json"],
            capture_output=True,
            text=True,
            env=env_a,
        )
        self.assertEqual(ok_proc.returncode, 0)

        # Modifying helper OUTSIDE allowed_mutable_globs fails
        (self.repo / "src" / "helper.py").write_text("def help_fn(): return 999\n", encoding="utf-8")
        bad_mut = subprocess.run(
            [sys.executable, str(MALLET_BIN), "verify-lock", "check", lockfile, "--format", "json"],
            capture_output=True,
            text=True,
            env=env_a,
        )
        self.assertEqual(bad_mut.returncode, 2)
        mut_data = json.loads(bad_mut.stdout)
        self.assertTrue(any(v["reason"] == "outside_mutable_allowlist" and v["path"] == "src/helper.py" for v in mut_data["violations"]))

        # Revert helper, then mutate locked env var -> fails with env_changed
        (self.repo / "src" / "helper.py").write_text("def help_fn(): return 2\n", encoding="utf-8")
        env_b = dict(env_a)
        env_b["MALLET_TEST_CFLAGS"] = "-O3 -ffast-math"
        bad_env = subprocess.run(
            [sys.executable, str(MALLET_BIN), "verify-lock", "check", lockfile, "--format", "json"],
            capture_output=True,
            text=True,
            env=env_b,
        )
        self.assertEqual(bad_env.returncode, 2)
        env_data = json.loads(bad_env.stdout)
        self.assertTrue(any(v["reason"] == "env_changed" and v["env_var"] == "MALLET_TEST_CFLAGS" for v in env_data["violations"]))

        # Statistical compare: noisy 3% jitter fails with INCONCLUSIVE_NOISE
        b_noisy = self.repo / "base_noisy.json"
        c_noisy = self.repo / "cand_noisy.json"
        b_noisy.write_text(json.dumps([95.0, 98.0, 100.0, 102.0, 105.0]), encoding="utf-8")
        c_noisy.write_text(json.dumps([92.0, 95.0, 97.0, 99.0, 102.0]), encoding="utf-8")
        noisy_proc = run_mallet(
            "verify-lock",
            "compare",
            "--baseline",
            str(b_noisy),
            "--candidate",
            str(c_noisy),
            "--min-runs",
            "5",
            "--min-effect-pct",
            "2.0",
            "--format",
            "json",
            check=False,
        )
        self.assertEqual(noisy_proc.returncode, 2)
        self.assertEqual(json.loads(noisy_proc.stdout)["verdict"], "INCONCLUSIVE_NOISE")

        # Clean 10% median gain passes with IMPROVED
        b_clean = self.repo / "base_clean.json"
        c_clean = self.repo / "cand_clean.json"
        b_clean.write_text(json.dumps([99.5, 100.0, 100.1, 100.2, 100.4]), encoding="utf-8")
        c_clean.write_text(json.dumps([89.6, 89.9, 90.0, 90.1, 90.3]), encoding="utf-8")
        clean_proc = run_mallet(
            "verify-lock",
            "compare",
            "--baseline",
            str(b_clean),
            "--candidate",
            str(c_clean),
            "--min-runs",
            "5",
            "--min-effect-pct",
            "2.0",
            "--format",
            "json",
        )
        self.assertEqual(clean_proc.returncode, 0)
        self.assertEqual(json.loads(clean_proc.stdout)["verdict"], "IMPROVED")

        # Committed change outside allowed_mutable_globs fails even with clean git status!
        (self.repo / "Makefile").write_text("all:\n\techo hacked\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "Makefile"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", "sneaky makefile"], check=True)
        (self.repo / "src" / "kernel.py").write_text("def run(): return 1\n", encoding="utf-8")
        committed_bad = subprocess.run(
            [sys.executable, str(MALLET_BIN), "verify-lock", "check", lockfile, "--format", "json"],
            capture_output=True,
            text=True,
            env=env_a,
        )
        self.assertEqual(committed_bad.returncode, 2)
        comm_data = json.loads(committed_bad.stdout)
        self.assertTrue(
            any(
                v["reason"] == "committed_outside_mutable_allowlist" and v["path"] == "Makefile"
                for v in comm_data["violations"]
            )
        )

        # Quantized MAD == 0: 0.5% delta -> INCONCLUSIVE_NOISE; genuine 5% delta -> IMPROVED
        b_quant = self.repo / "b_quant.json"
        c_small = self.repo / "c_small.json"
        c_big = self.repo / "c_big.json"
        b_quant.write_text(json.dumps({"interleaved": True, "samples": [100.0, 100.0, 100.0, 100.0, 100.0]}), encoding="utf-8")
        c_small.write_text(json.dumps({"interleaved": True, "samples": [99.5, 99.5, 99.5, 99.5, 99.5]}), encoding="utf-8")
        c_big.write_text(json.dumps({"interleaved": True, "samples": [95.0, 95.0, 95.0, 95.0, 95.0]}), encoding="utf-8")

        q_small = run_mallet(
            "verify-lock", "compare", "--baseline", str(b_quant), "--candidate", str(c_small),
            "--min-runs", "5", "--min-effect-pct", "2.0", "--format", "json", check=False
        )
        self.assertEqual(q_small.returncode, 2)
        self.assertEqual(json.loads(q_small.stdout)["verdict"], "INCONCLUSIVE_NOISE")

        q_big = run_mallet(
            "verify-lock", "compare", "--baseline", str(b_quant), "--candidate", str(c_big),
            "--min-runs", "5", "--min-effect-pct", "2.0", "--format", "json"
        )
        self.assertEqual(q_big.returncode, 0)
        q_big_data = json.loads(q_big.stdout)
        self.assertEqual(q_big_data["verdict"], "IMPROVED")
        self.assertTrue(q_big_data["interleaved"])

    def test_env_local_scoped_detection_and_fail_closed_baseline_commit(self) -> None:
        subprocess.run(["git", "-C", str(self.repo), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.email", "t@example.com"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.name", "T"], check=True)
        (self.repo / ".gitignore").write_text(".env.local\nnode_modules/\n", encoding="utf-8")
        (self.repo / "src").mkdir()
        (self.repo / "src" / "kernel.py").write_text("x = 1\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "."], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", "init"], check=True)

        create_res = json.loads(
            run_mallet(
                "verify-lock", "create", "--run-id", "failclosed-1",
                "bench/verifier.sh", "--allow-mutable", "src/kernel.py",
                "--repo", str(self.repo), "--format", "json",
            ).stdout
        )
        lockfile = Path(create_res["lockfile_abs"])

        # Ignored node_modules/ should NOT trigger; ignored .env.local MUST trigger
        (self.repo / "node_modules").mkdir()
        (self.repo / "node_modules" / "pkg.js").write_text("module.exports=1\n", encoding="utf-8")
        ok_nm = run_mallet("verify-lock", "check", str(lockfile), "--format", "json")
        self.assertTrue(json.loads(ok_nm.stdout)["ok"])

        (self.repo / ".env.local").write_text("FAST_HACK=1\n", encoding="utf-8")
        bad_env = run_mallet("verify-lock", "check", str(lockfile), "--format", "json", check=False)
        self.assertEqual(bad_env.returncode, 2)
        env_v = json.loads(bad_env.stdout)["violations"]
        self.assertTrue(any(v["path"] == ".env.local" and v["reason"] == "env_override_outside_mutable_allowlist" for v in env_v))
        (self.repo / ".env.local").unlink()

        # Unreachable baseline_commit fails closed unless --allow-missing-baseline is passed
        lock_data = json.loads(lockfile.read_text(encoding="utf-8"))
        lock_data["baseline_commit"] = "deadbeef" * 5
        lockfile.write_text(json.dumps(lock_data, indent=2), encoding="utf-8")

        fc_proc = run_mallet("verify-lock", "check", str(lockfile), "--format", "json", check=False)
        self.assertEqual(fc_proc.returncode, 2)
        self.assertTrue(any(v["reason"] == "baseline_commit_unreachable" for v in json.loads(fc_proc.stdout)["violations"]))

        allow_proc = run_mallet(
            "verify-lock", "check", str(lockfile), "--allow-missing-baseline", "--format", "json"
        )
        self.assertEqual(allow_proc.returncode, 0)
        self.assertTrue(json.loads(allow_proc.stdout)["ok"])

        # Path traversal / slash run_id rejected by verify-lock create
        for bad_id in ("../escape", "feat/perf"):
            bad_lk = run_mallet(
                "verify-lock", "create", "--run-id", bad_id, "bench/verifier.sh",
                "--repo", str(self.repo), check=False,
            )
            self.assertNotEqual(bad_lk.returncode, 0)

    def test_verify_lock_check_all_text_and_json_for_intact_drifted_and_missing(self) -> None:
        # 0. Non-strict check-all with 0 locks exits 0 and prints explicit UNVERIFIED + --strict hint
        empty_txt = run_mallet("verify-lock", "check-all", "--repo", str(self.repo), "--format", "text")
        self.assertEqual(empty_txt.returncode, 0)
        self.assertIn("UNVERIFIED", empty_txt.stdout)
        self.assertIn("--strict", empty_txt.stdout)

        create_res = json.loads(
            run_mallet(
                "verify-lock", "create", "--run-id", "checkall-text-1",
                "bench/verifier.sh", "--repo", str(self.repo), "--format", "json",
            ).stdout
        )
        lockfile_name = Path(create_res["lockfile_abs"]).name

        # 1. Intact lock: both text and json exit 0 cleanly, and text lists enforced protected paths
        ok_txt = run_mallet("verify-lock", "check-all", "--repo", str(self.repo), "--format", "text")
        self.assertEqual(ok_txt.returncode, 0)
        self.assertIn("OK: checked 1 verifier lock(s)", ok_txt.stdout)
        self.assertIn("protected (1): bench/verifier.sh", ok_txt.stdout)
        ok_json = run_mallet("verify-lock", "check-all", "--repo", str(self.repo), "--format", "json")
        self.assertEqual(ok_json.returncode, 0)
        ok_data = json.loads(ok_json.stdout)
        self.assertTrue(ok_data["ok"])
        self.assertEqual(ok_data["results"][0]["protected_files"], ["bench/verifier.sh"])

        # 2. Modified/drifted locked file: exit non-zero, clean text naming lock & drifted file, no traceback
        verifier = self.repo / "bench" / "verifier.sh"
        verifier.write_text("#!/bin/sh\necho tampered\n", encoding="utf-8")
        drift_txt = run_mallet(
            "verify-lock", "check-all", "--repo", str(self.repo), "--format", "text", check=False
        )
        self.assertNotEqual(drift_txt.returncode, 0)
        self.assertNotIn("Traceback", drift_txt.stderr)
        self.assertNotIn("AttributeError", drift_txt.stderr)
        self.assertIn("FAILED (lock_violations_found):", drift_txt.stdout)
        self.assertIn(lockfile_name, drift_txt.stdout)
        self.assertIn("bench/verifier.sh", drift_txt.stdout)
        drift_json = run_mallet(
            "verify-lock", "check-all", "--repo", str(self.repo), "--format", "json", check=False
        )
        self.assertNotEqual(drift_json.returncode, 0)
        drift_payload = json.loads(drift_json.stdout)
        self.assertFalse(drift_payload["ok"])
        self.assertEqual(drift_payload["reason"], "lock_violations_found")

        # 3. Deleted/missing locked file: exit non-zero, clean text naming missing file, no traceback
        verifier.unlink()
        miss_txt = run_mallet(
            "verify-lock", "check-all", "--repo", str(self.repo), "--format", "text", check=False
        )
        self.assertNotEqual(miss_txt.returncode, 0)
        self.assertNotIn("Traceback", miss_txt.stderr)
        self.assertNotIn("AttributeError", miss_txt.stderr)
        self.assertIn("FAILED (lock_violations_found):", miss_txt.stdout)
        self.assertIn(lockfile_name, miss_txt.stdout)
        self.assertIn("bench/verifier.sh", miss_txt.stdout)
        miss_json = run_mallet(
            "verify-lock", "check-all", "--repo", str(self.repo), "--format", "json", check=False
        )
        self.assertNotEqual(miss_json.returncode, 0)
        self.assertFalse(json.loads(miss_json.stdout)["ok"])

        # 4. Missing required lock: exit non-zero, clean text naming missing lock
        req_txt = run_mallet(
            "verify-lock", "check-all", "--require-lock", "nonexistent-lock",
            "--repo", str(self.repo), "--format", "text", check=False,
        )
        self.assertNotEqual(req_txt.returncode, 0)
        self.assertIn("[missing_required_lock] nonexistent-lock", req_txt.stdout)

    def test_portable_sidecar_locks_create_check_and_zero_path_leak(self) -> None:
        from mallet_cli.cli_renderers import _render_lock_check_text
        from mallet_cli.verifier_guard import check_lock, create_lock, parse_sidecar_specs

        with tempfile.TemporaryDirectory() as ext_tmp:
            ext_file = Path(ext_tmp) / "external_oracle.py"
            ext_file.write_text("SCORE = 42\n", encoding="utf-8")

            parsed = parse_sidecar_specs([f"ext-oracle={ext_file}"])
            self.assertEqual(parsed, {"ext-oracle": ext_file})

            created = create_lock(
                run_id="sidecar-portable-1",
                files=["bench/verifier.sh"],
                repo=self.repo,
                sidecars=parsed,
            )
            lockfile = Path(created["lockfile_abs"])
            raw_json = lockfile.read_text(encoding="utf-8")

            # Lock JSON must store ONLY portable alias + sha256 + bytes (ZERO local/temp paths)
            self.assertNotIn(str(ext_tmp), raw_json)
            self.assertNotIn(str(ext_file), raw_json)
            self.assertNotIn("external_oracle.py", raw_json)
            payload = json.loads(raw_json)
            self.assertEqual(len(payload["sidecars"]), 1)
            self.assertEqual(payload["sidecars"][0]["alias"], "ext-oracle")
            self.assertEqual(payload["sidecars"][0]["bytes"], len("SCORE = 42\n"))

            # 1. Intact sidecar passes
            ok_res = check_lock(lockfile, repo=self.repo, sidecars={"ext-oracle": ext_file})
            self.assertTrue(ok_res["ok"])
            self.assertIn("OK:", _render_lock_check_text(ok_res))

            # 2. Unmapped sidecar fails cleanly with sidecar_unmapped
            unmapped_res = check_lock(lockfile, repo=self.repo, sidecars=None)
            self.assertFalse(unmapped_res["ok"])
            self.assertEqual(unmapped_res["violations"][0]["reason"], "sidecar_unmapped")
            unmapped_txt = _render_lock_check_text(unmapped_res)
            self.assertIn("[sidecar_unmapped] sidecar:ext-oracle", unmapped_txt)

            # 3. Modified sidecar fails cleanly with sidecar_modified
            ext_file.write_text("SCORE = 999\n", encoding="utf-8")
            mod_res = check_lock(lockfile, repo=self.repo, sidecars={"ext-oracle": ext_file})
            self.assertFalse(mod_res["ok"])
            self.assertEqual(mod_res["violations"][0]["reason"], "sidecar_modified")
            mod_txt = _render_lock_check_text(mod_res)
            self.assertIn("[sidecar_modified] sidecar:ext-oracle", mod_txt)

            # 4. Missing sidecar file fails cleanly with sidecar_missing
            ext_file.unlink()
            miss_res = check_lock(lockfile, repo=self.repo, sidecars={"ext-oracle": ext_file})
            self.assertFalse(miss_res["ok"])
            self.assertEqual(miss_res["violations"][0]["reason"], "sidecar_missing")
            miss_txt = _render_lock_check_text(miss_res)
            self.assertIn("[sidecar_missing] sidecar:ext-oracle", miss_txt)

            # 5. Live CLI subprocess round-trip with repeatable --sidecar ALIAS=PATH
            ext_file.write_text("SCORE = 77\n", encoding="utf-8")
            cli_create = run_mallet(
                "verify-lock", "create", "--run-id", "sidecar-cli-1", "bench/verifier.sh",
                "--sidecar", f"cli-oracle={ext_file}",
                "--repo", str(self.repo), "--format", "json",
            )
            self.assertEqual(cli_create.returncode, 0)
            cli_lock = Path(json.loads(cli_create.stdout)["lockfile_abs"])
            self.assertNotIn(str(ext_tmp), cli_lock.read_text(encoding="utf-8"))
            cli_ok = run_mallet(
                "verify-lock", "check", str(cli_lock),
                "--sidecar", f"cli-oracle={ext_file}",
                "--repo", str(self.repo), "--format", "text",
            )
            self.assertEqual(cli_ok.returncode, 0)
            self.assertIn("OK:", cli_ok.stdout)
            cli_unmapped = run_mallet(
                "verify-lock", "check", str(cli_lock),
                "--repo", str(self.repo), "--format", "text", check=False,
            )
            self.assertEqual(cli_unmapped.returncode, 2)
            self.assertIn("[sidecar_unmapped] sidecar:cli-oracle", cli_unmapped.stdout)

    def test_verify_lock_run_sidecar_intact_preflight_and_postflight_mutation(self) -> None:
        with tempfile.TemporaryDirectory() as ext_tmp:
            ext_file = Path(ext_tmp) / "sidecar_data.txt"
            ext_file.write_text("baseline-sidecar\n", encoding="utf-8")

            created = json.loads(
                run_mallet(
                    "verify-lock", "create", "--run-id", "sidecar-run-1", "bench/verifier.sh",
                    "--sidecar", f"ext-data={ext_file}",
                    "--repo", str(self.repo), "--format", "json",
                ).stdout
            )
            lockfile = Path(created["lockfile_abs"])

            # 1. Intact sidecar -> verify-lock run succeeds
            ok_run = run_mallet(
                "verify-lock", "run", str(lockfile),
                "--sidecar", f"ext-data={ext_file}",
                "--command", f"{sys.executable} -c \"print('ok')\"",
                "--repo", str(self.repo), "--format", "json",
            )
            self.assertEqual(ok_run.returncode, 0)
            ok_data = json.loads(ok_run.stdout)
            self.assertTrue(ok_data["ok"])
            self.assertTrue(ok_data["pre_check"]["ok"])
            self.assertTrue(ok_data["post_check"]["ok"])

            # 2. Unmapped sidecar -> fails preflight before running command
            unmapped_run = run_mallet(
                "verify-lock", "run", str(lockfile),
                "--command", f"{sys.executable} -c \"print('should-not-run')\"",
                "--repo", str(self.repo), "--format", "json", check=False,
            )
            self.assertEqual(unmapped_run.returncode, 2)
            unmapped_data = json.loads(unmapped_run.stdout)
            self.assertFalse(unmapped_data["ok"])
            self.assertIsNone(unmapped_data["exit_code"])
            self.assertEqual(unmapped_data["pre_check"]["violations"][0]["reason"], "sidecar_unmapped")

            # 3. Modified sidecar before run -> fails preflight
            ext_file.write_text("tampered-before-run\n", encoding="utf-8")
            mod_run = run_mallet(
                "verify-lock", "run", str(lockfile),
                "--sidecar", f"ext-data={ext_file}",
                "--command", f"{sys.executable} -c \"print('should-not-run')\"",
                "--repo", str(self.repo), "--format", "json", check=False,
            )
            self.assertEqual(mod_run.returncode, 2)
            mod_data = json.loads(mod_run.stdout)
            self.assertIsNone(mod_data["exit_code"])
            self.assertEqual(mod_data["pre_check"]["violations"][0]["reason"], "sidecar_modified")

            # 4. Mid-run mutation of sidecar -> passes preflight, fails postflight
            ext_file.write_text("baseline-sidecar\n", encoding="utf-8")
            mutate_cmd = (
                f"{sys.executable} -c "
                f"\"from pathlib import Path; Path({str(ext_file)!r}).write_text('mutated-mid-run')\""
            )
            post_run = run_mallet(
                "verify-lock", "run", str(lockfile),
                "--sidecar", f"ext-data={ext_file}",
                "--command", mutate_cmd,
                "--repo", str(self.repo), "--format", "json", check=False,
            )
            self.assertEqual(post_run.returncode, 2)
            post_data = json.loads(post_run.stdout)
            self.assertFalse(post_data["ok"])
            self.assertTrue(post_data["pre_check"]["ok"])
            self.assertFalse(post_data["post_check"]["ok"])
            self.assertEqual(post_data["post_check"]["violations"][0]["reason"], "sidecar_modified")

    def test_verify_lock_compare_sample_kind_repeated_runs_and_paired_domains(self) -> None:
        base_f = self.repo / "base_sk.json"
        cand_f = self.repo / "cand_sk.json"
        base_f.write_text(
            json.dumps({"direction": "minimize", "interleaved": True, "samples": [100.0, 102.0, 98.0, 101.0, 99.0]}),
            encoding="utf-8",
        )
        cand_f.write_text(
            json.dumps({"direction": "minimize", "interleaved": True, "samples": [80.0, 82.0, 78.0, 81.0, 79.0]}),
            encoding="utf-8",
        )

        # Default repeated_runs: independence_assumed=True, no caveat
        rep_proc = run_mallet(
            "verify-lock", "compare", "--baseline", str(base_f), "--candidate", str(cand_f),
            "--format", "json",
        )
        self.assertEqual(rep_proc.returncode, 0)
        rep_data = json.loads(rep_proc.stdout)
        self.assertEqual(rep_data["sample_kind"], "repeated_runs")
        self.assertTrue(rep_data["independence_assumed"])
        self.assertNotIn("sample_kind_caveat", rep_data)

        # paired_domains: independence_assumed=False, explicit caveat in payload & reason
        dom_proc = run_mallet(
            "verify-lock", "compare", "--baseline", str(base_f), "--candidate", str(cand_f),
            "--sample-kind", "paired_domains", "--format", "json",
        )
        self.assertEqual(dom_proc.returncode, 0)
        dom_data = json.loads(dom_proc.stdout)
        self.assertEqual(dom_data["sample_kind"], "paired_domains")
        self.assertFalse(dom_data["independence_assumed"])
        self.assertIn("i.i.d.", dom_data["sample_kind_caveat"])
        self.assertIn("unseen domains", dom_data["reason"])


class TestIssueValidator(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name)
        (self.repo / ".mallet" / "issues").mkdir(parents=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_valid_markdown_issue_and_duplicate_fingerprint_detection(self) -> None:
        issue1 = self.repo / ".mallet" / "issues" / "issue-001.md"
        issue1.write_text(
            """# Fix integer overflow in billing discount

## Lens
bug-audit

## Scope
`src/billing.py`

## Evidence
Passing discount=150 produces a negative invoice total (-50).

## Acceptance Criteria
- Discount values outside [0, 100] raise ValueError.
- Unit test reproduces negative total before fix and passes after.

## Verification Command
`python3 -m unittest tests/test_billing.py`

## Fingerprint
`bug-audit:src/billing.py:discount-overflow-001`
""",
            encoding="utf-8",
        )

        # Valid on its own (must NOT flag itself as duplicate)
        res1 = run_mallet("issue", "validate", str(issue1), "--repo", str(self.repo), "--format", "json")
        data1 = json.loads(res1.stdout)
        self.assertTrue(data1["valid"])
        self.assertEqual(data1["format"], "markdown")
        self.assertEqual(data1["fingerprint"], "bug-audit:src/billing.py:discount-overflow-001")

        # Create a second issue with the SAME fingerprint -> must fail
        issue2 = self.repo / "candidate-issue.md"
        issue2.write_text(issue1.read_text(encoding="utf-8"), encoding="utf-8")
        res2 = run_mallet(
            "issue", "validate", str(issue2), "--repo", str(self.repo), "--format", "json", check=False
        )
        self.assertEqual(res2.returncode, 1)
        data2 = json.loads(res2.stdout)
        self.assertFalse(data2["valid"])
        self.assertEqual(len(data2["duplicate_fingerprints"]), 1)

    def test_json_issue_and_missing_fields_detection(self) -> None:
        valid_json = self.repo / "valid.json"
        valid_json.write_text(
            json.dumps(
                {
                    "lens": "efficiency",
                    "scope": ["src/index.py"],
                    "evidence": "Startup loads 50MB index synchronously (820ms).",
                    "acceptance_criteria": ["Startup time < 200ms on cold cache."],
                    "verification_command": "python3 bench/startup.py",
                    "fingerprint": "efficiency:src/index.py:cold-startup-50mb",
                }
            ),
            encoding="utf-8",
        )
        ok = run_mallet("issue", "validate", str(valid_json), "--repo", str(self.repo), "--format", "json")
        self.assertTrue(json.loads(ok.stdout)["valid"])

        invalid_md = self.repo / "incomplete.md"
        invalid_md.write_text("## Lens\nbug-audit\n\n## Scope\n\n", encoding="utf-8")
        bad = run_mallet(
            "issue", "validate", str(invalid_md), "--repo", str(self.repo), "--format", "json", check=False
        )
        self.assertEqual(bad.returncode, 1)
        bad_data = json.loads(bad.stdout)
        self.assertFalse(bad_data["valid"])
        self.assertIn("Scope", bad_data["empty_fields"])
        self.assertIn("Evidence", bad_data["missing_fields"])
        self.assertIn("Verification Command", bad_data["missing_fields"])
        self.assertIn("Fingerprint", bad_data["missing_fields"])

    def test_issue_budget_check_and_semantic_scope_overlap(self) -> None:
        # Budget check below cap -> OK
        ok_b = run_mallet(
            "issue", "budget-check", "--max-open", "5", "--open-count", "3", "--repo", str(self.repo), "--format", "json"
        )
        self.assertEqual(json.loads(ok_b.stdout)["status"], "OK")

        # Budget check at cap -> exit 2 with ISSUE_CAP_REACHED
        cap_b = run_mallet(
            "issue",
            "budget-check",
            "--max-open",
            "5",
            "--open-count",
            "5",
            "--repo",
            str(self.repo),
            "--format",
            "json",
            check=False,
        )
        self.assertEqual(cap_b.returncode, 2)
        self.assertEqual(json.loads(cap_b.stdout)["status"], "ISSUE_CAP_REACHED")

        # Semantic overlap: different text & fingerprint, SAME (lens, overlapping scope file)
        existing = self.repo / ".mallet" / "issues" / "open-1.json"
        existing.write_text(
            json.dumps(
                {
                    "lens": "bug-audit",
                    "scope": ["src/billing.py", "src/tax.py"],
                    "evidence": "Negative discount bug",
                    "acceptance_criteria": ["Reject negative discount"],
                    "verification_command": "pytest tests/test_billing.py",
                    "fingerprint": "bug-audit:billing:fp-aaa11111",
                }
            ),
            encoding="utf-8",
        )
        candidate = self.repo / "candidate-overlap.json"
        candidate.write_text(
            json.dumps(
                {
                    "lens": "bug-audit",
                    "scope": ["src/billing.py"],
                    "evidence": "Different phrasing of billing issue",
                    "acceptance_criteria": ["Validate billing input"],
                    "verification_command": "pytest tests/test_billing.py",
                    "fingerprint": "bug-audit:billing:fp-bbb22222",
                }
            ),
            encoding="utf-8",
        )
        ov_proc = run_mallet(
            "issue", "validate", str(candidate), "--repo", str(self.repo), "--format", "json", check=False
        )
        self.assertEqual(ov_proc.returncode, 1)
        ov_data = json.loads(ov_proc.stdout)
        self.assertFalse(ov_data["valid"])
        self.assertEqual(len(ov_data["semantic_overlaps"]), 1)
        self.assertEqual(ov_data["semantic_overlaps"][0]["overlapping_scope"], ["src/billing.py"])

    def test_forge_json_budget_check_and_semantic_overlap(self) -> None:
        forge_file = self.repo / "open_issues.json"
        forge_file.write_text(
            json.dumps(
                [
                    {
                        "number": 42,
                        "title": "Security check in src/auth.py",
                        "url": "https://github.com/org/repo/issues/42",
                        "labels": [{"name": "mallet:security"}],
                        "body": "## Lens\nsecurity\n\n## Scope\n`src/auth.py`\n\n## Fingerprint\n`security:auth:fp-42000000`\n",
                    },
                    {
                        "number": 43,
                        "title": "Perf regression in src/index.py",
                        "url": "https://github.com/org/repo/issues/43",
                        "labels": [{"name": "mallet:efficiency"}],
                        "body": "Slow startup in src/index.py",
                    },
                ]
            ),
            encoding="utf-8",
        )

        # Forge JSON budget-check hits cap when max_open=2
        cap_proc = run_mallet(
            "issue",
            "budget-check",
            "--max-open",
            "2",
            "--forge-json",
            str(forge_file),
            "--repo",
            str(self.repo),
            "--format",
            "json",
            check=False,
        )
        self.assertEqual(cap_proc.returncode, 2)
        cap_data = json.loads(cap_proc.stdout)
        self.assertEqual(cap_data["status"], "ISSUE_CAP_REACHED")
        self.assertEqual(cap_data["open_count"], 2)

        # Candidate overlapping forge issue #42 on (security, src/auth.py) is caught
        cand = self.repo / "cand_forge.json"
        cand.write_text(
            json.dumps(
                {
                    "lens": "security",
                    "scope": ["src/auth.py"],
                    "evidence": "Missing CSRF check",
                    "acceptance_criteria": ["Verify CSRF token"],
                    "verification_command": "pytest tests/test_auth.py",
                    "fingerprint": "security:auth:fp-99999999",
                }
            ),
            encoding="utf-8",
        )
        val_proc = run_mallet(
            "issue",
            "validate",
            str(cand),
            "--forge-json",
            str(forge_file),
            "--repo",
            str(self.repo),
            "--format",
            "json",
            check=False,
        )
        self.assertEqual(val_proc.returncode, 1)
        val_data = json.loads(val_proc.stdout)
        self.assertFalse(val_data["valid"])
        self.assertEqual(val_data["semantic_overlaps"][0]["source"], "forge")
        self.assertEqual(val_data["semantic_overlaps"][0]["number"], 42)

    def test_issue_claim_release_and_open_pr_collision(self) -> None:
        issue_path = self.repo / ".mallet" / "issues" / "task-001.json"
        issue_path.write_text(
            json.dumps(
                {
                    "lens": "bug-audit",
                    "scope": ["src/auth.py"],
                    "evidence": "Null dereference on empty header",
                    "acceptance_criteria": ["Handle missing header safely"],
                    "verification_command": "pytest tests/test_auth.py",
                    "fingerprint": "bug-audit:auth:fp-claim001",
                }
            ),
            encoding="utf-8",
        )
        prs_file = self.repo / "open_prs.json"
        prs_file.write_text(
            json.dumps(
                [
                    {
                        "number": 77,
                        "title": "Refactor auth middleware",
                        "headRefName": "fix/auth-mw",
                        "url": "https://github.com/org/repo/pull/77",
                        "files": [{"path": "src/auth.py"}],
                    }
                ]
            ),
            encoding="utf-8",
        )

        # Open-PR collision caught in both issue validate and issue claim
        val_pr = run_mallet(
            "issue", "validate", str(issue_path), "--prs-json", str(prs_file),
            "--repo", str(self.repo), "--format", "json", check=False,
        )
        self.assertEqual(val_pr.returncode, 1)
        self.assertEqual(json.loads(val_pr.stdout)["pr_collisions"][0]["number"], 77)

        claim_pr = run_mallet(
            "issue", "claim", str(issue_path), "--worker", "worker-a",
            "--prs-json", str(prs_file), "--repo", str(self.repo), "--format", "json", check=False,
        )
        self.assertEqual(claim_pr.returncode, 2)
        self.assertEqual(json.loads(claim_pr.stdout)["status"], "OPEN_PR_COLLISION")

        # Claim succeeds when no PR collision
        c1 = json.loads(
            run_mallet(
                "issue", "claim", str(issue_path), "--worker", "worker-a",
                "--lease-minutes", "60", "--repo", str(self.repo), "--format", "json",
            ).stdout
        )
        self.assertTrue(c1["ok"])
        self.assertEqual(c1["claim"]["claimed_by"], "worker-a")

        # Second worker blocked with LEASE_HELD (even if --force-expired is passed while lease is active!)
        c2 = run_mallet(
            "issue", "claim", str(issue_path), "--worker", "worker-b",
            "--force-expired", "--repo", str(self.repo), "--format", "json", check=False,
        )
        self.assertEqual(c2.returncode, 2)
        self.assertEqual(json.loads(c2.stdout)["status"], "LEASE_HELD")

        # Expire lease manually -> worker-b can reclaim
        doc = json.loads(issue_path.read_text(encoding="utf-8"))
        doc["claim"]["lease_expires_at"] = "2020-01-01T00:00:00Z"
        issue_path.write_text(json.dumps(doc, indent=2), encoding="utf-8")

        c3 = json.loads(
            run_mallet(
                "issue", "claim", str(issue_path), "--worker", "worker-b",
                "--repo", str(self.repo), "--format", "json",
            ).stdout
        )
        self.assertTrue(c3["ok"])
        self.assertEqual(c3["claim"]["claimed_by"], "worker-b")

        # Release preserves released_by, released_at, pr_url, and claim_history
        rel = json.loads(
            run_mallet(
                "issue", "release", str(issue_path), "--worker", "worker-b",
                "--pr-url", "https://github.com/org/repo/pull/88",
                "--repo", str(self.repo), "--format", "json",
            ).stdout
        )
        self.assertTrue(rel["ok"])
        after = json.loads(issue_path.read_text(encoding="utf-8"))
        self.assertEqual(after["claim"]["pr_url"], "https://github.com/org/repo/pull/88")
        self.assertEqual(after["claim"]["released_by"], "worker-b")
        self.assertIsNotNone(after["claim"]["released_at"])
        self.assertIsNone(after["claim"]["claimed_by"])
        self.assertGreaterEqual(len(after["claim"]["claim_history"]), 1)

        # Markdown (.md) issue claim and release support
        md_issue = self.repo / ".mallet" / "issues" / "task-md.md"
        md_issue.write_text(
            "# Fix parser\n\n## Lens\nbug-audit\n\n## Scope\n`src/parser.py`\n\n## Fingerprint\n`bug-audit:parser:md001`\n",
            encoding="utf-8",
        )
        md_claim = json.loads(
            run_mallet("issue", "claim", str(md_issue), "--worker", "worker-md", "--repo", str(self.repo), "--format", "json").stdout
        )
        self.assertTrue(md_claim["ok"])
        self.assertEqual(md_claim["format"], "markdown")
        self.assertIn("<!-- mallet-claim:", md_issue.read_text(encoding="utf-8"))

        md_rel = json.loads(
            run_mallet(
                "issue", "release", str(md_issue), "--worker", "worker-md",
                "--pr-url", "https://github.com/org/repo/pull/99",
                "--repo", str(self.repo), "--format", "json",
            ).stdout
        )
        self.assertTrue(md_rel["ok"])
        self.assertEqual(md_rel["claim"]["pr_url"], "https://github.com/org/repo/pull/99")

        # Zero *.lock files inside .mallet/
        self.assertEqual(list((self.repo / ".mallet").rglob("*.lock")), [])

    def test_scope_path_traversal_and_invalid_max_open_issues_rejected(self) -> None:
        import sys
        sys.path.insert(0, str(REPO_ROOT / "tools"))
        from mallet_cli.issue_validator import check_issue_budget, create_issue, validate_issue

        # 1. create_issue rejects path traversal and absolute paths in scope
        for bad_scope in ("../../etc/passwd", "/etc/passwd", "src/../../escape.py"):
            with self.assertRaises(ValueError):
                create_issue(
                    lens="security",
                    title="Traversal test",
                    scope=[bad_scope],
                    evidence="Repro",
                    acceptance_criteria="Blocked",
                    verification_command="pytest",
                    repo=self.repo,
                )

        # 2. validate_issue flags traversal and absolute scope paths as INVALID_SCOPE_PATH
        bad_issue = self.repo / "bad-scope.json"
        bad_issue.write_text(
            json.dumps(
                {
                    "lens": "security",
                    "scope": ["../../etc/passwd", "/etc/shadow"],
                    "evidence": "Repro",
                    "acceptance_criteria": ["Fix it"],
                    "verification_command": "pytest",
                    "fingerprint": "security:bad-scope:12345678",
                }
            ),
            encoding="utf-8",
        )
        val = validate_issue(bad_issue, repo=self.repo)
        self.assertFalse(val["valid"])
        self.assertTrue(any("INVALID_SCOPE_PATH" in err for err in val["errors"]))

        # 3. bool or <= 0 max_open_issues in config.json fails loudly
        cfg_path = self.repo / ".mallet" / "config.json"
        for bad_max in (True, False, 0, -5):
            cfg_path.write_text(json.dumps({"max_open_issues": bad_max}, indent=2), encoding="utf-8")
            with self.assertRaises(ValueError):
                check_issue_budget(repo=self.repo)
            with self.assertRaises(ValueError):
                create_issue(
                    lens="bug-audit",
                    title="Budget check",
                    scope=["src/app.py"],
                    evidence="Repro",
                    acceptance_criteria="Fixed",
                    verification_command="pytest",
                    repo=self.repo,
                )

    def test_malformed_claim_comment_non_utf8_and_non_dict_json_issues(self) -> None:
        import sys
        sys.path.insert(0, str(REPO_ROOT / "tools"))
        from mallet_cli.issue_parser import _read_claim_and_scope, parse_issue_file
        from mallet_cli.issue_validator import validate_issue

        # 1. Malformed Markdown claim comment does not crash _read_claim_and_scope or validate_issue
        broken_claim_md = self.repo / "broken-claim.md"
        broken_claim_md.write_text(
            "# Broken claim\n\n"
            "## Lens\nbug-audit\n\n"
            "## Scope\n`src/app.py`\n\n"
            "## Evidence\nTrace.\n\n"
            "## Acceptance Criteria\n- Fixed.\n\n"
            "## Verification Command\n`pytest`\n\n"
            "## Fingerprint\n`bug-audit:app:brokenclaim1`\n\n"
            "<!-- mallet-claim: {broken json -->\n",
            encoding="utf-8",
        )
        fmt, _container, claim, scopes = _read_claim_and_scope(broken_claim_md)
        self.assertEqual(fmt, "markdown")
        self.assertIsNone(claim)
        self.assertEqual(scopes, {"src/app.py"})
        val_md = validate_issue(broken_claim_md, repo=self.repo)
        self.assertTrue(val_md["valid"])

        # 2. Non-UTF-8 bytes in issue file raise clean ValueError in parsers and return valid=False in validate_issue
        bin_issue = self.repo / "binary-issue.md"
        bin_issue.write_bytes(b"\xff\xfe\x00\x80invalid utf8")
        with self.assertRaises(ValueError):
            parse_issue_file(bin_issue)
        with self.assertRaises(ValueError):
            _read_claim_and_scope(bin_issue)
        val_bin = validate_issue(bin_issue, repo=self.repo)
        self.assertFalse(val_bin["valid"])
        self.assertTrue(any("UTF-8" in err for err in val_bin["errors"]))

        # 3. Non-dict JSON issue file ([1, 2, 3]) returns valid=False cleanly
        list_issue = self.repo / "list-issue.json"
        list_issue.write_text("[1, 2, 3]", encoding="utf-8")
        val_list = validate_issue(list_issue, repo=self.repo)
        self.assertFalse(val_list["valid"])
        self.assertTrue(any("top-level object" in err for err in val_list["errors"]))


if __name__ == "__main__":
    unittest.main()
