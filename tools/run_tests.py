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

    # LPT heuristic: schedule largest test files first to minimize tail latency
    test_files = sorted(
        args.tests_dir.glob("test_*.py"),
        key=lambda p: (-p.stat().st_size, p.name),
    )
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
    print(
        f"\nRan {len(results)} test modules in {total_wall:.2f}s wall-clock "
        f"({total_cpu:.2f}s cumulative, {args.jobs} workers): "
        f"{len(results) - len(failures)} passed, {len(failures)} failed."
    )

    if failures:
        for rel, output in failures:
            print(f"\n=== FAILURE: {rel} ===\n{output}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
