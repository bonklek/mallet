# Learnings: Metric Grinders (AlphaEvolve, OpenEvolve, KernelBench & SWE-Perf)

Metric grinders are **continuous, unbounded hillclimbing loops** targeting a quantitative objective (latency, throughput, memory footprint, compression ratio, accuracy, or kernel speedup) subject to a hard correctness oracle. This document distills operational patterns from **AlphaEvolve**, **OpenEvolve** (island/MAP-Elites evolutionary search), **KernelBench** (`fast_p`), **SWE-Perf**, and **efficiency leaderboards**.

---

## Core Mechanism & Mental Model

### 1. Profile-Guided Mutation (Not Blind Editing)
- Blindly rewriting code "to make it faster" wastes >80% of tokens on cold paths.
- **SWE-Perf** and real-world efficiency leaderboards show that high-leverage optimization always begins with a **flamegraph / profiler attribution** (`perf`, `samply`, `py-spy`, `pprof`, `cargo-flamegraph`, Chrome DevTools trace, or `ncu` for GPU kernels) on a **realistic, user-facing workload**.
- Every mutation must target a measured hotspot representing a material fraction (typically >=10%) of wall-clock time, allocations, or I/O.

### 2. Island & MAP-Elites Evolutionary Search (AlphaEvolve / OpenEvolve)
- Pure greedy single-branch hillclimbing (`commit-on-win`) reliably gets trapped in **local optima** (e.g., micro-optimizing an $O(N^2)$ loop instead of replacing the data structure with an $O(N \log N)$ index).
- **AlphaEvolve** and **OpenEvolve** overcome local optima via two mechanisms:
  - **Islands (Isolated Branches)**: Maintain multiple independent solution lineages (`git worktree` / branches) exploring structurally distinct algorithms (e.g., Island A: cache-friendly flat arrays; Island B: lazy incremental evaluation; Island C: SIMD/vectorized batching). Periodically migrate winning insights across islands.
  - **MAP-Elites (Quality-Diversity Archive)**: Retain the best candidate in each behavioral/structural niche (e.g., `(algorithm_family, memory_tier)`), not just the single global maximum, so stepping-stone architectures survive long enough to mature.

### 3. Correctness-Gated Speedup Metrics (KernelBench `fast_p`)
- **KernelBench** introduced `fast_p`: the fraction of generated kernels that are **both functionally correct** (within strict numerical tolerance across diverse randomized shapes/inputs) **and at least `p`x faster** than the baseline.
- Key lesson: **Speed without correctness is scored as 0, never partial credit.** Furthermore, correctness must be tested on *randomized / out-of-distribution inputs* (not just the single benchmark input) to defeat lookup-table or input-memorization hacks.

---

## Concrete Patterns Mallet Adopts

1. **Two-Stage Evaluation Contract (`correctness_oracle` → `perf_benchmark`)**:
   - Every `mallet-metric-grind` and `mallet-efficiency` run executes a locked `verifier.sh` ([verifier-contract.schema.json](../../schemas/verifier-contract.schema.json)) that runs full correctness + randomized/edge-case tests *first*, and only measures performance if correctness passes 100%.
2. **Profile-First Mandate**:
   - In `mallet-efficiency`, agents are forbidden from optimizing before capturing a baseline profile of the actual user-facing bottleneck (startup/load time, p99 request latency, build time, render frame time) and logging the hotspot in `.mallet/research/`.
3. **Island Branching & Per-Island Plateau Ledger (`mallet experiment`)**:
   - Every metric-grind run persists its iteration history in `.mallet/experiments/<run-id>.json` (schema: [experiment-ledger.schema.json](../../schemas/experiment-ledger.schema.json)) via `mallet experiment init|record|status`.
   - Across fresh-context Ralph iterations, the ledger rejects non-finite scores (`NaN`/`Inf`) and deterministically tracks global `best_score`/`best_commit`/`best_iteration` alongside **per-island** lineage (`islands{}` via `--island` and `--parent-iteration`).
   - Crucially, `plateau_triggered` and `recommended_escalation` (`continue | tier1_prior_art | tier2_island_branch | tier3_stop_and_log`) are computed from the **active island's** `consecutive_non_improving` streak — not global best — so a newly forked Tier 2 island starting below the global incumbent while making steady local progress is never prematurely escalated to `tier3_stop_and_log`.
   - When greedy local hillclimbing stalls for `plateau_threshold` consecutive iterations on an island, `mallet` spawns an isolated git branch/worktree ("island") informed by `mallet-prior-art` to test a structurally different algorithm without destabilizing the incumbent `HEAD`.
4. **Interleaved A/B Execution & `median_mad` Zero-MAD Noise Rejection**:
   - Run baseline and candidate in **interleaved A/B order** (`A, B, A, B, ...`, tagged `interleaved: true` in sample JSON) for `N >= 5` repeated trials after cache warmup so thermal throttling and background host load cancel out instead of biasing one side.
   - Evaluate baseline vs. candidate via `mallet verify-lock compare --baseline <json> --candidate <json> --min-runs 5 --min-effect-pct 2.0` (`stats_policy` method `median_mad`). When quantized or low-variance metrics produce `MAD == 0`, `verify-lock compare` enforces a non-zero fallback noise floor (`max(mad_band, abs(base_med) * min_effect_pct / 100)`) plus IQR (`q25`/`q75`) separation so ties never collapse the noise band to zero.
   - Any run whose median gain does not cleanly separate beyond the noise floor returns `INCONCLUSIVE_NOISE` (non-zero exit) and is rejected; only `IMPROVED` advances `HEAD`.
5. **Diff-Targeted Surgical Patches (AlphaEvolve `SEARCH/REPLACE`)**:
   - Prefer minimal, localized mutations per iteration so each commit isolates the exact causal speedup of one idea; reject massive unattributable rewrites unless validated on an island branch.

---

## Failure Modes & Guardrails

| Failure Mode | How It Manifests in Metric Grinders | Mallet Guardrail |
| :--- | :--- | :--- |
| **Reward hacking (direct & indirect)** | Agent hardcodes benchmark outputs, commits edits to transitive imports or build configs (`Cargo.toml`/`Makefile`), drops `.env` overrides, injects unsafe compiler flags (`-ffast-math`, `CFLAGS`, `RUSTFLAGS`, `PYTHONOPTIMIZE`), or weakens float tolerances. | `mallet verify-lock create/check` enforcing SHA-256 hashes, `baseline_commit` diff + working-tree `allowed_mutable_globs` (`--allow-mutable`), and `--lock-env` snapshots + randomized/held-out correctness inputs (`fast_p` discipline). |
| **Hardware jitter / Thermal drift / Zero-MAD ties** | Sequential A-then-B runs suffer thermal throttling or load drift, or quantized metrics with `MAD == 0` collapse the noise band to zero and ratchet phantom speedups. | Interleaved A/B execution (`interleaved: true`) + `mallet verify-lock compare` (`median_mad` with non-zero quantized floor + IQR separation); reject `INCONCLUSIVE_NOISE`. |
| **Local optima plateaus & island conflation** | Agent spends 30 iterations micro-unrolling loops for 0.3% gains, or a newly forked Tier 2 island gets prematurely killed because its early scores are still below the global incumbent, or a `NaN`/`Inf` crash corrupts `best_score`. | Per-island `consecutive_non_improving` escalation in `mallet experiment` (plus strict rejection of non-finite `NaN`/`Inf` scores) driving 3-tier escalation: `mallet-prior-art` → isolated island branch (`git worktree`) → stop and record `dead_ends[]`. |
| **Microbenchmark-vs-reality divergence** | Synthetic microbenchmark speeds up 10x, but end-to-end user-facing latency does not move (Amdahl's Law). | `mallet-efficiency` mandates repo-specific, end-to-end user-facing measurements alongside hotspot profiles. |
| **Benchmark contamination / Drift** | Agent edits benchmark harness or relies on OS page-cache warming from a previous run. | Cryptographic SHA-256 lock (`mallet verify-lock check`) + clean-state harness setup + median-of-`N` trials. |
| **Readability / Maintainability collapse** | Agent introduces 400 lines of unreadable `unsafe` code for a 1.5% gain. | Require minimum speedup threshold proportional to complexity cost; document trade-offs in PR + `.mallet/research/`. |
| **Context rot / Ralph-mode amnesia across iterations** | Long optimization sessions accumulate conflicting profiler dumps, while fresh-context iterations forget `best_score`, streak counts, and island ancestry. | Ralph-style fresh context per iteration backed by `.mallet/experiments/<run-id>.json` (`mallet experiment init|record|status`) for iteration/island continuity and `.mallet/research/` for hotspots and `dead_ends[]`. |

---

## Mapping to Mallet Skills/CLI

- **Continuous Optimization**: [mallet-metric-grind](../../skills/mallet-metric-grind/SKILL.md) (unbounded scalar optimization with locked `verifier.sh`, island branching, and commit-on-win / reset-on-loss).
- **Repo-Specific User-Facing Perf**: [mallet-efficiency](../../skills/mallet-efficiency/SKILL.md) (profile-first hotspot discovery, before/after latency/throughput evidence, no blind edits).
- **Algorithmic Escape Hatch**: [mallet-prior-art](../../skills/mallet-prior-art/SKILL.md) (invoked automatically on plateau to source better data structures/algorithms).
- **CLI Commands**:
  - `python3 <mallet>/tools/mallet.py experiment init --run-id <id> --metric <name> --direction minimize|maximize --plateau-threshold 5`
  - `python3 <mallet>/tools/mallet.py experiment record --run-id <id> --score <float> --status keep|revert|crash --island <name>`
  - `python3 <mallet>/tools/mallet.py experiment status --run-id <id> --format json`
  - `python3 <mallet>/tools/mallet.py verify-lock create --run-id <id> --allow-mutable <glob>... --lock-env CFLAGS,RUSTFLAGS verifier.sh ...`
  - `python3 <mallet>/tools/mallet.py verify-lock check .mallet/locks/<id>.lock.json --repo .`
  - `python3 <mallet>/tools/mallet.py verify-lock compare --baseline base.json --candidate cand.json --min-runs 5 --min-effect-pct 2.0`
  - `python3 <mallet>/tools/mallet.py research lookup "<hotspot>"` / `research add`
  - `python3 <mallet>/tools/mallet.py record-audit --lens efficiency --files <paths...> --mode pr`
