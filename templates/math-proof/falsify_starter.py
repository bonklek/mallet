#!/usr/bin/env python3
"""Mallet Stage 1 (Falsify First) computational counterexample search starter.

Run this BEFORE spending proof tokens in Lean 4. A 10-second script that finds
a counterexample saves hours of futile proof attempts on a false conjecture.

Exit codes:
  0 -> No counterexample found across small, boundary, and random tests.
  1 -> Counterexample FOUND (conjecture is FALSE; inspect stdout witness).
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from typing import Any, Iterable


# ---------------------------------------------------------------------------
# 1. Define the conjecture under test
# ---------------------------------------------------------------------------
def conjecture(case: dict[str, Any]) -> bool:
    """Return True iff the conjecture holds on `case`.

    Replace this toy example (n^2 >= 2*n - 1 for all integers n) with your
    actual mathematical conjecture.
    """
    n = case["n"]
    return n * n >= 2 * n - 1


# ---------------------------------------------------------------------------
# 2. Define case generators: boundary, exhaustive small, and randomized
# ---------------------------------------------------------------------------
def boundary_cases() -> Iterable[dict[str, Any]]:
    """Edge cases that commonly break conjectures: 0, 1, -1, 2, primes, powers of 2."""
    for n in [0, 1, -1, 2, -2, 3, 4, 8, 16, 100, -100]:
        yield {"n": n}


def small_exhaustive_cases(max_n: int) -> Iterable[dict[str, Any]]:
    """Exhaustively enumerate small instances up to `max_n`."""
    for n in range(-max_n, max_n + 1):
        yield {"n": n}


def random_cases(seed: int, trials: int, bound: int) -> Iterable[dict[str, Any]]:
    """Randomized stress test for larger inputs."""
    rng = random.Random(seed)
    for _ in range(trials):
        yield {"n": rng.randint(-bound, bound)}


# ---------------------------------------------------------------------------
# 3. Runner
# ---------------------------------------------------------------------------
def run_falsification(max_n: int, trials: int, bound: int, seed: int) -> dict[str, Any]:
    checked = 0
    phases = [
        ("boundary", boundary_cases()),
        ("small_exhaustive", small_exhaustive_cases(max_n)),
        ("random", random_cases(seed, trials, bound)),
    ]
    for phase_name, generator in phases:
        for case in generator:
            checked += 1
            if not conjecture(case):
                return {
                    "verdict": "COUNTEREXAMPLE_FOUND",
                    "phase": phase_name,
                    "checked": checked,
                    "counterexample": case,
                    "seed": seed,
                }
    return {
        "verdict": "NO_COUNTEREXAMPLE_FOUND",
        "checked": checked,
        "max_n": max_n,
        "random_trials": trials,
        "seed": seed,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Stage 1 Falsify-First conjecture checker")
    parser.add_argument("--max-n", type=int, default=200, help="Exhaustive small-case bound")
    parser.add_argument("--trials", type=int, default=5000, help="Random stress-test trials")
    parser.add_argument("--bound", type=int, default=10_000, help="Max magnitude for random cases")
    parser.add_argument("--seed", type=int, default=42, help="Deterministic RNG seed")
    args = parser.parse_args()

    report = run_falsification(
        max_n=args.max_n,
        trials=args.trials,
        bound=args.bound,
        seed=args.seed,
    )
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["verdict"] == "NO_COUNTEREXAMPLE_FOUND" else 1


if __name__ == "__main__":
    sys.exit(main())
