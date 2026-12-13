"""Regression tests for Mallet shell integration adapters and ralph-loop.sh env fallbacks."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.test_wrappers import (
    MALLET_BIN,
    RALPH_LOOP_SH,
    REPO_ROOT,
    SHELL_ADAPTERS,
    _base_env,
    _init_synthetic_repo,
)


class WrapperIntegrationAdapterTests(unittest.TestCase):
    """Verify strategy-lens parity and env fallbacks across shell integration adapters."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmpdir = tempfile.TemporaryDirectory(prefix="mallet-wrappers-int-test-")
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

    def test_run_mallet_swarm_pulse_and_goal_loop_dry_run(self) -> None:
        swarm_launcher = REPO_ROOT / "integrations" / "swarm" / "run-mallet-swarm.sh"
        self.assertTrue(swarm_launcher.is_file(), f"Missing launcher: {swarm_launcher}")
        syn = subprocess.run(["bash", "-n", str(swarm_launcher)], capture_output=True, text=True)
        self.assertEqual(syn.returncode, 0, msg=syn.stderr)

        res = subprocess.run(
            [
                str(swarm_launcher),
                "--repo",
                str(self.repo_dir),
                "--state-dir",
                str(self.state_dir),
                "--ambition",
                "standard",
                "--strategy",
                "hardening",
                "--workers",
                "2",
                "--dry-run",
            ],
            capture_output=True,
            text=True,
            env=_base_env(),
        )
        self.assertEqual(res.returncode, 0, msg=f"stderr:\n{res.stderr}\nstdout:\n{res.stdout}")
        self.assertIn("skills/mallet-goal-loop/SKILL.md", res.stdout)
        self.assertIn("Mallet Pulse", res.stdout)
        self.assertIn("lens=security", res.stdout)


if __name__ == "__main__":
    unittest.main()
