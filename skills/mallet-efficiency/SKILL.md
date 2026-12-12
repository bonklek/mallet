---
name: mallet-efficiency
description: Profile repo-specific user-facing latency, startup/load time, CPU, memory, and I/O hotspots; land verified before/after speedups without sacrificing correctness.
---

# Mallet Efficiency

## 1. Trigger & Scope

- **Trigger**: Improving real-world performance in a target repo — user-facing load times, CLI/app startup latency, request p95/p99, memory footprint, database/network round-trips, or build/test throughput.
- **Archetype**: Hybrid (Discovery scan to find hotspots, then iterative profile-guided optimization).
- **Scope**: Measurable hotspots backed by profiler or timing data. Never land micro-optimizations based on intuition alone.
- **Reference**: [`docs/learnings/metric-grinders.md`](../../docs/learnings/metric-grinders.md), [`docs/learnings/ralph-mode.md`](../../docs/learnings/ralph-mode.md).

## 2. Pre-flight

1. **Scan unaudited/modified hot-path files**:
   ```bash
   python3 <mallet>/tools/mallet.py scan --lens efficiency --repo <target> --limit 10
   ```
2. **Check shared research** for prior benchmarks, already-rejected optimizations, and workload definitions:
   ```bash
   python3 <mallet>/tools/mallet.py research lookup "efficiency performance latency" --repo <target>
   ```
3. **Require a grounded target workload before proposing edits**:
   - Look up the repo's grounded **target workload** in `.mallet/research/` (created during [`mallet-bootstrap`](../mallet-bootstrap/SKILL.md)).
   - If none exists yet, **stop and define one first**: document the real user-facing command/endpoint/UI flow, representative input scale, repeatable profiling command, and baseline median/p95 in `.mallet/research/` via `mallet research add`. Do **not** optimize cold paths or synthetic micro-benchmarks without a grounded workload.

## 3. Execution Loop

1. **Capture a clean baseline profile** (multiple runs, record median + p95 + variance) using the repo's native profiler (`cProfile`/`py-spy`, `perf`, `pprof`, Chrome/Lighthouse trace, `cargo flamegraph`, SQL `EXPLAIN ANALYZE`, etc.).
2. **Pick the #1 bottleneck** in a fresh context (Ralph hygiene): focus on high-leverage structural wins first (N+1 queries, redundant I/O, O(N^2) loops, synchronous blocking on cold start, uncached repeated parsing, excessive allocations).
3. **Form a falsifiable hypothesis** (e.g., "Batching `fetch_user` removes 48 round-trips and cuts endpoint p95 by >40%").
4. **Implement the focused optimization** and re-run the exact same profiling workload on the same machine/conditions.
5. **Commit on verified win; revert on noise or regression**: If improvement is within measurement noise or breaks tests, revert immediately.
6. **3-Tier Plateau Escalation** (if 2–3 attempts yield <5% improvement or hit diminishing returns):
   - **Tier 1 (Prior-Art Research)**: Run [`mallet-prior-art`](../mallet-prior-art/SKILL.md) to survey better algorithms, data structures, or caching/batching patterns.
   - **Tier 2 (Island Branch)**: Prototype a deeper structural change (e.g., streaming, precomputation, zero-copy layout) on an isolated branch.
   - **Tier 3 (Stop & Log Dead Ends)**: Revert failed experiments, record the attempted optimization, measured delta, and commit SHA in `.mallet/research/` (`dead_ends[]`), and move to the next hotspot.

## 4. Verification Gate

An `efficiency` change is **ONLY** accepted when ALL of the following hold:
- **Repo-Specific Profiled Before/After Numbers**: Reproducible command + median/p95 before-and-after measurements showing a statistically clear improvement above noise.
- **User-Facing Relevance**: The measured workload reflects real user-facing load time, throughput, or resource cost — not a contrived micro-benchmark disconnected from production paths.
- **Correctness Preserved**: All unit/integration tests pass with identical observable semantics.
- *(In Generation Mode)*: Filed hotspot issues include the profiler command, baseline numbers, and pass `python3 <mallet>/tools/mallet.py issue validate <issue-file> --repo <target>`.

## 5. Provenance & Multiplayer Exit

1. **Record audit provenance**:
   ```bash
   python3 <mallet>/tools/mallet.py record-audit --lens efficiency --files <paths...> --mode <pr|issue> --repo <target>
   ```
2. **Commit with `Mallet-*` trailers** and include the before/after benchmark table in the commit/PR body.
3. **Persist findings**: Log winning patterns (`evidence[]`) and failed optimizations (`dead_ends[]`) in `.mallet/research/` via `mallet research add` so future agents never re-test the same dead end.
