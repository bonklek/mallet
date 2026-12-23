---
name: mallet-metric-grind
description: Continuously optimize a quantitative benchmark, kernel, solver, or model metric against a SHA-256 locked immutable verifier with strict correctness oracles and commit-on-win / reset-on-loss hygiene.
---

# Mallet Metric Grind

## 1. Trigger & Scope

- **Trigger**: Optimizing a well-defined scalar or lexicographic objective (`ops/sec`, `p99_ms`, `fast_p`, compression ratio, validation loss, solver score, pass@k) in a target repository.
- **Archetype**: Continuous Metric Grinder (**does NOT auto-flip to issue generation** when an issue queue empties).
- **Scope**: Iterative algorithmic, structural, and parameter improvements evaluated by an immutable verifier script and correctness oracle.
- **Reference**: [`docs/architecture.md`](../../docs/architecture.md), [`docs/learnings/yukon-regents-hills.md`](../../docs/learnings/yukon-regents-hills.md), [`docs/learnings/metric-grinders.md`](../../docs/learnings/metric-grinders.md).

## 2. Pre-flight

1. **Lock or verify the immutable evaluator** (verifier script, benchmark harness, golden tests, dataset splits) with a strict mutable allowlist and locked build-affecting environment variables:
   ```bash
   # First time (records baseline_commit, allowed_mutable_globs, locked_env):
   python3 <mallet>/tools/mallet.py verify-lock create \
     --run-id <run-id> \
     verifier.sh tests/oracle_test.py \
     --allow-mutable "src/**" \
     --lock-env CFLAGS RUSTFLAGS PYTHONOPTIMIZE \
     --repo <target>
   # Every iteration BEFORE and AFTER edits (fail-closed: checks locked files, uncommitted + committed diffs since baseline_commit, and locked env vars):
   python3 <mallet>/tools/mallet.py verify-lock check .mallet/locks/<run-id>.lock.json --repo <target>
   ```
   **Hard Rule**: Never modify any locked file, touch files outside `--allow-mutable`, or alter locked build/env flags. Any lock mismatch invalidates the run immediately.
2. **Initialize, list, or load the disk-backed Ralph experiment ledger** (eliminates fresh-context amnesia across iterations):
   ```bash
   # Inspect active experiments:
   python3 <mallet>/tools/mallet.py experiment list --status active --repo <target>
   # First time:
   python3 <mallet>/tools/mallet.py experiment init \
     --run-id <run-id> \
     --metric <metric-name> \
     --direction maximize \
     --plateau-threshold 5 \
     --island main \
     --repo <target>
   # Every fresh-context iteration:
   python3 <mallet>/tools/mallet.py experiment status --run-id <run-id> --repo <target>
   ```
3. **Check `.mallet/research/` for prior experiments and dead ends** so you never retry failed ideas:
   ```bash
   python3 <mallet>/tools/mallet.py research lookup "metric-grind <target-metric>" --repo <target>
   ```
4. **Record the exact baseline score** by running the locked `verifier.sh` on a clean `HEAD`.

## 3. Execution Loop

Follow the strict **commit-on-win / reset-on-loss** loop with fresh context per hypothesis (Ralph hygiene):

1. **Inspect profiler / error breakdown** from the current best commit to identify where metric points are being lost.
2. **Form one falsifiable hypothesis** (one focused change per iteration so wins/losses are attributable).
3. **Implement the patch** touching only mutable target files (never locked verifier or oracle files).
4. **Run the locked verifier atomically (`verify-lock run`) + interleaved A/B statistical gate + correctness oracle**:
   - Execute the locked evaluator via `verify-lock run` (runs `check_lock` BEFORE execution, executes the locked command with a timeout, and runs `check_lock` AFTER execution to close the TOCTOU gap):
     ```bash
     python3 <mallet>/tools/mallet.py verify-lock run .mallet/locks/<run-id>.lock.json --timeout 300 --repo <target>
     ```
   - Confirm correctness oracle passes 100% (no reward hacking, no skipped edge cases, no test overfitting).
   - **Interleaved A/B Benchmark Discipline**: Collect at least 5 interleaved baseline/candidate runs (`A, B, A, B, ...`) to eliminate thermal throttling and background-load drift. Save them into JSON sample files and compare via the statistical gate:
     ```bash
     python3 <mallet>/tools/mallet.py verify-lock compare \
       --baseline /tmp/baseline.json \
       --candidate /tmp/candidate.json \
       --min-runs 5 \
       --min-effect-pct 2.0
     ```
     Accept only when `verify-lock compare` exits `0` with `IMPROVED` (reject `INCONCLUSIVE_NOISE` or `REGRESSED`).
5. **Commit on Win / Reset on Loss & Update the Experiment Ledger**:
   - **Win** (strictly better metric + oracle green + lock intact): Commit the change with the exact before/after metric in the commit message, then record `keep`:
     ```bash
     python3 <mallet>/tools/mallet.py experiment record \
       --run-id <run-id> \
       --score <score> \
       --status keep \
       --commit <short-sha> \
       --island <island-name> \
       --hypothesis "<concise hypothesis>" \
       --repo <target>
     ```
   - **Loss, Noise, or Crash**: Immediately `git checkout -- .` / `git reset --hard` to clean state and record `--status revert` (or `crash`) in `mallet experiment record`. Add one `--failed-gate <constraint-name>` for each observed failed constraint, even when the primary score improved; never invent a gate failure. Log the failed idea in `.mallet/research/` (`dead_ends[]`) with the commit/attempt summary and failure reason.
6. **3-Tier Plateau Escalation** (driven deterministically by `mallet experiment status --run-id <run-id>` when `plateau_triggered: true`):
   - **Tier 1 (`tier1_prior_art`)**: Run [`mallet-prior-art`](../mallet-prior-art/SKILL.md) to discover fundamentally new algorithms or representations.
   - **Tier 2 (`tier2_island_branch`)**: Fork an isolated island branch (MAP-Elites / OpenEvolve style) and pass `--island <branch-name>` + `--parent-iteration <N>` to `mallet experiment record` to track independent island lineage. Compare competing islands directly with:
     ```bash
     python3 <mallet>/tools/mallet.py experiment diff --run-id <run-id> --island-a main --island-b <branch-name> --repo <target>
     ```
   - **Tier 3 (`tier3_stop_and_log`)**: When budget ends or all island hypotheses stall, log all dead ends in `.mallet/research/` and stop cleanly.

## 4. Verification Gate

A `metric-grind` commit is **ONLY** accepted when ALL of the following hold:
- **Lock Integrity**: `python3 <mallet>/tools/mallet.py verify-lock check <lockfile> --repo <target>` passes before and after the run (including committed/uncommitted diff check against `--allow-mutable` and `--lock-env`).
- **Correctness Oracle**: Full correctness suite passes with zero relaxed tolerances or bypassed checks.
- **Statistically Separated Metric Win**: Interleaved A/B samples pass `python3 <mallet>/tools/mallet.py verify-lock compare --baseline <json> --candidate <json> --min-runs 5 --min-effect-pct 2.0` (`IMPROVED`, not `INCONCLUSIVE_NOISE`).
- **Anti-Reward-Hacking Check**: Patch generalizes to the true objective (no hardcoded benchmark inputs, no disabled assertions, no caching across independent benchmark cases unless permitted by the spec).

## 5. Provenance & Multiplayer Exit

1. **Record audit provenance** for the modified target files on winning checkpoints:
   ```bash
   python3 <mallet>/tools/mallet.py record-audit --lens metric-grind --files <paths...> --mode pr --repo <target>
   ```
2. **Generate a PR-ready island leaderboard summary** and include `Mallet-*` trailers plus `Best-Metric`, `Baseline-Metric`, and lockfile path in the commit/PR body:
   ```bash
   python3 <mallet>/tools/mallet.py experiment summary --run-id <run-id> --format markdown --repo <target>
   ```
3. **Close the experiment ledger** once the budget is exhausted, target threshold is reached, or Tier 3 stop fires (prevents finished runs from lingering in `mallet status` / `mallet next`):
   ```bash
   python3 <mallet>/tools/mallet.py experiment close --run-id <run-id> --status completed --reason "<final metric / stop reason>" --repo <target>
   ```
4. **Log all dead ends** in `.mallet/research/` via `mallet research add` so peer workers on other island branches never repeat failed experiments.
