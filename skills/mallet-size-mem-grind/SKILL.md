---
name: mallet-size-mem-grind
description: Continuous metric-grinding lens for binary size, JS/WASM bundle size, Docker image size, peak RSS memory, and cold-start latency using mallet verify-lock bench, verify-lock check, and mallet experiment.
---

# `mallet-size-mem-grind`

Systematically shrink binary size, frontend/WASM bundle bytes, container image footprint, peak RSS memory, and cold-start latency using **locked measurement harnesses** and **interleaved A/B benchmarking**.

See [docs/learnings/expanded-domains.md](../../docs/learnings/expanded-domains.md) and [docs/learnings/metric-grinders.md](../../docs/learnings/metric-grinders.md) for measurement traps and anti-gaming guardrails.

---

## 1. Trigger & Scope

Invoke this lens (**Continuous Metric Grinder** archetype) when reducing resource footprint directly improves user experience, deployment speed, or infrastructure cost:

- **JS / CSS / WASM bundle size** (gzip/brotli transfer bytes, tree-shaking, lazy chunk splitting, duplicate dependency removal)
- **Compiled binary / Docker image size** (stripped release artifacts, static vs. dynamic deps, multi-stage Docker builds, dead code/assets)
- **Peak RSS memory & allocations** (streaming vs. buffering, arena/pool reuse, compact structs, avoiding unnecessary clones)
- **Cold-start latency** (lazy imports, deferred initialization, reduced dynamic linking / module parse overhead)

---

## 2. Pre-flight (Lock Bench Harness & Initialize Ledger)

```bash
# 1. Check repo status and prior size/memory dead ends
python3 <mallet>/tools/mallet.py status --repo . --format text
python3 <mallet>/tools/mallet.py research lookup "size-mem-grind" --repo .
python3 <mallet>/tools/mallet.py research lookup "" --dead-ends-only --repo .

# 2. Adapt templates/lenses/size-mem-bench.sh and LOCK the bench + correctness oracle
python3 <mallet>/tools/mallet.py verify-lock create \
  bench/size-mem-bench.sh tests/correctness_oracle.py \
  --run-id <run-id> \
  --metric-direction minimize \
  --allow-mutable "src/**" "Dockerfile" \
  --lock-env RUSTFLAGS CFLAGS NODE_ENV \
  --repo .

# 3. Initialize the persistent Ralph-mode experiment ledger
python3 <mallet>/tools/mallet.py experiment init \
  --run-id <run-id> \
  --metric peak_rss_bytes \
  --direction minimize \
  --plateau-threshold 5 \
  --island main \
  --repo .
```

Use [templates/lenses/size-mem-bench.sh](../../templates/lenses/size-mem-bench.sh) to emit reproducible byte/RSS/cold-start measurements compatible with `mallet verify-lock compare` and `mallet experiment record`.

---

## 3. Execution Loop (Profile-Guided Ralph Hygiene)

1. **Profile BEFORE editing:** Identify the largest actual contributors (`bloaty`, `cargo-bloat`, `webpack-bundle-analyzer`, `esbuild --metafile`, `dive`, `tracemalloc`, `/usr/bin/time -l` / `-v`, `python3 -X importtime`). Never guess.
2. **Apply one focused optimization** inside `--allow-mutable`. For example, remove a heavy transitive import on startup, stream a large payload instead of buffering, split cold code into a lazy chunk, or shrink a bloated struct.
3. **Run correctness oracle + lock check first:**
   - All existing unit/integration tests must pass (never trade away correctness, safety checks, or required functionality for smaller size).
   - Run `python3 <mallet>/tools/mallet.py verify-lock check .mallet/locks/<run-id>.lock.json --repo .`.
4. **Measure with interleaved A/B benchmarking (for noisy RSS/cold-start metrics) or exact byte diff:**
   ```bash
   python3 <mallet>/tools/mallet.py verify-lock bench \
     --baseline-cmd "bash bench/size-mem-bench.sh --ref HEAD" \
     --candidate-cmd "bash bench/size-mem-bench.sh --ref WORKTREE" \
     --runs 7 --order abba --direction minimize --min-effect-pct 2.0 \
     --baseline-out /tmp/size_base.json --candidate-out /tmp/size_cand.json \
     --repo .
   ```
   Record the outcome in the experiment ledger:
   ```bash
   python3 <mallet>/tools/mallet.py experiment record \
     --run-id <run-id> \
     --score <measured-value> \
     --status <keep|revert|crash> \
     --island main \
     --hypothesis "<specific footprint reduction>" \
     --repo .
   ```
   Commit on verified win; revert on loss or `INCONCLUSIVE_NOISE`.

**3-Tier Plateau Escalation** (driven by `experiment status` `recommended_escalation`):
- **Tier 1 (`tier1_prior_art`):** Re-profile the updated artifact/memory map and check `.mallet/research/` for architectural footprint patterns.
- **Tier 2 (`tier2_island_branch`):** Test a structural change on a new `--island <name>` (e.g., swapping a heavy dependency, switching to a streaming parser, or reorganizing module boundaries). Compare islands via `mallet experiment diff`.
- **Tier 3 (`tier3_stop_and_log`):** Close the ledger (`mallet experiment close --run-id <run-id>`), record `dead_ends[]` in `.mallet/research/`, and ship verified wins.

---

## 4. Verification Gate

A `size-mem-grind` change is **NOT done** until:

1. **Verifier lock intact:** `mallet verify-lock check .mallet/locks/<run-id>.lock.json --repo .` exits `0` (no tampering with build flags, bench harness, or files outside `--allow-mutable`).
2. **Verified reduction:** `mallet verify-lock bench` / `verify-lock compare` returns `IMPROVED` (exit `0`) with exact before/after numbers (bytes, MiB RSS, or ms cold-start).
3. **Zero functional or throughput regression:** Full test suite passes, and for size/memory reductions, hot-path latency has not regressed beyond acceptable bounds.

---

## 5. Provenance & Multiplayer Exit

1. **Log findings & dead ends** (see [docs/remispec-research-format.md](../../docs/remispec-research-format.md)):
   ```bash
   python3 <mallet>/tools/mallet.py research add \
     --id size-mem-grind/<artifact-slug> \
     --summary "<before/after bytes or RSS, profiler breakdown, and rejected optimizations>" \
     --repo .
   ```
2. **Record audit provenance & generate `Mallet-*` trailers** (see [docs/audit-provenance.md](../../docs/audit-provenance.md)):
   ```bash
   python3 <mallet>/tools/mallet.py record-audit \
     --lens size-mem-grind \
     --files <modified-source-files...> \
     --mode pr \
     --repo .
   ```
3. **Multiplayer exit:** Commit verified footprint wins with `Mallet-*` trailers and include exact before/after numbers and measurement commands in the PR description.
