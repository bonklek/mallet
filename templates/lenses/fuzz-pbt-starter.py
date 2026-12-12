#!/usr/bin/env python3
"""Mallet Property-Based Testing & Fuzzing Starter Template (Zero-Dep Python 3).

Provides a deterministic, reproducible PBT/fuzz loop with automatic shrinking
for repos without Hypothesis/cargo-fuzz/fast-check installed (or as a quick
smoke harness before wiring a coverage-guided fuzzer).

Replace `encode`/`decode` and the `prop_*` checks below with your target
functions under test.

Usage:
  python3 fuzz-pbt-starter.py --trials 500 --seed 42

Exit codes:
  0 -> All properties passed across boundary + randomized inputs.
  1 -> Counterexample found (printed with minimal shrunk witness).
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from typing import Any, Callable


# ---------------------------------------------------------------------------
# 1. Target functions under test (replace with imports from your repo)
# ---------------------------------------------------------------------------
def encode_rle(data: str) -> list[tuple[str, int]]:
    """Simple run-length encoder."""
    if not data:
        return []
    out: list[tuple[str, int]] = []
    cur = data[0]
    run = 1
    for ch in data[1:]:
        if ch == cur:
            run += 1
        else:
            out.append((cur, run))
            cur = ch
            run = 1
    out.append((cur, run))
    return out


def decode_rle(runs: list[tuple[str, int]]) -> str:
    """Inverse run-length decoder."""
    return "".join(ch * count for ch, count in runs)


# ---------------------------------------------------------------------------
# 2. Properties & shrinking
# ---------------------------------------------------------------------------
def prop_roundtrip(s: str) -> bool:
    """Round-trip invariant: decode(encode(s)) == s."""
    return decode_rle(encode_rle(s)) == s


def prop_nonempty_runs_positive(s: str) -> bool:
    """Structural invariant: every emitted run has positive count and no adjacent duplicates."""
    runs = encode_rle(s)
    for i, (_, count) in enumerate(runs):
        if count <= 0:
            return False
        if i > 0 and runs[i - 1][0] == runs[i][0]:
            return False
    return True


def shrink_string(s: str, predicate: Callable[[str], bool]) -> str:
    """Greedy delta-debugging shrinker: returns a minimal failing string."""
    best = s
    changed = True
    while changed and len(best) > 0:
        changed = False
        # Try halving first, then single-character deletions
        for candidate in (best[: len(best) // 2], best[len(best) // 2 :]):
            if len(candidate) < len(best) and not predicate(candidate):
                best = candidate
                changed = True
                break
        if changed:
            continue
        for idx in range(len(best)):
            candidate = best[:idx] + best[idx + 1 :]
            if not predicate(candidate):
                best = candidate
                changed = True
                break
    return best


# ---------------------------------------------------------------------------
# 3. Generators (boundary + randomized)
# ---------------------------------------------------------------------------
def boundary_inputs() -> list[str]:
    return [
        "",
        "a",
        "aa",
        "ab",
        "aba",
        "aaaaabbbbbccccc",
        "\x00",
        "\x00\x00\n\t ",
        "λ" * 5 + "🚀" * 3,
    ]


def random_inputs(seed: int, trials: int, max_len: int) -> list[str]:
    rng = random.Random(seed)
    alphabet = "abc01 \n\x00λ"
    return [
        "".join(rng.choice(alphabet) for _ in range(rng.randint(0, max_len)))
        for _ in range(trials)
    ]


def run_suite(trials: int, seed: int, max_len: int) -> dict[str, Any]:
    properties: list[tuple[str, Callable[[str], bool]]] = [
        ("roundtrip", prop_roundtrip),
        ("nonempty_runs_positive", prop_nonempty_runs_positive),
    ]
    cases = boundary_inputs() + random_inputs(seed=seed, trials=trials, max_len=max_len)

    for prop_name, prop_fn in properties:
        for idx, case in enumerate(cases):
            try:
                ok = prop_fn(case)
            except Exception as exc:
                shrunk = shrink_string(case, lambda x: _safe_check(prop_fn, x))
                return {
                    "ok": False,
                    "verdict": "CRASH_COUNTEREXAMPLE",
                    "property": prop_name,
                    "seed": seed,
                    "case_index": idx,
                    "error": f"{type(exc).__name__}: {exc}",
                    "original_input": repr(case),
                    "shrunk_input": repr(shrunk),
                }
            if not ok:
                shrunk = shrink_string(case, lambda x: _safe_check(prop_fn, x))
                return {
                    "ok": False,
                    "verdict": "PROPERTY_VIOLATION",
                    "property": prop_name,
                    "seed": seed,
                    "case_index": idx,
                    "original_input": repr(case),
                    "shrunk_input": repr(shrunk),
                }

    return {
        "ok": True,
        "verdict": "ALL_PROPERTIES_PASSED",
        "properties_checked": [name for name, _ in properties],
        "cases_per_property": len(cases),
        "seed": seed,
    }


def _safe_check(prop_fn: Callable[[str], bool], value: str) -> bool:
    try:
        return bool(prop_fn(value))
    except Exception:
        return False


def main() -> int:
    parser = argparse.ArgumentParser(description="Zero-dep PBT/fuzz starter with shrinking.")
    parser.add_argument("--trials", type=int, default=500, help="Randomized cases per property")
    parser.add_argument("--seed", type=int, default=42, help="Deterministic RNG seed")
    parser.add_argument("--max-len", type=int, default=64, help="Max generated string length")
    args = parser.parse_args()

    report = run_suite(trials=args.trials, seed=args.seed, max_len=args.max_len)
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
