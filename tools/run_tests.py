#!/usr/bin/env python3
"""Zero-dependency parallel unittest runner using LPT (longest-first) scheduling."""

from __future__ import annotations

import argparse
import concurrent.futures
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

# Empirically calibrated LPT weights (approximate relative seconds) so true heavy
# git/subprocess modules launch at t=0 rather than inflating the tail.
# Timing-sensitive modules (e.g. test_loop_profiler.py) get a mid-late weight so
# they avoid peak t=0 CPU contention without creating a 4s single-worker tail.
_MODULE_LPT_WEIGHTS: dict[str, float] = {
    "test_verifier_and_issues.py": 124.0,
    "test_wrappers_integrations.py": 93.0,
    "test_git_audit_manifests.py": 92.0,
    "test_next_action.py": 90.0,
    "test_autocritique_monorepo.py": 88.0,
    "test_report.py": 81.0,
    "test_research_dedup.py": 79.0,
    "test_autocritique.py": 75.0,
    "test_verifier_guard_extra.py": 74.0,
    "test_experiment_ledger.py": 67.0,
    "test_doctor.py": 60.0,
    "test_wrappers.py": 58.0,
    "test_orchestrator_step.py": 57.0,
    "test_git_audit_snapshots.py": 57.0,
    "test_monorepo_feedback.py": 57.0,
    "test_report_dashboard.py": 56.0,
    "test_monorepo_contracts.py": 56.0,
    "test_owner_cli.py": 54.0,
    "test_git_audit.py": 51.0,
    "test_dashboard.py": 48.0,
    "test_control_plane_v2.py": 48.0,
    "test_orchestrator_reviews.py": 47.0,
    "test_loop_profiler.py": 45.0,
    "test_repo_hygiene_oracles.py": 45.0,
    "test_kickoff.py": 44.0,
    "test_campaign.py": 43.0,
    "test_ambition_policy.py": 41.0,
    "test_meta_compounding.py": 38.0,
    "test_status.py": 38.0,
    "test_fv_math_helpers.py": 34.0,
    "test_orchestrator.py": 33.0,
    "test_mcp_server.py": 31.0,
    "test_mutation_oracle.py": 27.0,
    "test_ticket_planner.py": 26.0,
    "test_benchmark_harness.py": 24.0,
    "test_meta_eval_packs.py": 23.0,
    "test_issue_collab.py": 22.0,
    "test_next_scope_and_snapshot.py": 22.0,
    "test_eval_meta.py": 22.0,
    "test_fuzz_parsers.py": 21.0,
    "test_partial_flow_audit.py": 21.0,
    "test_eval_isolation.py": 19.0,
    "test_greenfield.py": 17.0,
    "test_e2e_lifecycle.py": 17.0,
    "test_repo_graph.py": 14.0,
    "test_orchestrator_templates.py": 13.0,
    "test_playbooks.py": 12.0,
    "test_eval_mutation_hardening.py": 12.0,
    "test_episodic_memory.py": 9.0,
    "test_portfolio.py": 8.0,
    "test_eval_registry.py": 8.0,
    "test_eval_splits.py": 7.0,
    "test_evolve.py": 7.0,
    "test_schemas.py": 6.0,
    "test_lemma_dag_scheduler.py": 6.0,
    "test_portfolio_confidence.py": 6.0,
    "test_trackers.py": 5.0,
    "test_resources.py": 5.0,
    "test_prose_loc_oracles.py": 5.0,
    "test_readme_visual_oracle.py": 5.0,
    "test_code_golf_v2.py": 5.0,
    "test_mcp_eval_plan.py": 5.0,
    "test_code_golf.py": 4.0,
    "test_issue_redact.py": 4.0,
    "test_redact_integration.py": 3.0,
    "test_eval_blind.py": 3.0,
    "test_forge_sync.py": 3.0,
    "test_orchestrator_paths.py": 2.0,
    "test_readme_flag_parity.py": 2.0,
    "test_cli_readme_parity.py": 2.0,
    "test_hw_fingerprint.py": 2.0,
    "test_docs_and_cli_parity.py": 1.0,
    "test_codeowners.py": 1.0,
    "test_redact.py": 1.0,
}


def _lpt_sort_key(path: Path) -> tuple[float, int, str]:
    """Longest-Processing-Time-First sort key (calibrated weight, then file size)."""
    weight = _MODULE_LPT_WEIGHTS.get(path.name)
    if weight is not None:
        return (-weight, -path.stat().st_size, path.name)
    # Unknown modules: estimate modestly from size (KB / 2) so they interleave cleanly
    est = path.stat().st_size / 2048.0
    return (-est, -path.stat().st_size, path.name)


def _prewarm_pycache(pycache_prefix: str) -> None:
    """Precompile tools/ bytecode into an isolated temp PYTHONPYCACHEPREFIX."""
    env = dict(os.environ)
    env.pop("PYTHONDONTWRITEBYTECODE", None)
    env["PYTHONPYCACHEPREFIX"] = pycache_prefix
    subprocess.run(
        [
            sys.executable,
            "-c",
            "import compileall, sys; compileall.compile_dir(sys.argv[1], quiet=2)",
            str(REPO_ROOT / "tools"),
        ],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        check=False,
    )


def _run_one(
    test_file: Path,
    verbose: bool,
    pycache_prefix: str | None = None,
) -> tuple[str, int, float, str]:
    rel = test_file.relative_to(REPO_ROOT).as_posix()
    env = dict(os.environ)
    if pycache_prefix:
        env.pop("PYTHONDONTWRITEBYTECODE", None)
        env["PYTHONPYCACHEPREFIX"] = pycache_prefix
    else:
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
        default=max(1, min(os.cpu_count() or 4, 12)),
        help="Maximum parallel worker processes (default: min(cpu_count, 12)).",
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

    with tempfile.TemporaryDirectory(prefix="mallet-pycache-") as pycache_dir:
        _prewarm_pycache(pycache_dir)
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
            futs = [pool.submit(_run_one, tf, args.verbose, pycache_dir) for tf in test_files]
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
