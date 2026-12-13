"""Unit and dogfood tests for the 3-axis portfolio controller and S-curve jump protocol."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from mallet_cli.git_audit import init_repo
from mallet_cli.meta_compounding import record_telemetry_event
from mallet_cli.portfolio import allocate_portfolio


def _git(repo: Path, *args: str, ts: int | None = None) -> None:
    env = dict(os.environ)
    if ts is not None:
        stamp = f"{ts} +0000"
        env["GIT_AUTHOR_DATE"] = stamp
        env["GIT_COMMITTER_DATE"] = stamp
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, env=env)
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr}")


def _make_git_repo(tmp: Path) -> Path:
    repo = tmp / "repo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test User")
    return repo


class TestPortfolioController(unittest.TestCase):
    def _assert_sums_to_100(self, alloc: dict) -> None:
        total = alloc["exploit_pct"] + alloc["explore_pct"] + alloc["compound_pct"]
        self.assertAlmostEqual(total, 100.0, places=2)
        for key in ("exploit_pct", "explore_pct", "compound_pct"):
            self.assertGreaterEqual(alloc[key], 0.0)
            self.assertLessEqual(alloc[key], 100.0)

    def test_foothill_thin_substrate_boosts_compounding(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = _make_git_repo(Path(td))
            state_dir = Path(td) / "state"
            init_repo(repo, state_dir=state_dir)
            (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
            _git(repo, "add", "app.py")
            _git(repo, "commit", "-m", "chore: init", ts=1700000000)

            res = allocate_portfolio(repo, state_dir=state_dir)
            self._assert_sums_to_100(res["allocation"])
            self.assertEqual(res["recommended_axis"], "compound")
            self.assertFalse(res["s_curve_jump"]["needed"])
            self.assertGreaterEqual(res["allocation"]["compound_pct"], 40.0)
            self.assertEqual(res["substrate_readiness"]["active_playbooks"], 0)
            self.assertFalse(res["substrate_readiness"]["has_repo_graph"])

    def test_superlinear_ascent_favors_exploit(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = _make_git_repo(Path(td))
            state_dir = Path(td) / "state"
            init_repo(repo, state_dir=state_dir)
            for n in range(1, 6):
                record_telemetry_event(
                    repo,
                    campaign_id="camp-fast",
                    lens="architecture",
                    verified_win=True,
                    first_pass=True,
                    wall_clock_sec=100.0 * (n ** -0.5),
                    substrate_hits=["compounding/wrights-law-and-s-curve-dynamics"],
                    state_dir=state_dir,
                )

            res = allocate_portfolio(repo, ambition="high", state_dir=state_dir)
            self._assert_sums_to_100(res["allocation"])
            self.assertEqual(res["s_curve_phase"], "superlinear_ascent")
            self.assertEqual(res["recommended_axis"], "exploit")
            self.assertFalse(res["s_curve_jump"]["needed"])
            self.assertGreater(res["allocation"]["exploit_pct"], res["allocation"]["explore_pct"])
            self.assertGreater(res["allocation"]["exploit_pct"], res["allocation"]["compound_pct"])
            self.assertEqual(res["fpar_pct"], 100.0)
            self.assertEqual(res["substrate_leverage_ratio"], 1.0)

    def test_regressing_triggers_s_curve_jump_protocol(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = _make_git_repo(Path(td))
            state_dir = Path(td) / "state"
            init_repo(repo, state_dir=state_dir)
            for n in range(1, 6):
                record_telemetry_event(
                    repo,
                    campaign_id="camp-slow",
                    lens="bug-audit",
                    verified_win=True,
                    first_pass=False,
                    wall_clock_sec=20.0 * (n ** 0.4),
                    state_dir=state_dir,
                )

            res = allocate_portfolio(repo, state_dir=state_dir)
            self._assert_sums_to_100(res["allocation"])
            self.assertEqual(res["s_curve_phase"], "regressing")
            self.assertTrue(res["s_curve_jump"]["needed"])
            self.assertEqual(res["s_curve_jump"]["trigger_phase"], "regressing")
            self.assertEqual(len(res["s_curve_jump"]["protocol"]), 3)
            self.assertGreaterEqual(
                res["allocation"]["explore_pct"] + res["allocation"]["compound_pct"],
                60.0,
            )

    def test_dogfood_mallet_repo_portfolio_allocation(self) -> None:
        res = allocate_portfolio(REPO_ROOT)
        self._assert_sums_to_100(res["allocation"])
        self.assertIn(res["recommended_axis"], ("exploit", "explore", "compound"))
        self.assertIn("s_curve_phase", res)
        self.assertIn("substrate_readiness", res)
        self.assertTrue(res["recommended_command"])


if __name__ == "__main__":
    unittest.main()
