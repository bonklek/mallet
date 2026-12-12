---
name: mallet-ci-perf
description: Profile CI critical-path wall-clock time and cut pipeline latency via DAG parallelization, caching, timing-balanced sharding, affected-path filtering, and flaky-test root-causing without dropping tests or weakening gates.
---

# Mallet CI Performance (`mallet-ci-perf`)

## 1. Trigger & Scope

- **Trigger**: Slow CI pipelines, long PR merge queues, bloated runner-minute bills, redundant matrix builds, cold dependency/Docker caches, or flaky-test retries inflating feedback latency.
- **Archetype**: Hybrid (Discovery scan across `.github/workflows/`, `Makefile`, `Dockerfile`, build/test configs -> iterative critical-path minimization tracked via `mallet experiment`).
- **Scope**: Measurable critical-path CI wall-clock reductions (`ci_critical_path_seconds`) and runner-minute savings backed by per-job/per-step timing data, with **zero** dropped tests, **zero** weakened assertions, and **zero** skipped required checks.
- **Reference**: [`templates/lenses/ci-perf-checklist.md`](../../templates/lenses/ci-perf-checklist.md), [`docs/learnings/ci-optimization.md`](../../docs/learnings/ci-optimization.md), [`docs/learnings/metric-grinders.md`](../../docs/learnings/metric-grinders.md), [`docs/learnings/ralph-mode.md`](../../docs/learnings/ralph-mode.md).

## 2. Pre-flight

1. **Scan unaudited/modified CI and build files**:
   ```bash
   python3 <mallet>/tools/mallet.py scan --lens ci-perf --repo <target> --limit 10
   ```
2. **Check shared research** for prior CI timing baselines, cache-key pitfalls, and failed pipeline experiments:
   ```bash
   python3 <mallet>/tools/mallet.py research lookup "ci-perf pipeline caching sharding" --repo <target>
   ```
3. **Profile the CI critical path before editing** (never guess which step dominates wall-clock time):
   - Extract per-job and per-step durations from recent green runs (e.g., `gh run view <run-id> --json jobs`), JUnit XML test timings, or build traces (`cargo build --timings`, `pytest --durations=25`, `docker buildx --progress=plain`).
   - Record the baseline waterfall, total runner-minutes, and **exact required check/test count** using [`templates/lenses/ci-perf-checklist.md`](../../templates/lenses/ci-perf-checklist.md).
4. **Lock anti-gaming test-count & gate invariants**:
   - Create an immutable verifier script (or lock the test-count/check-count assertion script) via `mallet verify-lock create` so optimizations cannot silently drop tests, bypass linters, or weaken required checks:
     ```bash
     python3 <mallet>/tools/mallet.py verify-lock create --run-id <run-id> <ci-invariant-checker> --allow-mutable ".github/workflows/*" --repo <target>
     ```
   - Initialize the experiment ledger to track `ci_critical_path_seconds` (`direction: minimize`):
     ```bash
     python3 <mallet>/tools/mallet.py experiment init --run-id <run-id> --metric ci_critical_path_seconds --direction minimize --repo <target>
     ```

## 3. Execution Loop

1. **Attack the #1 critical-path bottleneck** in a single bounded fresh context (Amdahl's Law — speeding up a non-critical parallel job does not cut PR wall-clock time):
   - **DAG Stage Parallelization**: Decouple independent lint, typecheck, unit, and build jobs instead of chaining them serially in one job.
   - **Dependency, Compiler & Docker Layer Caching**: Enable content-addressed caches (`sccache`, BuildKit GHA/registry cache, `uv`/`pip`/`pnpm`/`cargo` caches) with proper lockfile hash keys and cache-friendly `Dockerfile` layer ordering.
   - **Timing-Balanced Test Sharding**: Split heavy test suites across `K` parallel shards weighted by historical JUnit/pytest durations rather than naive alphabetical splits.
   - **Affected-Path / Change-Graph Filtering**: Skip unrelated monorepo packages or docs-only runs using deterministic path filters while preserving full-suite runs on shared core changes and `main`.
   - **Checkout & Environment Tuning**: Use shallow (`fetch-depth: 1`) or sparse checkouts where full git history is unneeded (keep `fetch-depth: 0` for provenance/lock verification jobs), and avoid redundant tool installs across jobs.
   - **Flaky-Test Root-Causing**: Fix non-deterministic sleeps, shared temp dirs, port collisions, or clock dependencies — **never** mask flakiness with blind retries that inflate p95 CI time.
   - **Redundant Matrix Pruning**: Eliminate duplicate OS/runtime combinations that provide zero incremental coverage while keeping required compatibility edges.
2. **Measure paired before/after timings** across repeated runs (or warm-cache vs. cold-cache pairs), then record the trial in the experiment ledger:
   ```bash
   python3 <mallet>/tools/mallet.py experiment record --run-id <run-id> --score <seconds> --status <keep|revert|crash> --hypothesis "<change>" --repo <target>
   ```
3. **Commit on verified win; revert on regression or noise**: Compare paired samples via `mallet verify-lock compare --baseline <base.json> --candidate <cand.json> --direction minimize`. Revert immediately if the speedup is within noise, cache hit rate regresses, or any test/check count drops.
4. **3-Tier Plateau Escalation** (when `mallet experiment status --run-id <run-id>` signals a plateau):
   - **Tier 1 (Prior-Art Research)**: Run [`mallet-prior-art`](../mallet-prior-art/SKILL.md) to investigate remote build caches, incremental compilation, or test-selection tooling.
   - **Tier 2 (Island Branch)**: Prototype a structural pipeline redesign (e.g., composite build artifact handoff or custom runner image) on an isolated island branch.
   - **Tier 3 (Stop & Log Dead Ends)**: Revert stalled changes, log failed approaches + commit SHAs + failure reasons in `.mallet/research/` (`dead_ends[]`), and close the ledger via `mallet experiment close --run-id <run-id> --status completed`.

## 4. Verification Gate

A `ci-perf` change is **ONLY** accepted when ALL of the following hold:
- **Zero Dropped Tests or Weakened Gates (Anti-Gaming Lock)**: `python3 <mallet>/tools/mallet.py verify-lock check <lockfile> --repo <target>` passes, proving executed test count, assertion integrity, and required branch-protection checks are strictly preserved (or increased).
- **Verified Critical-Path Speedup**: Paired before/after timings (and `mallet verify-lock compare --baseline <base.json> --candidate <cand.json> --direction minimize` when multi-run samples are collected) demonstrate a real reduction in `ci_critical_path_seconds` without hiding costs in unbounded runner-minute blowup.
- **Cold- & Warm-Cache Safety**: Workflow succeeds cleanly on a cold cache (cache miss fallback works) and hits the cache on subsequent runs without stale cross-branch pollution.
- *(In Generation Mode)*: Filed CI hotspot issues include the waterfall breakdown, baseline timings, and pass `python3 <mallet>/tools/mallet.py issue validate <issue-file> --repo <target>`.

## 5. Provenance & Multiplayer Exit

1. **Record audit provenance**:
   ```bash
   python3 <mallet>/tools/mallet.py record-audit --lens ci-perf --files <paths...> --mode <pr|issue> --repo <target>
   ```
2. **Generate PR-ready summary & trailers**: Run `python3 <mallet>/tools/mallet.py experiment summary --run-id <run-id> --format markdown --repo <target>` and include the before/after waterfall + runner-minute table from [`templates/lenses/ci-perf-checklist.md`](../../templates/lenses/ci-perf-checklist.md) along with the `Mallet-*` trailers in the commit/PR body.
3. **Persist findings**: Record winning caching/sharding patterns (`evidence[]`) and rejected pipeline experiments (`dead_ends[]`) in `.mallet/research/` via `mallet research add` before exiting.
