# Learnings: Metric Grinders (AlphaEvolve, OpenEvolve, KernelBench & SWE-Perf)

Metric grinders are **continuous, unbounded hillclimbing loops** targeting a quantitative objective (latency, throughput, memory footprint, compression ratio, accuracy, or kernel speedup) subject to a hard correctness oracle. This document distills operational patterns from **AlphaEvolve**, **OpenEvolve** (island/MAP-Elites evolutionary search), **KernelBench** (`fast_p`), **SWE-Perf**, and **efficiency leaderboards**.

---

## Core Mechanism & Mental Model

### 1. Profile-Guided Mutation (Not Blind Editing)
- Blindly rewriting code "to make it faster" wastes >80% of tokens on cold paths.
- **SWE-Perf** and efficiency leaderboards show that high-leverage optimization always begins with **flamegraph / profiler attribution** on a **realistic, user-facing workload**. Use `perf`, `samply`, `py-spy`, `pprof`, `cargo-flamegraph`, Chrome DevTools traces, or `ncu` for GPU kernels.
- Every mutation must target a measured hotspot representing a material fraction (typically >=10%) of wall-clock time, allocations, or I/O.

### 2. Island & MAP-Elites Evolutionary Search (AlphaEvolve / OpenEvolve)
- Pure greedy single-branch hillclimbing (`commit-on-win`) reliably gets trapped in **local optima**. For example, it micro-optimizes an $O(N^2)$ loop instead of replacing the data structure with an $O(N \log N)$ index.
- **AlphaEvolve** and **OpenEvolve** overcome local optima via two mechanisms:
  - **Islands (Isolated Branches)**: Maintain multiple independent solution lineages (`git worktree` / branches) exploring structurally distinct algorithms. For example, run cache-friendly flat arrays (Island A), lazy incremental evaluation (Island B), and SIMD/vectorized batching (Island C), then periodically migrate winning insights.
  - **MAP-Elites (Quality-Diversity Archive)**: Retain the best candidate in each behavioral/structural niche (e.g., `(algorithm_family, memory_tier)`), not only the single global maximum. Stepping-stone architectures survive long enough to mature.

### 3. Correctness-Gated Speedup Metrics (KernelBench `fast_p`)
- **KernelBench** introduced `fast_p`: the fraction of generated kernels that are **both functionally correct** and **at least `p`x faster** than the baseline. Correctness requires strict numerical tolerance across diverse randomized shapes and inputs.
- Key lesson: **Speed without correctness is scored as 0, never partial credit**. Correctness must also be tested on *randomized / out-of-distribution inputs* (not only the single benchmark input) to defeat lookup-table or input-memorization hacks.

---

## Concrete Patterns Mallet Adopts

1. **Two-Stage Evaluation Contract (`correctness_oracle` → `perf_benchmark`)**:
   - Every `mallet-metric-grind` and `mallet-efficiency` run executes a locked `verifier.sh` ([verifier-contract.schema.json](../../schemas/verifier-contract.schema.json)). It runs full correctness and randomized/edge-case tests *first*, measuring performance only if correctness passes 100%.
2. **Profile-First Mandate**:
   - In `mallet-efficiency`, agents are forbidden from optimizing before profiling the actual user-facing bottleneck and logging the hotspot in `.mallet/research/`. Measure startup/load time, p99 request latency, build time, or render frame time first.
3. **Island Branching & Per-Island Plateau Ledger (`mallet experiment`)**:
   - Every metric-grind run persists its iteration history in `.mallet/experiments/<run-id>.json` (schema: [experiment-ledger.schema.json](../../schemas/experiment-ledger.schema.json)) via `mallet experiment init|record|status`.
   - Across fresh-context Ralph iterations, the ledger rejects non-finite scores (`NaN`/`Inf`) and deterministically tracks global `best_score`/`best_commit`/`best_iteration` alongside **per-island** lineage (`islands{}` via `--island` and `--parent-iteration`).
   - Crucially, `plateau_triggered` and `recommended_escalation` (`continue | tier1_prior_art | tier2_island_branch | tier3_stop_and_log`) use the **active island's** `consecutive_non_improving` streak, not global best. A newly forked Tier 2 island making steady local progress below the global incumbent is never prematurely escalated to `tier3_stop_and_log`.
   - When greedy local hillclimbing stalls for `plateau_threshold` consecutive iterations on an island, `mallet` spawns an isolated git branch/worktree ("island") informed by `mallet-prior-art`. This tests a structurally different algorithm without destabilizing the incumbent `HEAD`.
4. **Interleaved A/B Execution & `median_mad` Zero-MAD Noise Rejection**:
   - Run baseline and candidate in **interleaved A/B order** (`A, B, A, B, ...`, tagged `interleaved: true` in sample JSON) for `N >= 5` trials after cache warmup. Interleaving cancels thermal throttling and background host load instead of biasing one side.
   - Evaluate baseline vs. candidate via `mallet verify-lock compare --baseline <json> --candidate <json> --min-runs 5 --min-effect-pct 2.0` (`stats_policy` method `median_mad`). When quantized or low-variance metrics produce `MAD == 0`, `verify-lock compare` enforces a non-zero fallback floor (`max(mad_band, abs(base_med) * min_effect_pct / 100)`). It also checks IQR (`q25`/`q75`) separation so ties never collapse the noise band to zero.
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

## When a better score still fails the goal

Use a score to choose the next experiment. Use the full set of requirements to decide whether a candidate can replace the incumbent.

In a multi-seed search, several candidates reached the best possible validation score while missing an independent requirement.
The runner also finished entire batches successfully with no qualifying candidate.
The examples below use synthetic data. Each finding includes a proposed change and a test for it.

### A score can hide a failed constraint

Consider a synthetic document parser. Require at least 90 correct results out of 100 on **each** split, valid output on every case, and a package **below** 64 KiB.
Suppose the search minimizes the validation shortfall, `max(0, 90 - correct)`.

| Candidate | Validation correct | Test correct | All outputs valid | Package | Search score | Decision |
| --- | ---: | ---: | --- | ---: | ---: | --- |
| Fast parser | 99 | 84 | Yes | 40 KiB | 0 | Reject on test accuracy |
| Compact parser | 94 | 92 | No | 32 KiB | 0 | Reject on format |
| Cached parser | 96 | 95 | Yes | 64 KiB | 0 | Reject at the size boundary |
| Streaming parser | 93 | 91 | Yes | 48 KiB | 0 | Eligible for replay |

These rows illustrate independent decisions. In a live search, reject format or size failures before spending a test query.
The [experiment ledger](../../schemas/experiment-ledger.schema.json) tracks a scalar best score. A plateau at zero can conceal progress on the remaining constraints.

**Use today.** Keep the measurements beside the ledger in private state. Give the [goal loop](orchestrator-goal-loop.md) a check that recomputes every gate from the same candidate's evidence.
Require a complete set of results before checking the thresholds. A missing seed can otherwise improve the average.

**Proposed change.** Show the closest candidate and its failed gates in the experiment summary. Track the last verified incumbent separately.
Test with the four rows above. Only the final row can advance, and only after an independent replay.

### A locked test set can still influence selection

[Split checks](meta-evaluation.md) detect overlap and changes to test inputs. An unchanged test set can still guide the next hypothesis after each rejection.
A successful replay shows that the saved artifact reproduces the result. An untouched sample tests whether the result transfers.

**Use today.** Select on validation, freeze the candidate digest, then evaluate on fresh cases.
If test feedback shaped later attempts, count those attempts and label the result exploratory.
Report unique cases, paired outcomes per seed, and training budgets. Five seeds on 20 cases yield 100 observations but only 20 distinct cases.

**Proposed change.** Count distinct candidate digests evaluated against each test split across branches and restarts.
Test this by replaying one artifact, then evaluating a second after a restart. Expect two distinct candidates, one replay, and a reuse warning.

### An interrupted batch can leave valid work behind

A worker can finish writing an artifact before its connection drops. A reservation records intent. Recovery also needs evidence of completion.

**Use today.** Check the live job first. Wait if it is running. Once it stops, validate each saved result against the candidate, evaluator, inputs, and seed.
Resume missing work only. Keep the incumbent unchanged until the full comparison passes.

**Proposed change.** Store a completion receipt for each candidate, split, and seed. Bind it to the input, evaluator, and artifact digests.
Test recovery by interrupting a four-seed batch after two writes. With two matching receipts, rerun only the missing seeds.
If the worker wrote a file but missed its receipt, revalidate the file before accepting it.
Change the evaluator digest and require a new comparison. Refuse to pool results from different evaluator versions.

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
