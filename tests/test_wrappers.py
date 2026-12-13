"""Regression tests for Mallet loop wrappers and shell/Python integration adapters."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
MALLET_BIN = REPO_ROOT / "tools" / "mallet.py"
GENERIC_LOOP = REPO_ROOT / "integrations" / "generic" / "run-mallet-loop.py"
RALPH_LOOP_SH = REPO_ROOT / "templates" / "loops" / "ralph-loop.sh"
PRE_PUSH_HOOK = REPO_ROOT / "templates" / "ci" / "pre-push-mallet.sh"
SHELL_ADAPTERS = (
    REPO_ROOT / "integrations" / "claude-code" / "run-mallet-ralph.sh",
    REPO_ROOT / "integrations" / "gemini-cli" / "run-mallet-ralph.sh",
    REPO_ROOT / "integrations" / "codex" / "run-mallet-astra.sh",
    REPO_ROOT / "integrations" / "swarm" / "dispatch-workers.sh",
)
ALL_SHELL_SCRIPTS = (RALPH_LOOP_SH, PRE_PUSH_HOOK, *SHELL_ADAPTERS)

_CLEAN_ENV_KEYS = (
    "LENS",
    "LENSES",
    "MALLET_LENS",
    "MALLET_LENSES",
    "MALLET_AMBITION",
    "MALLET_STRATEGY",
    "MALLET_OWNER",
    "MALLET_STATE_DIR",
    "MALLET_REQUIRED_LOCKS",
    "TARGET_REPO",
    "AGENT_CMD",
    "MODE",
)


def _base_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in _CLEAN_ENV_KEYS}
    env["MALLET_BIN"] = str(MALLET_BIN)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if extra:
        env.update(extra)
    return env


def _init_synthetic_repo(repo_dir: Path) -> None:
    """Create a small deterministic Git repo with a 3-owner CODEOWNERS file."""
    subprocess.run(["git", "init", "-q"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.name", "Mallet Test"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.email", "mallet@example.com"], cwd=repo_dir, check=True)

    (repo_dir / ".github").mkdir(parents=True, exist_ok=True)
    (repo_dir / ".github" / "CODEOWNERS").write_text(
        "/alpha/ @team-a\n/beta/ @team-b\n/gamma/ @team-c\n",
        encoding="utf-8",
    )
    for folder, fname in (("alpha", "a.py"), ("beta", "b.py"), ("gamma", "c.py")):
        (repo_dir / folder).mkdir(parents=True, exist_ok=True)
        (repo_dir / folder / fname).write_text(
            f"def run_{folder}():\n    return '{folder}'\n",
            encoding="utf-8",
        )

    subprocess.run(["git", "add", "."], cwd=repo_dir, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "initial commit"], cwd=repo_dir, check=True)


class WrapperParityTests(unittest.TestCase):
    """Verify strategy-lens parity, CODEOWNERS multi-owner scoping, env fallbacks, and bash syntax."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmpdir = tempfile.TemporaryDirectory(prefix="mallet-wrappers-test-")
        base = Path(cls._tmpdir.name)
        cls.repo_dir = base / "repo"
        cls.state_dir = base / "state"
        cls.repo_dir.mkdir(parents=True, exist_ok=True)
        cls.state_dir.mkdir(parents=True, exist_ok=True)
        _init_synthetic_repo(cls.repo_dir)
        subprocess.run(
            [
                sys.executable,
                str(MALLET_BIN),
                "init",
                "--repo",
                str(cls.repo_dir),
                "--state-dir",
                str(cls.state_dir),
            ],
            check=True,
            capture_output=True,
            text=True,
            env=_base_env(),
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmpdir.cleanup()

    def test_all_shell_scripts_executable_and_pass_bash_n(self) -> None:
        for script in ALL_SHELL_SCRIPTS:
            with self.subTest(script=script.relative_to(REPO_ROOT)):
                self.assertTrue(script.is_file(), f"Missing script: {script}")
                self.assertTrue(os.access(script, os.X_OK), f"Script is not executable: {script}")
                res = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
                self.assertEqual(res.returncode, 0, msg=f"bash -n failed for {script}:\n{res.stderr}")

    def test_generic_loop_strategy_selects_security_and_explicit_lens_wins(self) -> None:
        # Without --lens: --strategy hardening selects security
        res_strat = subprocess.run(
            [
                sys.executable,
                str(GENERIC_LOOP),
                "--repo",
                str(self.repo_dir),
                "--state-dir",
                str(self.state_dir),
                "--ambition",
                "standard",
                "--strategy",
                "hardening",
                "--dry-run",
            ],
            capture_output=True,
            text=True,
            env=_base_env(),
        )
        self.assertEqual(res_strat.returncode, 0, msg=res_strat.stderr)
        self.assertIn("lens=security", res_strat.stdout)
        self.assertIn("ambition=standard, strategy=hardening", res_strat.stdout)

        # With explicit --lens bug-audit: explicit lens stays authoritative
        res_explicit = subprocess.run(
            [
                sys.executable,
                str(GENERIC_LOOP),
                "--repo",
                str(self.repo_dir),
                "--state-dir",
                str(self.state_dir),
                "--ambition",
                "standard",
                "--strategy",
                "hardening",
                "--lens",
                "bug-audit",
                "--dry-run",
            ],
            capture_output=True,
            text=True,
            env=_base_env(),
        )
        self.assertEqual(res_explicit.returncode, 0, msg=res_explicit.stderr)
        self.assertIn("lens=bug-audit", res_explicit.stdout)

    def test_generic_loop_multi_owner_codeowners_scoping(self) -> None:
        res = subprocess.run(
            [
                sys.executable,
                str(GENERIC_LOOP),
                "--repo",
                str(self.repo_dir),
                "--state-dir",
                str(self.state_dir),
                "--ambition",
                "standard",
                "--owner",
                "@team-a",
                "--owner",
                "@team-b",
                "--dry-run",
            ],
            capture_output=True,
            text=True,
            env=_base_env(),
        )
        self.assertEqual(res.returncode, 0, msg=res.stderr)
        self.assertIn("owners=@team-a,@team-b", res.stdout)
        self.assertIn("- `alpha/a.py`", res.stdout)
        self.assertIn("- `beta/b.py`", res.stdout)
        self.assertNotIn("gamma/c.py", res.stdout)

    def test_generic_loop_env_var_fallbacks(self) -> None:
        env = _base_env(
            {
                "MALLET_AMBITION": "standard",
                "MALLET_STRATEGY": "hardening",
                "MALLET_OWNER": "@team-a,@team-b",
            }
        )
        res = subprocess.run(
            [
                sys.executable,
                str(GENERIC_LOOP),
                "--repo",
                str(self.repo_dir),
                "--state-dir",
                str(self.state_dir),
                "--dry-run",
            ],
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertEqual(res.returncode, 0, msg=res.stderr)
        self.assertIn("lens=security", res.stdout)
        self.assertIn("ambition=standard, strategy=hardening, owners=@team-a,@team-b", res.stdout)
        self.assertIn("- `alpha/a.py`", res.stdout)
        self.assertIn("- `beta/b.py`", res.stdout)
        self.assertNotIn("gamma/c.py", res.stdout)

    def test_shell_adapters_strategy_lens_parity_and_explicit_override(self) -> None:
        def _run_cmd(cmd: list[str]) -> subprocess.CompletedProcess[str]:
            return subprocess.run(cmd, capture_output=True, text=True, env=_base_env())

        with ThreadPoolExecutor(max_workers=len(SHELL_ADAPTERS) * 2) as pool:
            jobs = []
            for script in SHELL_ADAPTERS:
                rel = str(script.relative_to(REPO_ROOT))
                f_strat = pool.submit(
                    _run_cmd,
                    [
                        str(script),
                        "--repo",
                        str(self.repo_dir),
                        "--state-dir",
                        str(self.state_dir),
                        "--ambition",
                        "standard",
                        "--strategy",
                        "hardening",
                        "--dry-run",
                    ],
                )
                f_explicit = pool.submit(
                    _run_cmd,
                    [
                        str(script),
                        "--repo",
                        str(self.repo_dir),
                        "--state-dir",
                        str(self.state_dir),
                        "--ambition",
                        "standard",
                        "--strategy",
                        "hardening",
                        "--lens",
                        "bug-audit",
                        "--dry-run",
                    ],
                )
                jobs.append((rel, f_strat, f_explicit))
            results = [(rel, fs.result(), fe.result()) for rel, fs, fe in jobs]

        for rel, res_strat, res_explicit in results:
            with self.subTest(script=rel):
                self.assertEqual(res_strat.returncode, 0, msg=f"{rel} stderr:\n{res_strat.stderr}")
                self.assertIn("lens=security", res_strat.stdout, msg=f"{rel} stdout:\n{res_strat.stdout}")
                self.assertEqual(res_explicit.returncode, 0, msg=f"{rel} stderr:\n{res_explicit.stderr}")
                self.assertIn("lens=bug-audit", res_explicit.stdout, msg=f"{rel} stdout:\n{res_explicit.stdout}")

    def test_shell_adapters_and_ralph_loop_env_fallbacks(self) -> None:
        env = _base_env(
            {
                "TARGET_REPO": str(self.repo_dir),
                "MALLET_STATE_DIR": str(self.state_dir),
                "MALLET_AMBITION": "standard",
                "MALLET_STRATEGY": "hardening",
                "MALLET_OWNER": "@team-a,@team-b",
            }
        )
        env_explicit = dict(env)
        env_explicit["LENS"] = "bug-audit"

        def _run_cmd(cmd: list[str], run_env: dict[str, str]) -> subprocess.CompletedProcess[str]:
            return subprocess.run(cmd, capture_output=True, text=True, env=run_env)

        with ThreadPoolExecutor(max_workers=6) as pool:
            f_ralph = pool.submit(_run_cmd, [str(RALPH_LOOP_SH)], env)
            f_ralph_expl = pool.submit(_run_cmd, [str(RALPH_LOOP_SH)], env_explicit)
            adapter_futures = [
                (str(script.relative_to(REPO_ROOT)), pool.submit(_run_cmd, [str(script), "--dry-run"], env))
                for script in SHELL_ADAPTERS
            ]
            res_ralph = f_ralph.result()
            res_ralph_expl = f_ralph_expl.result()
            adapter_results = [(rel, fut.result()) for rel, fut in adapter_futures]

        # templates/loops/ralph-loop.sh (dry-run when AGENT_CMD is unset)
        self.assertEqual(res_ralph.returncode, 0, msg=res_ralph.stderr)
        self.assertIn("lens=security", res_ralph.stdout)
        self.assertIn('"alpha/a.py"', res_ralph.stdout)
        self.assertIn('"beta/b.py"', res_ralph.stdout)
        self.assertNotIn("gamma/c.py", res_ralph.stdout)

        # Explicit LENS env var stays authoritative in ralph-loop.sh
        self.assertEqual(res_ralph_expl.returncode, 0, msg=res_ralph_expl.stderr)
        self.assertIn("lens=bug-audit", res_ralph_expl.stdout)

        # All 4 integration shell adapters honor MALLET_AMBITION / MALLET_STRATEGY / MALLET_OWNER
        for rel, res in adapter_results:
            with self.subTest(script=rel):
                self.assertEqual(res.returncode, 0, msg=f"{rel} stderr:\n{res.stderr}")
                self.assertIn("lens=security", res.stdout, msg=f"{rel} stdout:\n{res.stdout}")
                self.assertNotIn("gamma/c.py", res.stdout, msg=f"{rel} stdout:\n{res.stdout}")

    def test_pre_push_hook_privacy_guard_and_required_locks(self) -> None:
        with tempfile.TemporaryDirectory(prefix="mallet-prepush-test-") as tmp:
            base = Path(tmp)
            repo = base / "repo"
            state = base / "state"
            repo.mkdir()
            state.mkdir()
            _init_synthetic_repo(repo)

            subprocess.run(
                [sys.executable, str(MALLET_BIN), "init", "--repo", str(repo), "--state-dir", str(state)],
                check=True,
                capture_output=True,
                text=True,
                env=_base_env(),
            )
            # Create a valid verifier lock on alpha/a.py
            subprocess.run(
                [
                    sys.executable,
                    str(MALLET_BIN),
                    "verify-lock",
                    "create",
                    "--run-id",
                    "eval-lock",
                    "alpha/a.py",
                    "--repo",
                    str(repo),
                    "--state-dir",
                    str(state),
                ],
                check=True,
                capture_output=True,
                text=True,
                env=_base_env(),
            )

            # Commit with portable state:// trailer -> hook passes with MALLET_REQUIRED_LOCKS=eval-lock
            (repo / "beta" / "b.py").write_text("def run_beta():\n    return 'beta-v2'\n", encoding="utf-8")
            subprocess.run(["git", "add", "beta/b.py"], cwd=repo, check=True)
            subprocess.run(
                [
                    "git",
                    "commit",
                    "-q",
                    "-m",
                    "audit beta\n\nMallet-Audited-Manifest: state://audits/bug-audit-1.json",
                ],
                cwd=repo,
                check=True,
            )

            ok_env = _base_env({"MALLET_STATE_DIR": str(state), "MALLET_REQUIRED_LOCKS": "eval-lock"})
            res_ok = subprocess.run(
                ["bash", str(PRE_PUSH_HOOK)],
                cwd=repo,
                capture_output=True,
                text=True,
                env=ok_env,
            )
            self.assertEqual(res_ok.returncode, 0, msg=f"stderr:\n{res_ok.stderr}\nstdout:\n{res_ok.stdout}")

            # Missing required lock in MALLET_REQUIRED_LOCKS -> fail-closed
            missing_env = _base_env(
                {"MALLET_STATE_DIR": str(state), "MALLET_REQUIRED_LOCKS": "eval-lock, missing-lock"}
            )
            res_missing = subprocess.run(
                ["bash", str(PRE_PUSH_HOOK)],
                cwd=repo,
                capture_output=True,
                text=True,
                env=missing_env,
            )
            self.assertNotEqual(res_missing.returncode, 0)

            # Commit with leaked /Users/alice/... trailer -> blocked by privacy guard
            (repo / "gamma" / "c.py").write_text("def run_gamma():\n    return 'gamma-v2'\n", encoding="utf-8")
            subprocess.run(["git", "add", "gamma/c.py"], cwd=repo, check=True)
            subprocess.run(
                [
                    "git",
                    "commit",
                    "-q",
                    "-m",
                    "leaked path\n\nMallet-Audited-Manifest: /Users/alice/work/state/audits/bug-audit-2.json",
                ],
                cwd=repo,
                check=True,
            )

            res_leak = subprocess.run(
                ["bash", str(PRE_PUSH_HOOK)],
                cwd=repo,
                capture_output=True,
                text=True,
                env=ok_env,
            )
            self.assertNotEqual(res_leak.returncode, 0)
            self.assertIn("state://", res_leak.stderr)
            self.assertIn("/Users/alice/", res_leak.stderr)


if __name__ == "__main__":
    unittest.main()
