"""Extra tests for hardened verify-lock guards, baseline_dirty_files, and paired interleaved stats."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))
TESTS_DIR = REPO_ROOT / "tests"
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from mallet_cli.verifier_guard import (
    check_all_locks,
    check_lock,
    compare_benchmarks,
    create_lock,
    run_locked_verifier,
)
from test_schemas import validate_against_schema

SCHEMAS_DIR = REPO_ROOT / "schemas"


class TestVerifierGuardExtra(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name)
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.email", "t@example.com"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.name", "T"], check=True)

        (self.repo / "bench").mkdir()
        (self.repo / "src").mkdir()
        (self.repo / "bench" / "verifier.sh").write_text("#!/bin/sh\necho 10\n", encoding="utf-8")
        (self.repo / "src" / "kernel.py").write_text("def run(): return 1\n", encoding="utf-8")
        (self.repo / "src" / "other.py").write_text("def other(): return 2\n", encoding="utf-8")
        (self.repo / "notes.txt").write_text("initial\n", encoding="utf-8")
        (self.repo / ".gitignore").write_text(
            "sitecustomize.py\n"
            "usercustomize.py\n"
            ".cargo/\n"
            "pytest.ini\n"
            ".pytest.ini\n"
            "node_modules/\n"
            "target/\n"
            "vendor/\n",
            encoding="utf-8",
        )
        subprocess.run(["git", "-C", str(self.repo), "add", "."], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", "init"], check=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_non_env_ignored_overrides_caught_and_vendor_dirs_excluded(self) -> None:
        lock_res = create_lock(
            run_id="override-guard-1",
            files=["bench/verifier.sh"],
            repo=self.repo,
            allow_mutable=["src/kernel.py"],
        )
        lockfile = Path(lock_res["lockfile_abs"])

        # Ignored files inside excluded vendor/build dirs must NOT trigger false positives
        for ignored_dir, rel_file in (
            ("node_modules", "sitecustomize.py"),
            ("target", "pytest.ini"),
            ("vendor/.cargo", "config.toml"),
        ):
            d = self.repo / ignored_dir
            d.mkdir(parents=True, exist_ok=True)
            (d / rel_file).write_text("# harmless\n", encoding="utf-8")

        ok_res = check_lock(lockfile, repo=self.repo)
        self.assertTrue(ok_res["ok"], f"Unexpected violations: {ok_res['violations']}")

        # 1. Gitignored sitecustomize.py MUST fail check_lock
        site_py = self.repo / "sitecustomize.py"
        site_py.write_text("import sys\n", encoding="utf-8")
        res_site = check_lock(lockfile, repo=self.repo)
        self.assertFalse(res_site["ok"])
        self.assertTrue(
            any(
                v.get("path") == "sitecustomize.py"
                and v.get("reason") == "env_override_outside_mutable_allowlist"
                for v in res_site["violations"]
            ),
            f"Missing sitecustomize.py violation: {res_site['violations']}",
        )
        site_py.unlink()

        # 2. Gitignored .cargo/config.toml (under ignored .cargo/) MUST fail check_lock
        cargo_dir = self.repo / ".cargo"
        cargo_dir.mkdir(exist_ok=True)
        cargo_cfg = cargo_dir / "config.toml"
        cargo_cfg.write_text("[build]\nrustflags = []\n", encoding="utf-8")
        res_cargo = check_lock(lockfile, repo=self.repo)
        self.assertFalse(res_cargo["ok"])
        self.assertTrue(
            any(
                v.get("path") == ".cargo/config.toml"
                and v.get("reason") == "env_override_outside_mutable_allowlist"
                for v in res_cargo["violations"]
            ),
            f"Missing .cargo/config.toml violation: {res_cargo['violations']}",
        )
        cargo_cfg.unlink()

        # 3. Gitignored pytest.ini MUST fail check_lock
        pytest_ini = self.repo / "pytest.ini"
        pytest_ini.write_text("[pytest]\naddopts = -k noop\n", encoding="utf-8")
        res_pytest = check_lock(lockfile, repo=self.repo)
        self.assertFalse(res_pytest["ok"])
        self.assertTrue(
            any(
                v.get("path") == "pytest.ini"
                and v.get("reason") == "env_override_outside_mutable_allowlist"
                for v in res_pytest["violations"]
            ),
            f"Missing pytest.ini violation: {res_pytest['violations']}",
        )

    def test_baseline_dirty_files_recorded_schema_valid_and_not_conflated(self) -> None:
        # Dirty an unrelated file BEFORE creating the lock
        (self.repo / "notes.txt").write_text("pre-existing dirty edit\n", encoding="utf-8")

        lock_res = create_lock(
            run_id="dirty-baseline-1",
            files=["bench/verifier.sh"],
            repo=self.repo,
            allow_mutable=["src/kernel.py"],
        )
        self.assertEqual(lock_res["baseline_dirty_files"], ["notes.txt"])

        lockfile = Path(lock_res["lockfile_abs"])
        lock_doc = json.loads(lockfile.read_text(encoding="utf-8"))
        self.assertEqual(lock_doc["baseline_dirty_files"], ["notes.txt"])

        # Schema validation must pass cleanly
        schema = json.loads((SCHEMAS_DIR / "verifier-contract.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(validate_against_schema(lock_doc, schema), [])

        # Pre-existing dirty file should NOT cause a false-positive allowlist failure
        ok_res = check_lock(lockfile, repo=self.repo)
        self.assertTrue(ok_res["ok"], f"Unexpected violations: {ok_res['violations']}")
        self.assertEqual(ok_res["baseline_dirty_files"], ["notes.txt"])

        # Post-lock edit outside allowlist MUST still fail
        (self.repo / "src" / "other.py").write_text("def other(): return 999\n", encoding="utf-8")
        bad_res = check_lock(lockfile, repo=self.repo)
        self.assertFalse(bad_res["ok"])
        viol_paths = [v.get("path") for v in bad_res["violations"]]
        self.assertEqual(viol_paths, ["src/other.py"])

    def test_baseline_dirty_file_post_lock_tampering_and_symlink_escape(self) -> None:
        # Dirty an unrelated file BEFORE creating the lock
        notes = self.repo / "notes.txt"
        notes.write_text("pre-existing dirty edit\n", encoding="utf-8")

        lock_res = create_lock(
            run_id="dirty-hash-1",
            files=["bench/verifier.sh"],
            repo=self.repo,
            allow_mutable=["src/kernel.py"],
        )
        self.assertIn("notes.txt", lock_res["baseline_dirty_hashes"])
        self.assertEqual(len(lock_res["baseline_dirty_hashes"]["notes.txt"]), 64)

        lockfile = Path(lock_res["lockfile_abs"])
        lock_doc = json.loads(lockfile.read_text(encoding="utf-8"))
        schema = json.loads((SCHEMAS_DIR / "verifier-contract.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(validate_against_schema(lock_doc, schema), [])

        # Untouched pre-existing dirty file passes
        self.assertTrue(check_lock(lockfile, repo=self.repo)["ok"])

        # Modifying pre-existing dirty file AFTER lock creation MUST fail
        notes.write_text("tampered AFTER lock creation!\n", encoding="utf-8")
        tampered = check_lock(lockfile, repo=self.repo)
        self.assertFalse(tampered["ok"])
        self.assertTrue(
            any(
                v.get("path") == "notes.txt" and v.get("reason") == "baseline_dirty_file_modified"
                for v in tampered["violations"]
            ),
            f"Expected baseline_dirty_file_modified, got: {tampered['violations']}",
        )
        # Restore pre-existing dirty content -> passes again
        notes.write_text("pre-existing dirty edit\n", encoding="utf-8")
        self.assertTrue(check_lock(lockfile, repo=self.repo)["ok"])

        # Symlink escape: replacing an allowed mutable file with a symlink outside repo_root MUST fail
        with tempfile.TemporaryDirectory() as outside_tmp:
            outside_file = Path(outside_tmp) / "secret.py"
            outside_file.write_text("def run(): return 999\n", encoding="utf-8")

            kernel = self.repo / "src" / "kernel.py"
            kernel.unlink()
            kernel.symlink_to(outside_file)
            esc_mut = check_lock(lockfile, repo=self.repo)
            self.assertFalse(esc_mut["ok"])
            self.assertTrue(
                any(
                    v.get("path") == "src/kernel.py" and v.get("reason") == "symlink_escape"
                    for v in esc_mut["violations"]
                ),
                f"Expected symlink_escape on mutable file, got: {esc_mut['violations']}",
            )
            kernel.unlink()
            kernel.write_text("def run(): return 1\n", encoding="utf-8")

            # Replacing a locked file with a symlink outside repo_root MUST fail with symlink_escape
            verifier = self.repo / "bench" / "verifier.sh"
            verifier.unlink()
            verifier.symlink_to(outside_file)
            esc_lock = check_lock(lockfile, repo=self.repo)
            self.assertFalse(esc_lock["ok"])
            self.assertTrue(
                any(
                    v.get("path") == "bench/verifier.sh" and v.get("reason") == "symlink_escape"
                    for v in esc_lock["violations"]
                ),
                f"Expected symlink_escape on locked file, got: {esc_lock['violations']}",
            )

            # create_lock also rejects a symlink escaping repo_root
            with self.assertRaises(ValueError):
                create_lock(
                    run_id="symlink-create-fail",
                    files=["bench/verifier.sh"],
                    repo=self.repo,
                )

    def test_create_lock_rejects_locked_mutable_glob_overlap(self) -> None:
        # Wildcard glob overlapping a locked verifier file MUST be rejected
        with self.assertRaises(ValueError) as ctx:
            create_lock(
                run_id="overlap-glob-1",
                files=["bench/verifier.sh"],
                repo=self.repo,
                allow_mutable=["*.sh"],
            )
        self.assertIn("bench/verifier.sh", str(ctx.exception))
        self.assertIn("*.sh", str(ctx.exception))

        # Exact path overlap MUST also be rejected
        with self.assertRaises(ValueError):
            create_lock(
                run_id="overlap-exact-1",
                files=["bench/verifier.sh"],
                repo=self.repo,
                allow_mutable=["bench/verifier.sh"],
            )

        # Disjoint allow_mutable succeeds
        ok_res = create_lock(
            run_id="overlap-disjoint-1",
            files=["bench/verifier.sh"],
            repo=self.repo,
            allow_mutable=["src/*.py"],
        )
        self.assertEqual(ok_res["file_count"], 1)

    def test_run_locked_verifier_pre_post_gate_and_command_override_guard(self) -> None:
        # 1. Clean verifier passes pre-check, execution, and post-check
        lock_res = create_lock(
            run_id="run-gate-1",
            files=["bench/verifier.sh"],
            repo=self.repo,
            command="sh bench/verifier.sh",
            allow_mutable=["src/kernel.py"],
        )
        lockfile = Path(lock_res["lockfile_abs"])

        ok_run = run_locked_verifier(lockfile, repo=self.repo)
        self.assertTrue(ok_run["ok"])
        self.assertTrue(ok_run["pre_check"]["ok"])
        self.assertEqual(ok_run["exit_code"], 0)
        self.assertFalse(ok_run["timed_out"])
        self.assertTrue(ok_run["post_check"]["ok"])
        self.assertEqual(ok_run["stdout"].strip(), "10")

        # 2. Refuses overriding a locked command with a different CLI command
        with self.assertRaises(ValueError):
            run_locked_verifier(lockfile, command="echo hacked", repo=self.repo)

        # 3. Catches mid-run self-modification of a locked file via post_check
        evil_verifier = self.repo / "bench" / "evil_verifier.sh"
        evil_verifier.write_text(
            "#!/bin/sh\necho '# tampered mid-run' >> bench/evil_verifier.sh\necho 999\n",
            encoding="utf-8",
        )
        subprocess.run(["git", "-C", str(self.repo), "add", "bench/evil_verifier.sh"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", "add evil"], check=True)

        evil_lock = Path(
            create_lock(
                run_id="run-gate-evil",
                files=["bench/evil_verifier.sh"],
                repo=self.repo,
                command="sh bench/evil_verifier.sh",
                allow_mutable=["src/kernel.py"],
            )["lockfile_abs"]
        )
        evil_run = run_locked_verifier(evil_lock, repo=self.repo)
        self.assertFalse(evil_run["ok"])
        self.assertTrue(evil_run["pre_check"]["ok"])
        self.assertEqual(evil_run["exit_code"], 0)
        self.assertFalse(evil_run["post_check"]["ok"])
        self.assertTrue(
            any(
                v.get("path") == "bench/evil_verifier.sh" and v.get("reason") == "modified"
                for v in evil_run["post_check"]["violations"]
            )
        )

        # 4. Pre-check failure aborts BEFORE executing the command
        pre_fail = run_locked_verifier(evil_lock, repo=self.repo)
        self.assertFalse(pre_fail["ok"])
        self.assertFalse(pre_fail["pre_check"]["ok"])
        self.assertIsNone(pre_fail["exit_code"])
        self.assertIsNone(pre_fail["post_check"])

    def test_unicode_space_filenames_and_extra_args_and_ephemeral_cache_exclusion(self) -> None:
        # Commit UTF-8 and space-containing filenames
        cafe = self.repo / "src" / "café.py"
        spaced = self.repo / "src" / "my module.py"
        cafe.write_text("x = 1\n", encoding="utf-8")
        spaced.write_text("y = 2\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "src/café.py", "src/my module.py"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", "utf8 and space files"], check=True)

        # Pre-existing dirty UTF-8 file captured accurately by -z
        cafe.write_text("x = 10\n", encoding="utf-8")

        # Verifier script that accepts --out <path> and creates __pycache__/mod.pyc
        arg_verifier = self.repo / "bench" / "arg_verifier.py"
        arg_verifier.write_text(
            "import pathlib, sys\n"
            "out = sys.argv[sys.argv.index('--out') + 1]\n"
            "pathlib.Path(out).write_text('ok', encoding='utf-8')\n"
            "cache = pathlib.Path('src/__pycache__')\n"
            "cache.mkdir(parents=True, exist_ok=True)\n"
            "(cache / 'mod.pyc').write_bytes(b'fake-pyc')\n"
            "print('RAN', out)\n",
            encoding="utf-8",
        )
        subprocess.run(["git", "-C", str(self.repo), "add", "bench/arg_verifier.py"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", "add arg verifier"], check=True)

        lock_res = create_lock(
            run_id="utf8-args-1",
            files=["bench/arg_verifier.py"],
            repo=self.repo,
            command=f"{sys.executable} bench/arg_verifier.py",
            allow_mutable=["src/my module.py"],
            allow_extra_args=True,
            allowed_arg_prefixes=["--out"],
        )
        self.assertIn("src/café.py", lock_res["baseline_dirty_files"])
        self.assertIn("src/café.py", lock_res["baseline_dirty_hashes"])
        lockfile = Path(lock_res["lockfile_abs"])

        # Allowed space-containing file passes check_lock
        spaced.write_text("y = 42\n", encoding="utf-8")
        self.assertTrue(check_lock(lockfile, repo=self.repo)["ok"])

        # run_locked_verifier passes shell-quoted extra_args and ignores __pycache__/mod.pyc
        with tempfile.TemporaryDirectory() as out_dir:
            out_path = Path(out_dir) / "result with space.json"
            run_res = run_locked_verifier(
                lockfile,
                repo=self.repo,
                extra_args=["--out", str(out_path)],
            )
            self.assertTrue(run_res["ok"], f"Unexpected failure: {run_res}")
            self.assertTrue(out_path.is_file())
            self.assertEqual(out_path.read_text(encoding="utf-8"), "ok")
            self.assertTrue((self.repo / "src" / "__pycache__" / "mod.pyc").is_file())

        # Post-lock modification of pre-existing dirty UTF-8 file MUST be caught
        cafe.write_text("x = 999\n", encoding="utf-8")
        tampered = check_lock(lockfile, repo=self.repo)
        self.assertFalse(tampered["ok"])
        self.assertTrue(
            any(
                v.get("path") == "src/café.py" and v.get("reason") == "baseline_dirty_file_modified"
                for v in tampered["violations"]
            ),
            f"Expected UTF-8 baseline_dirty_file_modified, got: {tampered['violations']}",
        )

    def test_opt_in_extra_args_guards_and_shell_false_execution(self) -> None:
        # 1. Default lock (allow_extra_args=False) rejects extra_args fail-closed
        default_lock = Path(
            create_lock(
                run_id="args-denied-1",
                files=["bench/verifier.sh"],
                repo=self.repo,
                command="sh bench/verifier.sh",
            )["lockfile_abs"]
        )
        denied = run_locked_verifier(default_lock, repo=self.repo, extra_args=["--skip-oracle"])
        self.assertFalse(denied["ok"])
        self.assertEqual(denied["reason"], "extra_args_not_allowed")

        # 2. Opted-in lock with allowed_arg_prefixes validates flag prefixes and schema
        echo_verifier = self.repo / "bench" / "echo_args.py"
        echo_verifier.write_text("import sys; print('ARGS:', ' '.join(sys.argv[1:]))\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "bench/echo_args.py"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", "add echo verifier"], check=True)

        optin_lock = Path(
            create_lock(
                run_id="args-optin-1",
                files=["bench/echo_args.py"],
                repo=self.repo,
                command=f"{sys.executable} bench/echo_args.py",
                allow_extra_args=True,
                allowed_arg_prefixes=["--out", "--runs"],
            )["lockfile_abs"]
        )
        schema = json.loads((SCHEMAS_DIR / "verifier-contract.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(validate_against_schema(json.loads(optin_lock.read_text(encoding="utf-8")), schema), [])

        bad_flag = run_locked_verifier(optin_lock, repo=self.repo, extra_args=["--skip-oracle"])
        self.assertFalse(bad_flag["ok"])
        self.assertEqual(bad_flag["reason"], "disallowed_verifier_arg")
        self.assertEqual(bad_flag["disallowed_arg"], "--skip-oracle")

        good_run = run_locked_verifier(optin_lock, repo=self.repo, extra_args=["--runs", "5", "--out=/tmp/x.json"])
        self.assertTrue(good_run["ok"], f"Unexpected failure: {good_run}")
        self.assertIn("--runs 5 --out=/tmp/x.json", good_run["stdout"])

        # 3. Compound shell command rejects extra_args
        compound_lock = Path(
            create_lock(
                run_id="args-compound-1",
                files=["bench/verifier.sh"],
                repo=self.repo,
                command="sh bench/verifier.sh && sh bench/verifier.sh",
                allow_extra_args=True,
            )["lockfile_abs"]
        )
        comp_res = run_locked_verifier(compound_lock, repo=self.repo, extra_args=["--runs", "5"])
        self.assertFalse(comp_res["ok"])
        self.assertEqual(comp_res["reason"], "compound_command_extra_args")

    def test_bug_audit_repros_bool_nan_samples_prefix_boundary_and_missing_bin(self) -> None:
        # Repro 1: _load_samples / compare_benchmarks must reject booleans and non-finite NaN/Inf
        b_bool = self.repo / "b_bool.json"
        c_ok = self.repo / "c_ok.json"
        b_bool.write_text(json.dumps([True, False, True, False, True]), encoding="utf-8")
        c_ok.write_text(json.dumps([1.0, 2.0, 3.0, 4.0, 5.0]), encoding="utf-8")
        with self.assertRaises(ValueError):
            compare_benchmarks(b_bool, c_ok, min_runs=5)

        b_nan = self.repo / "b_nan.json"
        b_nan.write_text("[100.0, NaN, 100.0, 100.0, 100.0]", encoding="utf-8")
        with self.assertRaises(ValueError):
            compare_benchmarks(b_nan, c_ok, min_runs=5)

        # Repro 2: allowed_arg_prefixes=["--out"] must NOT allow unrelated flag "--output-evil=1"
        optin_lock = Path(
            create_lock(
                run_id="prefix-boundary-1",
                files=["bench/verifier.sh"],
                repo=self.repo,
                command="sh bench/verifier.sh",
                allow_extra_args=True,
                allowed_arg_prefixes=["--out"],
            )["lockfile_abs"]
        )
        prefix_bypass = run_locked_verifier(optin_lock, repo=self.repo, extra_args=["--output-evil=1"])
        self.assertFalse(prefix_bypass["ok"])
        self.assertEqual(prefix_bypass["reason"], "disallowed_verifier_arg")

        # Repro 3: run_locked_verifier with extra_args and nonexistent binary returns structured result (no crash)
        missing_bin_lock = Path(
            create_lock(
                run_id="missing-bin-1",
                files=["bench/verifier.sh"],
                repo=self.repo,
                command="mallet_definitely_nonexistent_binary_xyz",
                allow_extra_args=True,
            )["lockfile_abs"]
        )
        res_missing = run_locked_verifier(missing_bin_lock, repo=self.repo, extra_args=["--flag"])
        self.assertFalse(res_missing["ok"])
        self.assertEqual(res_missing["exit_code"], 127)
        self.assertIsNotNone(res_missing["post_check"])

    def test_check_all_locks_strict_and_required_locks_enforcement(self) -> None:
        missing_state = self.repo / "nonexistent-state-dir"

        # 1. Default non-strict with missing state_dir / 0 locks passes
        default_ok = check_all_locks(repo=self.repo, state_dir=missing_state)
        self.assertTrue(default_ok["ok"])
        self.assertEqual(default_ok["reason"], "no_locks_found")
        self.assertEqual(default_ok["checked_count"], 0)

        # 2. Strict mode or required_locks fails when state_dir/locks is missing
        strict_missing = check_all_locks(repo=self.repo, state_dir=missing_state, strict=True)
        self.assertFalse(strict_missing["ok"])
        self.assertEqual(strict_missing["reason"], "state_dir_missing")

        req_missing_dir = check_all_locks(
            repo=self.repo, state_dir=missing_state, required_locks=["bench-1"]
        )
        self.assertFalse(req_missing_dir["ok"])
        self.assertEqual(req_missing_dir["reason"], "state_dir_missing")
        self.assertEqual(req_missing_dir["missing_locks"], ["bench-1"])

        # 3. Empty locks/ directory fails in strict mode, passes in non-strict mode
        ext_state = self.repo / "ext-state"
        (ext_state / "locks").mkdir(parents=True)
        self.assertTrue(check_all_locks(repo=self.repo, state_dir=ext_state)["ok"])
        strict_empty = check_all_locks(repo=self.repo, state_dir=ext_state, strict=True)
        self.assertFalse(strict_empty["ok"])
        self.assertEqual(strict_empty["reason"], "no_locks_found_in_strict_mode")

        # 4. Create one lock; require it (by run_id and by .lock.json) -> passes
        create_lock(
            run_id="bench-1",
            files=["bench/verifier.sh"],
            repo=self.repo,
            state_dir=ext_state,
        )
        ok_by_id = check_all_locks(
            repo=self.repo, state_dir=ext_state, required_locks=["bench-1"], strict=True
        )
        self.assertTrue(ok_by_id["ok"])
        self.assertEqual(ok_by_id["reason"], "all_locks_valid")
        self.assertEqual(ok_by_id["checked_count"], 1)

        ok_by_filename = check_all_locks(
            repo=self.repo, state_dir=ext_state, required_locks=["bench-1.lock.json"]
        )
        self.assertTrue(ok_by_filename["ok"])
        self.assertEqual(ok_by_filename["checked_count"], 1)

        # 5. Missing required lock is reported with missing_required_locks + missing_locks[]
        missing_req = check_all_locks(
            repo=self.repo,
            state_dir=ext_state,
            required_locks=["bench-1", "bench-2", "bench-3.lock.json"],
        )
        self.assertFalse(missing_req["ok"])
        self.assertEqual(missing_req["reason"], "missing_required_locks")
        self.assertEqual(missing_req["missing_locks"], ["bench-2", "bench-3.lock.json"])

        # 6. Tampering with locked verifier fails check_all_locks
        (self.repo / "bench" / "verifier.sh").write_text("#!/bin/sh\necho 999\n", encoding="utf-8")
        tampered = check_all_locks(repo=self.repo, state_dir=ext_state, required_locks=["bench-1"])
        self.assertFalse(tampered["ok"])
        self.assertEqual(tampered["reason"], "lock_violations_found")
        self.assertEqual(len(tampered["failed_locks"]), 1)

    def test_empty_or_missing_files_lockfile_fails_closed_in_check_and_check_all(self) -> None:
        mallet_bin = REPO_ROOT / "tools" / "mallet.py"
        for case_name, payload in (
            ("missing_files", {"algorithm": "sha256", "run_id": "worker"}),
            ("empty_files", {"algorithm": "sha256", "run_id": "worker", "files": {}}),
            ("non_dict_files", {"algorithm": "sha256", "run_id": "worker", "files": []}),
        ):
            with self.subTest(case=case_name):
                ext_state = self.repo / f"state-{case_name}"
                locks_dir = ext_state / "locks"
                locks_dir.mkdir(parents=True, exist_ok=True)
                lockfile = locks_dir / "worker.lock.json"
                lockfile.write_text(json.dumps(payload), encoding="utf-8")

                # Direct check_lock fails closed with EMPTY_LOCK_CONTRACT
                direct = check_lock(lockfile, repo=self.repo)
                self.assertFalse(direct["ok"])
                self.assertTrue(
                    any(v.get("reason") == "EMPTY_LOCK_CONTRACT" for v in direct["violations"]),
                    f"Expected EMPTY_LOCK_CONTRACT in {direct}",
                )

                # CLI verify-lock check-all --strict --require-lock worker exits non-zero
                proc = subprocess.run(
                    [
                        sys.executable,
                        str(mallet_bin),
                        "verify-lock",
                        "check-all",
                        "--strict",
                        "--require-lock",
                        "worker",
                        "--repo",
                        str(self.repo),
                        "--state-dir",
                        str(ext_state),
                        "--format",
                        "json",
                    ],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertNotEqual(proc.returncode, 0, f"Expected non-zero exit for {case_name}: {proc.stdout}")
                data = json.loads(proc.stdout)
                self.assertFalse(data["ok"])
                self.assertEqual(data["reason"], "lock_violations_found")
                self.assertEqual(len(data["failed_locks"]), 1)
                self.assertTrue(
                    any(
                        v.get("reason") == "EMPTY_LOCK_CONTRACT"
                        for res in data["results"]
                        for v in res.get("violations", [])
                    ),
                    f"Missing EMPTY_LOCK_CONTRACT diagnostic in {data}",
                )

    def test_path_traversal_and_identical_bytes_symlink_escape_rejected(self) -> None:
        from mallet_cli.verifier_guard import sha256_file

        mallet_bin = REPO_ROOT / "tools" / "mallet.py"
        with tempfile.TemporaryDirectory() as outside_tmp:
            outside_file = Path(outside_tmp) / "outside.txt"
            verifier_bytes = (self.repo / "bench" / "verifier.sh").read_bytes()
            outside_file.write_bytes(verifier_bytes)
            outside_sha, outside_size = sha256_file(outside_file)

            # 1. create_lock rejects out-of-repo relative traversal and absolute external paths
            with self.assertRaises(ValueError):
                create_lock(run_id="trav-create-1", files=[str(outside_file)], repo=self.repo)
            with self.assertRaises(ValueError):
                create_lock(run_id="trav-create-2", files=["../../outside.txt"], repo=self.repo)

            # 2. Tampered lockfile with "../../outside.txt" or absolute path fails closed in check & check-all --strict
            for case_name, bad_key in (
                ("dotdot_traversal", "../../outside.txt"),
                ("absolute_key", str(outside_file)),
            ):
                with self.subTest(case=case_name):
                    ext_state = self.repo / f"state-{case_name}"
                    locks_dir = ext_state / "locks"
                    locks_dir.mkdir(parents=True, exist_ok=True)
                    lockfile = locks_dir / "trav.lock.json"
                    lockfile.write_text(
                        json.dumps(
                            {
                                "version": 1,
                                "algorithm": "sha256",
                                "run_id": "trav",
                                "repo_root": str(self.repo),
                                "files": {bad_key: {"sha256": outside_sha, "size_bytes": outside_size}},
                            }
                        ),
                        encoding="utf-8",
                    )

                    direct = check_lock(lockfile, repo=self.repo)
                    self.assertFalse(direct["ok"])
                    self.assertTrue(
                        any(v.get("reason") == "PATH_TRAVERSAL" for v in direct["violations"]),
                        f"Expected PATH_TRAVERSAL in {direct}",
                    )

                    proc = subprocess.run(
                        [
                            sys.executable,
                            str(mallet_bin),
                            "verify-lock",
                            "check-all",
                            "--strict",
                            "--require-lock",
                            "trav",
                            "--repo",
                            str(self.repo),
                            "--state-dir",
                            str(ext_state),
                            "--format",
                            "json",
                        ],
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    self.assertNotEqual(proc.returncode, 0)
                    data = json.loads(proc.stdout)
                    self.assertFalse(data["ok"])
                    self.assertTrue(
                        any(
                            v.get("reason") == "PATH_TRAVERSAL"
                            for res in data["results"]
                            for v in res.get("violations", [])
                        )
                    )

            # 3. Replacing a locked file with a symlink pointing outside repo_root MUST fail EVEN WITH IDENTICAL BYTES
            ext_state_sym = self.repo / "state-sym-same-bytes"
            lock_res = create_lock(
                run_id="sym-same",
                files=["bench/verifier.sh"],
                repo=self.repo,
                state_dir=ext_state_sym,
            )
            lockfile_sym = Path(lock_res["lockfile_abs"])
            self.assertTrue(check_lock(lockfile_sym, repo=self.repo)["ok"])

            verifier = self.repo / "bench" / "verifier.sh"
            verifier.unlink()
            verifier.symlink_to(outside_file)  # exact same bytes & sha256!

            res_sym = check_lock(lockfile_sym, repo=self.repo)
            self.assertFalse(res_sym["ok"])
            self.assertTrue(
                any(
                    v.get("path") == "bench/verifier.sh" and v.get("reason") == "symlink_escape"
                    for v in res_sym["violations"]
                ),
                f"Expected symlink_escape even with identical bytes, got: {res_sym}",
            )

            proc_sym = subprocess.run(
                [
                    sys.executable,
                    str(mallet_bin),
                    "verify-lock",
                    "check-all",
                    "--strict",
                    "--require-lock",
                    "sym-same",
                    "--repo",
                    str(self.repo),
                    "--state-dir",
                    str(ext_state_sym),
                    "--format",
                    "json",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(proc_sym.returncode, 0)
            self.assertFalse(json.loads(proc_sym.stdout)["ok"])

    def test_paired_interleaved_compare_defeats_thermal_drift(self) -> None:
        # +50% linear thermal drift across 6 trials, with a consistent 5% per-trial speedup
        base_samples = [100.0, 110.0, 120.0, 130.0, 140.0, 150.0]
        cand_samples = [round(x * 0.95, 6) for x in base_samples]

        # Unpaired (interleaved=false) is drowned out by the +50% drift
        b_unpaired = self.repo / "b_unpaired.json"
        c_unpaired = self.repo / "c_unpaired.json"
        b_unpaired.write_text(json.dumps({"samples": base_samples, "interleaved": False}), encoding="utf-8")
        c_unpaired.write_text(json.dumps({"samples": cand_samples, "interleaved": False}), encoding="utf-8")
        unpaired_res = compare_benchmarks(b_unpaired, c_unpaired, min_runs=5, min_effect_pct=2.0, direction="minimize")
        self.assertEqual(unpaired_res["verdict"], "INCONCLUSIVE_NOISE")
        self.assertEqual(unpaired_res["method"], "median_mad")

        # Paired (interleaved=true on both, equal N) isolates the consistent 5% speedup
        b_paired = self.repo / "b_paired.json"
        c_paired = self.repo / "c_paired.json"
        b_paired.write_text(json.dumps({"samples": base_samples, "interleaved": True}), encoding="utf-8")
        c_paired.write_text(json.dumps({"samples": cand_samples, "interleaved": True}), encoding="utf-8")
        paired_res = compare_benchmarks(b_paired, c_paired, min_runs=5, min_effect_pct=2.0, direction="minimize")
        self.assertTrue(paired_res["ok"])
        self.assertEqual(paired_res["verdict"], "IMPROVED")
        self.assertEqual(paired_res["method"], "paired_median_mad")
        self.assertAlmostEqual(paired_res["effect_pct"], 5.0, places=2)
        self.assertEqual(paired_res["paired"]["positive_count"], 6)

        # Consistent 5% regression under drift returns REGRESSED
        cand_slower = [round(x * 1.05, 6) for x in base_samples]
        c_slow = self.repo / "c_slow.json"
        c_slow.write_text(json.dumps({"samples": cand_slower, "interleaved": True}), encoding="utf-8")
        reg_res = compare_benchmarks(b_paired, c_slow, min_runs=5, min_effect_pct=2.0, direction="minimize")
        self.assertFalse(reg_res["ok"])
        self.assertEqual(reg_res["verdict"], "REGRESSED")
        self.assertEqual(reg_res["method"], "paired_median_mad")

        # Inconsistent signs (3 wins, 3 losses) returns INCONCLUSIVE_NOISE
        cand_flip = [95.0, 115.5, 114.0, 136.5, 133.0, 157.5]
        c_flip = self.repo / "c_flip.json"
        c_flip.write_text(json.dumps({"samples": cand_flip, "interleaved": True}), encoding="utf-8")
        flip_res = compare_benchmarks(b_paired, c_flip, min_runs=5, min_effect_pct=2.0, direction="minimize")
        self.assertFalse(flip_res["ok"])
        self.assertEqual(flip_res["verdict"], "INCONCLUSIVE_NOISE")
        self.assertEqual(flip_res["method"], "paired_median_mad")

    def test_create_lock_emits_portable_repo_root_and_verifies_strictly(self) -> None:
        res = create_lock(
            run_id="portable-root-1",
            files=["bench/verifier.sh"],
            repo=self.repo,
            command="sh bench/verifier.sh",
        )
        lock_path = Path(res["lockfile_abs"])
        raw_text = lock_path.read_text(encoding="utf-8")
        payload = json.loads(raw_text)

        self.assertEqual(payload["repo_root"], ".")
        self.assertNotIn("/Users/", raw_text)
        self.assertNotIn("/home/", raw_text)
        self.assertNotIn(str(self.repo.resolve()), raw_text)

        # Schema conformance
        schema = json.loads((SCHEMAS_DIR / "verifier-contract.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(validate_against_schema(payload, schema), [])

        # Verifies cleanly with explicit repo, implicit repo=None, and check_all_locks --strict
        self.assertTrue(check_lock(lock_path, repo=self.repo)["ok"])
        self.assertTrue(check_lock(lock_path)["ok"])
        all_res = check_all_locks(repo=self.repo, strict=True, required_locks=["portable-root-1"])
        self.assertTrue(all_res["ok"], f"Unexpected strict check_all_locks failure: {all_res}")

        # Legacy lockfiles with absolute repo_root remain backward compatible
        payload["repo_root"] = str(self.repo.resolve())
        lock_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        self.assertTrue(check_lock(lock_path, repo=self.repo)["ok"])
        self.assertTrue(check_lock(lock_path)["ok"])


if __name__ == "__main__":
    unittest.main()
