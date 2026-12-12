#!/usr/bin/env python3
"""Stage 1 empirical falsification harness for MalletMathDemo.TargetConjecture.

Tests the conjecture:
    sum_{k=0}^{n-1} (2*k + 1) == n * n
across exhaustive small cases (n = 0..1000) and random larger cases before
attempting a formal Lean 4 proof.
"""

from __future__ import annotations

import argparse
import random
import sys


def sum_odd(n: int) -> int:
    total = 0
    for k in range(n):
        total += 2 * k + 1
    return total


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Empirical falsifier for sum_odd(n) == n * n.")
    parser.add_argument("--max-n", type=int, default=1000, help="Exhaustive upper bound (default: 1000)")
    parser.add_argument("--random-trials", type=int, default=50, help="Random stress trials (default: 50)")
    args = parser.parse_args(argv)

    # Exhaustive small cases
    running = 0
    for n in range(args.max_n + 1):
        if running != n * n:
            print(f"COUNTEREXAMPLE FOUND at n={n}: sum_odd({n})={running} != {n * n}", file=sys.stderr)
            return 1
        running += 2 * n + 1

    # Random spot checks using direct summation
    rng = random.Random(42)
    for _ in range(args.random_trials):
        n = rng.randint(0, 500)
        lhs = sum_odd(n)
        rhs = n * n
        if lhs != rhs:
            print(f"COUNTEREXAMPLE FOUND at n={n}: sum_odd({n})={lhs} != {rhs}", file=sys.stderr)
            return 1

    print(
        f"FALSIFICATION PASSED: 0 counterexamples across n=0..{args.max_n} "
        f"and {args.random_trials} random trials."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
