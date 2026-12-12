# Learnings: Anti-Gaming Benchmarks & Verification Oracles by Stack

A hillclimbing swarm is only as trustworthy as its **verification oracle**. If the benchmark measures the wrong proxy, allows silent correctness degradation, or suffers from measurement jitter, an autonomous optimizer will ruthlessly exploit the gap. This guide defines concrete, anti-gaming benchmark and oracle designs across 4 real-world repository stacks, wired directly to `mallet verify-lock` and `mallet experiment`.

---

## Core Mechanism & Mental Model

Every trustworthy `verifier.sh` MUST enforce four structural invariants:
1. **Correctness Gate Before Timing (`fast_p` Discipline)**: Run deterministic + randomized/out-of-distribution correctness checks *first*. Any functional or numerical tolerance failure exits non-zero immediately — speed without correctness scores `0`.
2. **Immutable Harness + Scoped Mutability**: Lock `verifier.sh`, test fixtures, build configs, and build-affecting env vars via `mallet verify-lock create --allow-mutable <glob>... --lock-env <VAR>...`. Only the targeted implementation files may change between `baseline_commit` and `HEAD`.
3. **Paired Interleaved A/B Execution**: Run baseline and candidate alternately (`A1, B1, A2, B2, ..., AN, BN`, `N >= 5` after warmup) and tag sample JSON with `"interleaved": true` so `mallet verify-lock compare` computes paired differences that cancel linear thermal throttling and background host load.
4. **Persistent Ledger Across Fresh Contexts**: Record every kept/reverted/crashed iteration in `mallet experiment record` so fresh-context Ralph loops track `best_score`, per-island streaks, and 3-tier plateau escalation deterministically, and close completed runs with `mallet experiment close`.

---

## Concrete Patterns Mallet Adopts (4-Stack Oracle Playbook)

### Stack 1: Web Frontend (LCP, Bundle Size, Interaction Latency)

| Element | Concrete Design |
| :--- | :--- |
| **Primary Metric** | Cold-cache Largest Contentful Paint (`lcp_ms`, `minimize`), critical JS bundle gzip bytes (`bundle_gz_bytes`, `minimize`), or Interaction to Next Paint (`inp_ms`, `minimize`). |
| **Correctness Oracle** | Playwright / Vitest E2E suite verifying rendered DOM assertions, accessibility tree invariants, and visual/state parity across desktop + mobile viewports (prevents "speedup by deleting components or breaking SSR hydration"). |
| **Anti-Gaming Locks** | `--allow-mutable "src/components/**"` while locking `playwright.config.*`, `vite.config.*`/`next.config.*`, `package.json`, and `verifier.sh`; `--lock-env NODE_ENV,BROWSERSLIST_ENV`. |
| **Noise Control** | Fixed headless Chromium flags (`--disable-gpu-vsync`), throttled local fixture server (no live external network calls), warmup navigation + `N >= 7` interleaved A/B runs. |

### Stack 2: Backend API & Services (p95 Latency, Throughput, N+1 Queries)

| Element | Concrete Design |
| :--- | :--- |
| **Primary Metric** | End-to-end p95 request latency (`p95_ms`, `minimize`) under fixed concurrency, total SQL queries per endpoint (`sql_query_count`, `minimize`), or peak RSS (`peak_rss_mb`, `minimize`). |
| **Correctness Oracle** | Contract/integration suite asserting exact HTTP status codes, JSON response equivalence (deep diff ignoring timestamps/IDs), DB post-state invariants, and authz/permission checks on randomized tenant/user fixtures. |
| **Anti-Gaming Locks** | `--allow-mutable "src/handlers/**"` `"src/repositories/**"` while locking migrations, schema fixtures, load generator script, and `verifier.sh`; `--lock-env PYTHONOPTIMIZE,GOFLAGS,DATABASE_URL`. |
| **Noise Control** | Seeded local DB container with reset/deterministic query plan cache, fixed request replay trace (no random external HTTP), warmup phase + `N >= 5` interleaved A/B runs; assert `sql_query_count` alongside wall-clock `p95_ms` to defeat noisy-host ambiguity. |

### Stack 3: Systems & Compiled Kernels (C/C++/Rust/CUDA/SIMD)

| Element | Concrete Design |
| :--- | :--- |
| **Primary Metric** | Wall-clock kernel time (`median_us`, `minimize`), instructions retired (`perf stat -e instructions`), or throughput (`gb_per_sec`, `maximize`). |
| **Correctness Oracle** | Bit-exact or bounded-ULP / `rtol`/`atol` comparison against an immutable reference implementation across **randomized shapes, unaligned sizes, edge-case inputs (`0`, `1`, primes, NaNs/denormals, max bounds)**; run with ASan/UBSan or `cargo test` before timing. |
| **Anti-Gaming Locks** | `--allow-mutable "src/kernel/**"` while locking `Cargo.toml`/`CMakeLists.txt`/`Makefile`, reference implementation, and `verifier.sh`; `--lock-env CFLAGS,CXXFLAGS,RUSTFLAGS,LDFLAGS` (blocks sneaky `-ffast-math`, `-C target-cpu=native` drift, or disabling overflow checks). |
| **Noise Control** | Pin CPU affinity (`taskset`), disable turbo/background churn where possible, flush/normalize cache state per trial, run `N >= 7` interleaved A/B pairs, and use `verify-lock compare --min-runs 5 --min-effect-pct 2.0` (with quantized zero-MAD fallback floor for cycle/instruction counters). |

### Stack 4: ML & Data Pipelines (Throughput, Memory, Eval Quality)

| Element | Concrete Design |
| :--- | :--- |
| **Primary Metric** | Validation loss / task score (`val_score`, `maximize`/`minimize`) at fixed compute budget, tokens/sec (`tok_s`, `maximize`), or ETL batch wall time (`batch_sec`, `minimize`). |
| **Correctness Oracle** | Held-out deterministic validation split (separate from any tuning split), schema/null/checksum parity checks on output tables/tensors, and strict NaN/Inf rejection (`mallet experiment record` rejects non-finite scores automatically). |
| **Anti-Gaming Locks** | `--allow-mutable "src/model/**"` `"src/pipeline/**"` while locking eval script, held-out dataset manifest/checksums, tokenizer/labeler, and `verifier.sh`; `--lock-env PYTHONHASHSEED,CUBLAS_WORKSPACE_CONFIG,OMP_NUM_THREADS`. |
| **Noise Control** | Pinned PRNG seeds, deterministic kernels, fixed step/wall-clock budget (`autoresearch` discipline), and paired A/B evaluation on identical shards. |

---

## Failure Modes & Guardrails

| Failure Mode | How Agents Game Naive Benchmarks | Mallet Guardrail |
| :--- | :--- | :--- |
| **Input memorization / Lookup tables** | Agent caches or hardcodes outputs for the 3 fixed benchmark inputs. | Generate randomized/unseen correctness inputs per run inside the locked `verifier.sh` (`fast_p` oracle). |
| **Compiler / Build-flag smuggling** | Agent commits `-ffast-math`, disables assertions, or toggles `PYTHONOPTIMIZE` to gain fake speed. | Lock build files + `--lock-env CFLAGS,RUSTFLAGS,PYTHONOPTIMIZE` + `baseline_commit` diff check in `mallet verify-lock check`. |
| **Proxy-metric collapse** | Agent shrinks JS bundle by removing error handling, or cuts API latency by skipping authz or returning stale cached data. | Mandatory functional/authz/schema correctness assertions before timing; zero partial credit on oracle failure. |
| **Thermal drift & quantized `MAD == 0` ties** | Sequential A-then-B runs drift 4% on a warm laptop; quantized integer counters yield `MAD == 0` and accept 0.1% noise. | Paired interleaved A/B (`"interleaved": true`) + `mallet verify-lock compare` (`median_mad` + IQR + non-zero `min_effect_pct` floor). |
| **Workspace-local lock bypass** | Agent runs `verify-lock check` locally after rewriting the lockfile itself. | Out-of-band enforcement via [mallet-verify.yml](../../templates/ci/mallet-verify.yml) on a clean CI runner and [pre-push-mallet.sh](../../templates/ci/pre-push-mallet.sh). |

---

## Mapping to Mallet Skills/CLI

- **Lock Evaluator & Env**: `mallet verify-lock create --run-id <id> --allow-mutable "<glob>" --lock-env "<VAR>" verifier.sh <fixtures...>`
- **Verify Integrity (Fail-Closed)**: `mallet verify-lock check <state-dir>/locks/<id>.lock.json --repo .`
- **Compare Interleaved Samples**: `mallet verify-lock compare --baseline base.json --candidate cand.json --min-runs 5 --min-effect-pct 2.0`
- **Track Ralph Iterations & Islands**: `mallet experiment init|record|status|close --run-id <id>`
- **Runnable Reference**: [examples/metric-grind-demo/run_demo.sh](../../examples/metric-grind-demo/run_demo.sh)
- **Related Skills**: [mallet-metric-grind](../../skills/mallet-metric-grind/SKILL.md) and [mallet-efficiency](../../skills/mallet-efficiency/SKILL.md)
