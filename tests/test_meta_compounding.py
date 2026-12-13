"""Unit tests for the second-order meta-compounding acceleration engine (`mallet meta measure`)."""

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

from mallet_cli.campaign import close_campaign, init_campaign
from mallet_cli.git_audit import init_repo
from mallet_cli.greenfield import propose_greenfield
from mallet_cli.meta_compounding import (
    VALID_LEVERAGE_CATEGORIES,
    VALID_TRAJECTORIES,
    measure_compounding,
)
from mallet_cli.research_dedup import add_research_entry
from mallet_cli.verifier_guard import create_lock


def _git(repo: Path, *args: str, ts: int | None = None) -> None:
    env = dict(os.environ)
    if ts is not None:
        stamp = f"{ts} +0000"
        env["GIT_AUTHOR_DATE"] = stamp
        env["GIT_COMMITTER_DATE"] = stamp
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, env=env)
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr}")


def _init_git_repo(tmp: Path) -> Path:
    repo = tmp / "repo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test User")
    return repo


class TestMetaCompounding(unittest.TestCase):
    def test_invalid_bounds_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = _init_git_repo(Path(td))
            for bad_win in (True, False, 0, 1, -5, "10", 2.5):
                with self.assertRaises(ValueError, msg=f"Expected ValueError for window_commits={bad_win!r}"):
                    measure_compounding(repo=repo, window_commits=bad_win)  # type: ignore[arg-type]
            for bad_hrs in (True, False, 0, -1, 0.5, float("nan"), float("inf"), "48"):
                with self.assertRaises(ValueError, msg=f"Expected ValueError for rework_window_hours={bad_hrs!r}"):
                    measure_compounding(repo=repo, rework_window_hours=bad_hrs)  # type: ignore[arg-type]

    def test_insufficient_history_on_small_repo(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = _init_git_repo(Path(td))
            init_repo(repo)
            (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
            _git(repo, "add", "app.py")
            _git(repo, "commit", "-m", "feat: initial", ts=1700000000)

            res = measure_compounding(repo=repo, window_commits=4)
            self.assertEqual(res["acceleration"]["trajectory"], "insufficient_history")
            self.assertIsNone(res["acceleration"]["throughput_delta_pct"])
            self.assertIsNone(res["acceleration"]["rework_delta_pct"])
            self.assertEqual(res["recent"]["commit_count"], 1)
            self.assertEqual(res["prior"]["commit_count"], 0)
            self.assertGreaterEqual(len(res["meta_leverage_opportunities"]), 1)
            for opp in res["meta_leverage_opportunities"]:
                self.assertIn(opp["category"], VALID_LEVERAGE_CATEGORIES)

    def test_superlinear_compounding_with_rising_verified_wins_and_zero_rework(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = _init_git_repo(Path(td))
            init_repo(repo)
            base_ts = 1700000000

            # Prior window (4 commits): 1 verified win, 3 plain commits, spaced 72h apart
            for idx in range(4):
                path = repo / f"mod_prior_{idx}.py"
                path.write_text(f"val = {idx}\n", encoding="utf-8")
                _git(repo, "add", path.name)
                msg = (
                    f"feat: prior {idx}\n\nMallet-Version: 1\nMallet-Lens: architecture"
                    if idx == 0
                    else f"chore: prior {idx}"
                )
                _git(repo, "commit", "-m", msg, ts=base_ts + idx * 72 * 3600)

            # Recent window (4 commits): 4 verified wins, 0 rework, distinct files
            for idx in range(4):
                path = repo / f"mod_recent_{idx}.py"
                path.write_text(f"val = {idx}\n", encoding="utf-8")
                _git(repo, "add", path.name)
                msg = f"feat: recent win {idx}\n\nMallet-Version: 1\nMallet-Lens: architecture"
                _git(repo, "commit", "-m", msg, ts=base_ts + (4 + idx) * 72 * 3600)

            res = measure_compounding(repo=repo, window_commits=4, rework_window_hours=48)
            self.assertEqual(res["prior"]["commit_count"], 4)
            self.assertEqual(res["prior"]["verified_wins"], 1)
            self.assertEqual(res["recent"]["commit_count"], 4)
            self.assertEqual(res["recent"]["verified_wins"], 4)
            self.assertEqual(res["recent"]["rework_commits"], 0)
            self.assertEqual(res["recent"]["rework_rate_pct"], 0.0)
            self.assertEqual(res["acceleration"]["trajectory"], "superlinear_compounding")
            self.assertGreater(res["acceleration"]["throughput_delta_pct"], 100.0)
            self.assertEqual(res["acceleration"]["rework_delta_pct"], 0.0)
            self.assertIn(res["acceleration"]["trajectory"], VALID_TRAJECTORIES)

    def test_diminishing_returns_on_same_file_rework_spike_within_48h(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = _init_git_repo(Path(td))
            init_repo(repo)
            base_ts = 1700000000

            # Prior window (4 commits): clean verified wins spaced 72h apart
            for idx in range(4):
                path = repo / f"clean_{idx}.py"
                path.write_text(f"v = {idx}\n", encoding="utf-8")
                _git(repo, "add", path.name)
                _git(
                    repo,
                    "commit",
                    "-m",
                    f"feat: clean {idx}\n\nMallet-Version: 1\nMallet-Lens: bug-audit",
                    ts=base_ts + idx * 72 * 3600,
                )

            # Recent window (4 commits): 1 feature + 3 rapid fix/revert commits on same hot file within 48h
            hot = repo / "hot_service.py"
            t0 = base_ts + 5 * 72 * 3600
            hot.write_text("v = 0\n", encoding="utf-8")
            _git(repo, "add", hot.name)
            _git(repo, "commit", "-m", "feat: add hot service", ts=t0)

            hot.write_text("v = 1\n", encoding="utf-8")
            _git(repo, "add", hot.name)
            _git(repo, "commit", "-m", "fix: patch hot service crash", ts=t0 + 2 * 3600)

            hot.write_text("v = 2\n", encoding="utf-8")
            _git(repo, "add", hot.name)
            _git(repo, "commit", "-m", "fix(hot): handle edge case", ts=t0 + 6 * 3600)

            hot.write_text("v = 0\n", encoding="utf-8")
            _git(repo, "add", hot.name)
            _git(repo, "commit", "-m", "revert: roll back hot service change", ts=t0 + 12 * 3600)

            res = measure_compounding(repo=repo, window_commits=4, rework_window_hours=48)
            self.assertEqual(res["prior"]["rework_commits"], 0)
            self.assertEqual(res["recent"]["rework_commits"], 3)
            self.assertEqual(res["recent"]["rework_rate_pct"], 75.0)
            self.assertEqual(res["acceleration"]["trajectory"], "diminishing_returns")
            self.assertGreater(res["acceleration"]["rework_delta_pct"], 50.0)
            # hot_service.py touched 4 times in recent window -> flagged in repeat_churn_files
            repeat_paths = [item["path"] for item in res["recent"]["repeat_churn_files"]]
            self.assertIn("hot_service.py", repeat_paths)
            # Top meta leverage opportunity should prioritize evaluator-hardening
            self.assertEqual(res["meta_leverage_opportunities"][0]["category"], "evaluator-hardening")

    def test_knowledge_substrate_counts_all_state_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = _init_git_repo(Path(td))
            state_dir = Path(td) / "ext-state"
            init_repo(repo, state_dir=state_dir)

            (repo / "eval.py").write_text("assert True\n", encoding="utf-8")
            _git(repo, "add", "eval.py")
            _git(repo, "commit", "-m", "feat: add eval", ts=1700000000)

            add_research_entry(
                entry_id="perf/index-scan",
                repo=repo,
                title="Index scan benchmark",
                summary="Tested covering index.",
                dead_end="Hash index on range query",
                dead_end_reason="No range support",
                state_dir=state_dir,
            )
            create_lock(run_id="eval-lock", files=["eval.py"], repo=repo, state_dir=state_dir)
            init_campaign(
                campaign_id="camp-one",
                title="Campaign One",
                area="perf/core",
                north_star="Cut latency >= 30%",
                repo=repo,
                state_dir=state_dir,
            )
            close_campaign("camp-one", reason="done", repo=repo, state_dir=state_dir)
            propose_greenfield(
                opportunity_id="gf-meta-1",
                title="Meta proposal",
                archetype="compounding-primitive",
                why_absent="Missing primitive.",
                orthogonal_to="Bug scans.",
                user_value_hypothesis="2x faster audits.",
                validation_spike="1-PR primitive.",
                kill_criteria="Discard if unused.",
                repo=repo,
                state_dir=state_dir,
            )

            res = measure_compounding(repo=repo, state_dir=state_dir, window_commits=2)
            sub = res["knowledge_substrate"]
            self.assertEqual(sub["research_entries"], 1)
            self.assertEqual(sub["active_dead_ends"], 1)
            self.assertEqual(sub["verifier_locks"], 1)
            self.assertEqual(sub["completed_campaigns"], 1)
            self.assertEqual(sub["greenfield_proposals"], 1)
            self.assertEqual(sub["knowledge_density_per_campaign"], 4.0)

    def test_squash_merged_commits_touching_mallet_artifacts_count_as_verified_wins(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = _init_git_repo(Path(td))
            init_repo(repo)
            base_ts = 1700000000

            # Prior window (2 commits): plain commits without trailers or mallet artifacts
            for idx in range(2):
                p = repo / f"plain_{idx}.py"
                p.write_text(f"x = {idx}\n", encoding="utf-8")
                _git(repo, "add", p.name)
                _git(repo, "commit", "-m", f"chore: plain {idx}", ts=base_ts + idx * 72 * 3600)

            # Recent window (2 squash-merged commits): no Mallet-* trailers in body,
            # but touching .mallet/audits/*.json and .mallet/campaigns/*.json
            audit_file = repo / ".mallet" / "audits" / "run-squash-1.json"
            audit_file.parent.mkdir(parents=True, exist_ok=True)
            audit_file.write_text('{"version": 1, "lens": "bug-audit"}\n', encoding="utf-8")
            (repo / "src_win_1.py").write_text("ok = True\n", encoding="utf-8")
            _git(repo, "add", "-f", ".mallet/audits/run-squash-1.json", "src_win_1.py")
            _git(repo, "commit", "-m", "feat: squash-merged audit PR (#42)", ts=base_ts + 2 * 72 * 3600)

            camp_file = repo / ".mallet" / "campaigns" / "camp-squash-2.json"
            camp_file.parent.mkdir(parents=True, exist_ok=True)
            camp_file.write_text('{"version": 1, "campaign_id": "camp-squash-2"}\n', encoding="utf-8")
            (repo / "src_win_2.py").write_text("ok = True\n", encoding="utf-8")
            _git(repo, "add", "-f", ".mallet/campaigns/camp-squash-2.json", "src_win_2.py")
            _git(repo, "commit", "-m", "feat: squash-merged campaign PR (#43)", ts=base_ts + 3 * 72 * 3600)

            res = measure_compounding(repo=repo, window_commits=2, rework_window_hours=48)
            self.assertEqual(res["prior"]["verified_wins"], 0)
            self.assertEqual(res["recent"]["verified_wins"], 2)
            self.assertEqual(res["acceleration"]["trajectory"], "superlinear_compounding")


if __name__ == "__main__":
    unittest.main()
