#!/usr/bin/env python3
"""Zero-dependency parallel unittest runner using LPT (longest-first) scheduling."""

from __future__ import annotations

import argparse
import concurrent.futures
import os
import subprocess
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

# Empirically calibrated LPT weights (approximate relative seconds) so true heavy
# git/subprocess modules launch at t=0 rather than inflating the tail.
# Timing-sensitive modules (e.g. test_loop_profiler.py) get weight 0 so they run
# at the quiet tail with minimal CPU contention.
_MODULE_LPT_WEIGHTS: dict[str, float] = {
    "test_report.py": 120.0,
    "test_wrappers_integrations.py": 95.0,
    "test_control_plane_v2.py": 93.0,
    "test_git_audit.py": 90.0,
    "test_status.py": 82.0,
    "test_git_audit_manifests.py": 55.0,
    "test_git_audit_snapshots.py": 54.0,
    "test_report_dashboard.py": 47.0,
    "test_autocritique.py": 45.0,
    "test_repo_hygiene_oracles.py": 43.0,
    "test_owner_cli.py": 41.0,
    "test_wrappers.py": 40.0,
    "test_kickoff.py": 37.0,
    "test_monorepo_contracts.py": 35.0,
    "test_dashboard.py": 33.0,
    "test_repo_graph.py": 32.0,
    "test_monorepo_feedback.py": 30.0,
    "test_autocritique_monorepo.py": 30.0,
    "test_e2e_lifecycle.py": 26.0,
    "test_next_action.py": 25.0,
    "test_orchestrator_templates.py": 24.0,
    "test_research_dedup.py": 23.0,
    "test_doctor.py": 23.0,
    "test_verifier_and_issues.py": 22.0,
    "test_experiment_ledger.py": 20.0,
    "test_campaign.py": 18.0,
    "test_ambition_policy.py": 18.0,
    "test_verifier_guard_extra.py": 17.0,
    "test_playbooks.py": 14.0,
    "test_episodic_memory.py": 14.0,
    "test_orchestrator.py": 12.0,
    "test_fv_math_helpers.py": 10.0,
    "test_lemma_dag_scheduler.py": 10.0,
    "test_portfolio.py": 10.0,
    "test_readme_visual_oracle.py": 10.0,
    "test_benchmark_harness.py": 9.0,
    "test_resources.py": 9.0,
    "test_meta_compounding.py": 9.0,
    "test_evolve.py": 7.0,
    "test_greenfield.py": 5.0,
    "test_issue_redact.py": 5.0,
    "test_mcp_server.py": 4.0,
    "test_loop_profiler.py": 0.0,
}


def _lpt_sort_key(path: Path) -> tuple[float, int, str]:
    """Longest-Processing-Time-First sort key (calibrated weight, then file size)."""
    weight = _MODULE_LPT_WEIGHTS.get(path.name)
    if weight is not None:
        return (-weight, -path.stat().st_size, path.name)
    # Unknown modules: estimate modestly from size (KB / 4) so they interleave cleanly
    est = path.stat().st_size / 4096.0
    return (-est, -path.stat().st_size, path.name)


def _run_one(test_file: Path, verbose: bool) -> tuple[str, int, float, str]:
    rel = test_file.relative_to(REPO_ROOT).as_posix()
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    cmd = [sys.executable, "-m", "unittest", rel]
    if verbose:
        cmd.append("-v")
    t0 = time.perf_counter()
    proc = subprocess.run(
        cmd,
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    dt = time.perf_counter() - t0
    combined = (proc.stdout or "") + (proc.stderr or "")
    return rel, proc.returncode, dt, combined


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Mallet unittest modules in parallel.")
    parser.add_argument(
        "-j",
        "--jobs",
        type=int,
        default=max(1, min(os.cpu_count() or 4, 8)),
        help="Maximum parallel worker processes (default: min(cpu_count, 8)).",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="Pass -v to unittest.")
    parser.add_argument("--tests-dir", type=Path, default=REPO_ROOT / "tests")
    args = parser.parse_args(argv)

    # LPT scheduling: launch heaviest modules first to minimize tail latency
    test_files = sorted(args.tests_dir.glob("test_*.py"), key=_lpt_sort_key)
    if not test_files:
        print(f"No test_*.py files found in {args.tests_dir}", file=sys.stderr)
        return 1

    t_start = time.perf_counter()
    failures: list[tuple[str, str]] = []
    results: list[tuple[str, int, float]] = []

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        futs = [pool.submit(_run_one, tf, args.verbose) for tf in test_files]
        for fut in concurrent.futures.as_completed(futs):
            rel, rc, dt, output = fut.result()
            results.append((rel, rc, dt))
            status = "PASS" if rc == 0 else "FAIL"
            print(f"[{status}] {dt:5.2f}s  {rel}", flush=True)
            if rc != 0:
                failures.append((rel, output))

    total_wall = time.perf_counter() - t_start
    total_cpu = sum(dt for _, _, dt in results)
    slowest = sorted(results, key=lambda r: -r[2])[:5]
    slowest_str = ", ".join(f"{Path(rel).name}={dt:.2f}s" for rel, _, dt in slowest)
    print(
        f"\nRan {len(results)} test modules in {total_wall:.2f}s wall-clock "
        f"({total_cpu:.2f}s cumulative, {args.jobs} workers): "
        f"{len(results) - len(failures)} passed, {len(failures)} failed."
    )
    if slowest_str:
        print(f"Slowest 5: {slowest_str}")

    if failures:
        for rel, output in failures:
            print(f"\n=== FAILURE: {rel} ===\n{output}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
