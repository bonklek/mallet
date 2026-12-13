"""Unit tests for the second-order meta-compounding acceleration engine (`mallet meta measure`)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
TESTS_DIR = REPO_ROOT / "tests"
for _p in (TOOLS_DIR, TESTS_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from mallet_cli.campaign import close_campaign, init_campaign
from mallet_cli.git_audit import init_repo
from mallet_cli.greenfield import propose_greenfield
from mallet_cli.meta_compounding import (
    VALID_LEVERAGE_CATEGORIES,
    VALID_S_CURVE_PHASES,
    VALID_TRAJECTORIES,
    compare_compounding,
    load_telemetry_events,
    measure_compounding,
    record_telemetry_event,
)
from mallet_cli.research_dedup import add_research_entry
from mallet_cli.verifier_guard import create_lock
from test_schemas import validate_against_schema

TELEMETRY_SCHEMA_PATH = REPO_ROOT / "schemas" / "meta-telemetry.schema.json"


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

    def test_telemetry_record_load_schema_fpar_and_substrate_leverage(self) -> None:
        schema = json.loads(TELEMETRY_SCHEMA_PATH.read_text(encoding="utf-8"))
        self.assertEqual(schema.get("$schema"), "https://json-schema.org/draft/2020-12/schema")

        with tempfile.TemporaryDirectory() as td:
            repo = _init_git_repo(Path(td))
            state_dir = Path(td) / "ext-state"
            init_repo(repo, state_dir=state_dir)

            # Empty load returns []
            self.assertEqual(load_telemetry_events(repo, state_dir=state_dir), [])

            ev1 = record_telemetry_event(
                repo,
                campaign_id="camp-35",
                lens="architecture",
                verified_win=True,
                first_pass=True,
                wall_clock_sec=100.0,
                verify_sec=12.5,
                attempts=1,
                tokens_used=4500,
                substrate_hits=["compounding/wrights-law-and-s-curve-dynamics"],
                milestone_index=0,
                notes="First pass win",
                state_dir=state_dir,
            )
            ev2 = record_telemetry_event(
                repo,
                campaign_id="camp-35",
                lens="architecture",
                verified_win=True,
                first_pass=False,
                wall_clock_sec=60.0,
                verify_sec=8.0,
                attempts=2,
                substrate_hits=[],
                milestone_index=1,
                state_dir=state_dir,
            )
            schema_props = set(schema.get("properties", {}).keys())
            self.assertEqual(validate_against_schema({k: v for k, v in ev1.items() if k in schema_props}, schema), [])
            self.assertEqual(validate_against_schema({k: v for k, v in ev2.items() if k in schema_props}, schema), [])
            self.assertEqual(ev1["outcome"], "verified_win")
            self.assertEqual(ev1["review_revisions"], 0)
            self.assertEqual(ev1["ci_attempts"], 1)

            # Inject malformed JSONL line to verify graceful skipping
            telem_file = state_dir / "meta" / "telemetry.jsonl"
            with telem_file.open("a", encoding="utf-8") as fh:
                fh.write("{corrupted json line\n[]\n")

            loaded = load_telemetry_events(repo, state_dir=state_dir)
            self.assertEqual(len(loaded), 2)

            # Validation rejects bad inputs
            with self.assertRaises(ValueError):
                record_telemetry_event(repo, campaign_id=" ", lens="bug-audit", state_dir=state_dir)
            with self.assertRaises(ValueError):
                record_telemetry_event(repo, campaign_id="c1", lens="bug-audit", attempts=0, state_dir=state_dir)
            with self.assertRaises(ValueError):
                record_telemetry_event(
                    repo, campaign_id="c1", lens="bug-audit", wall_clock_sec=-1.0, state_dir=state_dir
                )

            measured = measure_compounding(repo=repo, state_dir=state_dir, window_commits=2)
            telem = measured["telemetry"]
            self.assertEqual(telem["event_count"], 2)
            self.assertEqual(telem["fpar_pct"], 50.0)
            self.assertEqual(telem["median_wall_clock_sec"], 80.0)
            self.assertEqual(telem["median_verify_sec"], 10.25)
            self.assertEqual(telem["substrate_leverage_ratio"], 0.5)
            self.assertEqual(measured["wrights_law"]["interpretation"], "insufficient_data")

    def test_wrights_law_ols_slopes_and_s_curve_phases(self) -> None:
        # 1. Superlinear learning curve: C_n = 100 * n^(-0.5) -> slope_b ~= 0.5, r_squared ~= 1.0
        with tempfile.TemporaryDirectory() as td:
            repo = _init_git_repo(Path(td))
            init_repo(repo)
            for n in range(1, 6):
                cost = 100.0 * (n ** -0.5)
                record_telemetry_event(
                    repo,
                    campaign_id="camp-learn",
                    lens="architecture",
                    verified_win=True,
                    first_pass=True,
                    wall_clock_sec=cost,
                    verify_sec=5.0,
                )
            res = measure_compounding(repo=repo, window_commits=2)
            wl = res["wrights_law"]
            self.assertEqual(wl["effort_metric"], "telemetry_wall_clock_sec")
            self.assertEqual(wl["sample_points"], 5)
            self.assertAlmostEqual(wl["slope_b"], 0.5, places=3)
            self.assertGreater(wl["r_squared"], 0.99)
            self.assertEqual(wl["interpretation"], "superlinear_learning")
            self.assertEqual(res["s_curve"]["phase"], "superlinear_ascent")
            self.assertIn(res["s_curve"]["phase"], VALID_S_CURVE_PHASES)

        # 2. Regressing effort curve: C_n = 20 * n^(+0.4) -> slope_b ~= -0.4 -> regressing
        with tempfile.TemporaryDirectory() as td:
            repo = _init_git_repo(Path(td))
            init_repo(repo)
            for n in range(1, 6):
                cost = 20.0 * (n ** 0.4)
                record_telemetry_event(
                    repo,
                    campaign_id="camp-regress",
                    lens="bug-audit",
                    verified_win=True,
                    first_pass=False,
                    wall_clock_sec=cost,
                )
            res = measure_compounding(repo=repo, window_commits=2)
            wl = res["wrights_law"]
            self.assertAlmostEqual(wl["slope_b"], -0.4, places=3)
            self.assertEqual(wl["interpretation"], "regressing_effort")
            self.assertEqual(res["s_curve"]["phase"], "regressing")

        # 3. Flat plateau cost -> slope_b == 0.0 -> flat_plateau
        with tempfile.TemporaryDirectory() as td:
            repo = _init_git_repo(Path(td))
            init_repo(repo)
            for _ in range(4):
                record_telemetry_event(
                    repo,
                    campaign_id="camp-flat",
                    lens="architecture",
                    wall_clock_sec=50.0,
                )
            res = measure_compounding(repo=repo, window_commits=2)
            self.assertEqual(res["wrights_law"]["slope_b"], 0.0)
            self.assertEqual(res["wrights_law"]["interpretation"], "flat_plateau")

    def test_compare_compounding_before_after_refs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = _init_git_repo(Path(td))
            init_repo(repo)
            base_ts = 1700000000

            # Before ref: 3 commits (0 verified wins, 1 rework)
            f = repo / "svc.py"
            f.write_text("v = 0\n", encoding="utf-8")
            _git(repo, "add", f.name)
            _git(repo, "commit", "-m", "feat: init svc", ts=base_ts)

            f.write_text("v = 1\n", encoding="utf-8")
            _git(repo, "add", f.name)
            _git(repo, "commit", "-m", "fix: hotfix svc", ts=base_ts + 3600)

            (repo / "other.py").write_text("x = 1\n", encoding="utf-8")
            _git(repo, "add", "other.py")
            _git(repo, "commit", "-m", "chore: other", ts=base_ts + 7200)
            _git(repo, "tag", "v-before")

            # After ref: 3 clean verified wins spaced 72h apart
            for idx in range(3):
                p = repo / f"win_{idx}.py"
                p.write_text(f"w = {idx}\n", encoding="utf-8")
                _git(repo, "add", p.name)
                _git(
                    repo,
                    "commit",
                    "-m",
                    f"feat: win {idx}\n\nMallet-Version: 1\nMallet-Lens: architecture",
                    ts=base_ts + (idx + 2) * 72 * 3600,
                )

            cmp_res = compare_compounding(
                repo,
                before_ref="v-before",
                after_ref="HEAD",
                window_commits=3,
                rework_window_hours=48.0,
            )
            self.assertEqual(cmp_res["before_ref"], "v-before")
            self.assertEqual(cmp_res["after_ref"], "HEAD")
            self.assertEqual(cmp_res["before"]["verified_wins"], 0)
            self.assertEqual(cmp_res["after"]["verified_wins"], 3)
            self.assertEqual(cmp_res["deltas"]["verified_wins_delta"], 3)
            self.assertGreater(cmp_res["deltas"]["throughput_delta_pct"], 0.0)
            self.assertLess(cmp_res["deltas"]["rework_delta_pct"], 0.0)
            self.assertEqual(cmp_res["deltas"]["verdict"], "improved")

            # Invalid / option-injection refs rejected
            with self.assertRaises(ValueError):
                compare_compounding(repo, before_ref="--all")
            with self.assertRaises(ValueError):
                compare_compounding(repo, before_ref="nonexistent-ref-xyz")

    def test_recent_window_wrights_law_slope_and_edge_cases(self) -> None:
        from mallet_cli.meta_telemetry import summarize_telemetry

        # Edge cases: 0, 1, 2 events -> recent_slope_b is None
        s0 = summarize_telemetry([])
        self.assertIsNone(s0["recent_slope_b"])
        self.assertEqual(s0["recent_window_size"], 0)

        s1 = summarize_telemetry([{"verified_win": True, "first_pass": True, "wall_clock_sec": 100.0}])
        self.assertIsNone(s1["recent_slope_b"])
        self.assertEqual(s1["recent_window_size"], 1)

        s2 = summarize_telemetry(
            [
                {"verified_win": True, "first_pass": True, "wall_clock_sec": 100.0},
                {"verified_win": True, "first_pass": True, "wall_clock_sec": 80.0},
            ]
        )
        self.assertIsNone(s2["recent_slope_b"])
        self.assertEqual(s2["recent_window_size"], 2)

        # Noisy/rising early events followed by 5 strongly improving recent verified wins
        noisy_early = [
            {"verified_win": True, "first_pass": True, "wall_clock_sec": 30.0},
            {"verified_win": True, "first_pass": True, "wall_clock_sec": 90.0},
            {"verified_win": True, "first_pass": True, "wall_clock_sec": 140.0},
            {"verified_win": False, "first_pass": False, "wall_clock_sec": 500.0},
        ]
        improving_recent = [
            {"verified_win": True, "first_pass": True, "wall_clock_sec": 160.0},
            {"verified_win": True, "first_pass": True, "wall_clock_sec": 110.0},
            {"verified_win": True, "first_pass": True, "wall_clock_sec": 75.0},
            {"verified_win": True, "first_pass": True, "wall_clock_sec": 50.0},
            {"verified_win": True, "first_pass": True, "wall_clock_sec": 30.0},
        ]
        summary = summarize_telemetry(noisy_early + improving_recent)
        self.assertEqual(summary["recent_window_size"], 5)
        self.assertIsNotNone(summary["recent_slope_b"])
        self.assertGreater(summary["recent_slope_b"], 0.5)

        # End-to-end via measure_compounding exposes recent_slope_b in both telemetry and wrights_law
        with tempfile.TemporaryDirectory() as td:
            repo = _init_git_repo(Path(td))
            state_dir = Path(td) / "state"
            init_repo(repo, state_dir=state_dir)
            for idx, sec in enumerate([30.0, 90.0, 140.0, 160.0, 110.0, 75.0, 50.0, 30.0]):
                record_telemetry_event(
                    repo,
                    campaign_id=f"camp-{idx}",
                    lens="architecture",
                    verified_win=True,
                    first_pass=True,
                    wall_clock_sec=sec,
                    state_dir=state_dir,
                )
            res = measure_compounding(repo=repo, state_dir=state_dir)
            self.assertEqual(res["telemetry"]["recent_window_size"], 5)
            self.assertGreater(res["telemetry"]["recent_slope_b"], 0.5)
            self.assertEqual(res["wrights_law"]["recent_window_size"], 5)
            self.assertGreater(res["wrights_law"]["recent_slope_b"], 0.5)

    def test_telemetry_outcome_taxonomy_review_and_ci_counters_and_legacy_rows(self) -> None:
        from mallet_cli.meta_compounding import VALID_TELEMETRY_OUTCOMES, summarize_telemetry

        self.assertEqual(
            set(VALID_TELEMETRY_OUTCOMES),
            {"verified_win", "abstained_negative", "measurement_only", "failed"},
        )

        with tempfile.TemporaryDirectory() as td:
            repo = _init_git_repo(Path(td))
            state_dir = Path(td) / "state"
            init_repo(repo, state_dir=state_dir)

            # Record all 4 outcomes + custom review_revisions & ci_attempts
            e_win = record_telemetry_event(
                repo, campaign_id="c1", lens="architecture", outcome="verified_win",
                review_revisions=1, ci_attempts=2, wall_clock_sec=40.0, state_dir=state_dir,
            )
            e_abs = record_telemetry_event(
                repo, campaign_id="c2", lens="prior-art", outcome="abstained_negative",
                verified_win=True, review_revisions=0, ci_attempts=1, wall_clock_sec=20.0, state_dir=state_dir,
            )
            e_meas = record_telemetry_event(
                repo, campaign_id="c3", lens="efficiency", outcome="measurement_only",
                verified_win=True, review_revisions=2, ci_attempts=1, wall_clock_sec=15.0, state_dir=state_dir,
            )
            e_fail = record_telemetry_event(
                repo, campaign_id="c4", lens="bug-audit", outcome="failed",
                review_revisions=3, ci_attempts=4, wall_clock_sec=60.0, state_dir=state_dir,
            )
            self.assertTrue(e_win["verified_win"])
            self.assertFalse(e_abs["verified_win"])
            self.assertFalse(e_meas["verified_win"])
            self.assertFalse(e_fail["verified_win"])

            # Invalid outcome / review_revisions / ci_attempts rejected
            with self.assertRaises(ValueError):
                record_telemetry_event(repo, campaign_id="c5", lens="x", outcome="bogus", state_dir=state_dir)
            with self.assertRaises(ValueError):
                record_telemetry_event(repo, campaign_id="c5", lens="x", review_revisions=-1, state_dir=state_dir)
            with self.assertRaises(ValueError):
                record_telemetry_event(repo, campaign_id="c5", lens="x", ci_attempts=0, state_dir=state_dir)

            # Append legacy rows lacking outcome/review_revisions/ci_attempts
            telem_file = state_dir / "meta" / "telemetry.jsonl"
            with telem_file.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"verified_win": True, "first_pass": True, "wall_clock_sec": 35.0}) + "\n")
                fh.write(json.dumps({"verified_win": False, "first_pass": False, "wall_clock_sec": 50.0}) + "\n")

            loaded = load_telemetry_events(repo, state_dir=state_dir)
            summary = summarize_telemetry(loaded)
            self.assertEqual(
                summary["outcome_counts"],
                {"verified_win": 2, "abstained_negative": 1, "measurement_only": 1, "failed": 2},
            )
            # review_revisions = [1, 0, 2, 3] -> median 1.5; ci_attempts = [2, 1, 1, 4] -> median 1.5
            self.assertEqual(summary["median_review_revisions"], 1.5)
            self.assertEqual(summary["median_ci_attempts"], 1.5)


if __name__ == "__main__":
    unittest.main()
