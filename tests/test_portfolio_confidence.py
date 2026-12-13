"""Synthetic unit tests for confidence gating and evidence-source metadata in portfolio.py."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from mallet_cli.git_audit import init_repo  # noqa: E402
from mallet_cli.meta_compounding import record_telemetry_event  # noqa: E402
from mallet_cli.portfolio import (  # noqa: E402
    allocate_portfolio,
    compute_portfolio_allocation,
    render_portfolio_text,
)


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


class TestPortfolioConfidenceGating(unittest.TestCase):
    def test_high_confidence_telemetry_reports_high_and_renders_text(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = _make_git_repo(Path(td))
            state_dir = Path(td) / "state"
            init_repo(repo, state_dir=state_dir)
            for n in range(1, 6):
                record_telemetry_event(
                    repo,
                    campaign_id="camp-conf",
                    lens="architecture",
                    verified_win=True,
                    first_pass=True,
                    wall_clock_sec=120.0 * (n ** -0.5),
                    state_dir=state_dir,
                )

            res = compute_portfolio_allocation(repo, state_dir=state_dir)
            self.assertEqual(res["evidence_source"], "telemetry")
            self.assertEqual(res["sample_size"], 5)
            self.assertGreaterEqual(res["r_squared"], 0.9)
            self.assertEqual(res["confidence"], "high")
            self.assertFalse(res["s_curve_jump_recommended"])

            rendered = render_portfolio_text(res)
            self.assertIn("confidence=high (source=telemetry, n=5, R2=", rendered)
            self.assertIn("Portfolio Allocation:", rendered)

    def test_weak_fit_git_proxy_is_inconclusive_and_suppresses_spurious_s_curve_jump(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = _make_git_repo(Path(td))
            state_dir = Path(td) / "state"
            init_repo(repo, state_dir=state_dir)

            fake_meta = {
                "s_curve": {"phase": "regressing", "confidence": "medium", "rationale": "noisy proxy"},
                "wrights_law": {
                    "slope_b": -0.08,
                    "r_squared": 0.04,
                    "sample_points": 6,
                    "effort_metric": "git_window_rework_effort_proxy",
                    "interpretation": "regressing_effort",
                },
                "telemetry": {
                    "event_count": 0,
                    "fpar_pct": None,
                    "substrate_leverage_ratio": None,
                },
                "recent": {"rework_rate_pct": 5.0, "verified_wins": 4, "commit_count": 10},
                "acceleration": {"trajectory": "linear_steady", "throughput_delta_pct": 0.0, "rework_delta_pct": -2.0},
            }
            with mock.patch("mallet_cli.portfolio.measure_compounding", return_value=fake_meta):
                res = allocate_portfolio(repo, state_dir=state_dir)

            self.assertEqual(res["evidence_source"], "git_proxy")
            self.assertEqual(res["sample_size"], 6)
            self.assertEqual(res["r_squared"], 0.04)
            self.assertEqual(res["confidence"], "inconclusive")
            self.assertFalse(res["s_curve_jump"]["needed"])
            self.assertFalse(res["s_curve_jump_recommended"])
            self.assertEqual(res["s_curve_jump"].get("suppressed_reason"), "inconclusive_git_proxy")
            self.assertIn("inconclusive", res["rationale"].lower())

            rendered = render_portfolio_text(res)
            self.assertIn("confidence=inconclusive (source=git_proxy, n=6, R2=0.04)", rendered)

    def test_insufficient_data_marks_inconclusive(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = _make_git_repo(Path(td))
            state_dir = Path(td) / "state"
            init_repo(repo, state_dir=state_dir)
            (repo / "a.py").write_text("x = 1\n", encoding="utf-8")
            _git(repo, "add", "a.py")
            _git(repo, "commit", "-m", "chore: init", ts=1700000000)

            res = allocate_portfolio(repo, state_dir=state_dir)
            self.assertEqual(res["evidence_source"], "insufficient")
            self.assertEqual(res["sample_size"], 0)
            self.assertEqual(res["r_squared"], 0.0)
            self.assertEqual(res["confidence"], "inconclusive")


if __name__ == "__main__":
    unittest.main()
