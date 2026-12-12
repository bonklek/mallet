#!/usr/bin/env python3
"""Immutable correctness + timing benchmark harness for metric-grind-demo.

Generates a deterministic synthetic corpus and query batch, verifies exact
query results against an independent reference implementation, measures
wall-clock latency across N runs, and emits JSON samples compatible with
`mallet verify-lock compare`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import statistics
import sys
import time
from pathlib import Path

from src.indexer import search_corpus

_REF_WORD_RE = re.compile(r"[a-z0-9]+")


def build_workload(
    num_docs: int = 350,
    words_per_doc: int = 45,
    num_queries: int = 40,
    seed: int = 42,
) -> tuple[list[str], list[list[str]]]:
    rng = random.Random(seed)
    vocab = [f"term{i:03d}" for i in range(120)]
    docs = [
        " ".join(rng.choices(vocab, k=words_per_doc))
        for _ in range(num_docs)
    ]
    queries = [
        rng.sample(vocab, k=rng.choice([2, 3]))
        for _ in range(num_queries)
    ]
    return docs, queries


def reference_digest(docs: list[str], queries: list[list[str]]) -> str:
    """Compute an independent reference SHA-256 digest of expected results."""
    inverted: dict[str, set[int]] = {}
    for doc_id, doc in enumerate(docs):
        for tok in set(_REF_WORD_RE.findall(doc.lower())):
            inverted.setdefault(tok, set()).add(doc_id)

    expected: list[list[int]] = []
    for query in queries:
        sets = [inverted.get(t.lower(), set()) for t in query]
        common = sorted(set.intersection(*sets)) if sets else []
        expected.append(common)

    encoded = json.dumps(expected, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def result_digest(results: list[list[int]]) -> str:
    encoded = json.dumps(results, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Correctness + timing verifier for indexer.")
    parser.add_argument("--runs", type=int, default=5, help="Number of timed runs (default: 5)")
    parser.add_argument("--warmup", type=int, default=1, help="Warmup runs before timing (default: 1)")
    parser.add_argument("--out", type=Path, default=None, help="Optional JSON output path for samples")
    args = parser.parse_args(argv)

    docs, queries = build_workload()
    expected_sha = reference_digest(docs, queries)

    # Warmup + correctness check
    for _ in range(max(1, args.warmup)):
        out = search_corpus(docs, queries)
        actual_sha = result_digest(out)
        if actual_sha != expected_sha:
            print(
                f"CORRECTNESS FAILURE: expected digest {expected_sha}, got {actual_sha}",
                file=sys.stderr,
            )
            return 1

    samples_ms: list[float] = []
    for _ in range(args.runs):
        t0 = time.perf_counter()
        out = search_corpus(docs, queries)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        if result_digest(out) != expected_sha:
            print("CORRECTNESS FAILURE during timed run", file=sys.stderr)
            return 1
        samples_ms.append(round(elapsed_ms, 4))

    median_ms = round(statistics.median(samples_ms), 4)
    payload = {
        "metric": "query_batch_ms",
        "direction": "minimize",
        "samples": samples_ms,
        "median_ms": median_ms,
        "digest": expected_sha,
    }

    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    print(f"VERIFIER OK: median={median_ms:.4f} ms (runs={args.runs}, samples={samples_ms})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
