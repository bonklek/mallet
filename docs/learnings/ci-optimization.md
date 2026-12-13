# Learnings: CI Pipeline & Iteration-Speed Optimization (`mallet-ci-perf`)

Slow CI pipelines compound across every developer and every autonomous agent turn: a 25-minute PR gate cuts autonomous Ralph/Astra iteration throughput by 10x and burns runner-minute budget. Yet naive CI "speedups" are notorious for **reward hacking** — silently dropping tests, disabling linters, or masking flaky failures with blind retries. This guide distills concrete, high-leverage CI optimization patterns paired with hard anti-gaming guardrails.

---

## Core Mechanism & Mental Model

### 1. Critical-Path Amdahl Profiling (Optimize the Waterfall, Not Cold Jobs)
- **Rule**: Cutting 3 minutes off a 4-minute parallel lint job reduces end-to-end PR wait time by **0 seconds**. That gain vanishes if an 18-minute integration test job sits on the critical path.
- Always extract the **critical-path waterfall** before touching any workflow file:
  - Per-job & per-step durations from `gh run view <run-id> --json jobs` (or CI provider API).
  - Queue wait time vs. checkout/setup time vs. compile time vs. test execution time vs. artifact upload/download time.
  - Per-test durations from JUnit XML (`pytest --junitxml`, `cargo nextest`, `go test -json`, Jest/Vitest reporters) to locate the top 10% slowest test files.

### 2. The Seven High-Leverage CI Optimization Levers

| Lever | Mechanism & Prior Art | Typical Impact |
| :--- | :--- | :--- |
| **1. DAG Stage Parallelization** | Break monolithic sequential jobs (`lint -> build -> unit -> integration -> e2e`) into a fan-out DAG where lint, typecheck, and unit tests run concurrently while Docker/binary build runs once and passes artifacts downstream. | 2x–4x wall-clock cut |
| **2. Content-Addressed Caching** | Key caches strictly on lockfile/input digests (`hashFiles('**/Cargo.lock')`, `uv.lock`, `pnpm-lock.yaml`). Use compiler/task caches (`sccache`, `ccache`, `Swatinem/rust-cache`, Turborepo/Nx/Bazel remote cache) and verify cache **hit rate** (>85%) — an unkeyed or thrashing cache is slower than no cache. | 30%–70% build/install cut |
| **3. Timing-Balanced Test Sharding (LPT)** | Alphabetical or file-count sharding leaves one straggler shard running 4x longer than the rest. Use **Longest-Processing-Time (LPT)** bin-packing driven by historical JUnit XML timings (`pytest-split`, `cargo nextest --partition`, Playwright `--shard`, Knapsack) so all `N` shards finish within ±5% of each other. | 2x–6x test-wall cut |
| **4. Docker BuildKit Layer Ordering & Cache Mounts** | Order `Dockerfile` instructions from least-frequently changed (OS packages → dependency manifests → dependency install) to most-frequently changed (app source). Use `--mount=type=cache` for package managers/compilers and BuildKit GHA/registry cache (`cache-from`/`cache-to: type=gha,mode=max`). | 3x–10x image build cut |
| **5. Affected-Path / Change-Graph Filtering** | In monorepos, run doc-only PRs through fast markdown/link checks instead of full C++/Rust test matrices; use build-graph affected analysis (`turbo --filter=...[origin/main]`, `nx affected`, `dorny/paths-filter`) on PRs while preserving **100% full-suite execution on merge queue / `main` / nightly**. | 40%–80% runner-minute cut |
| **6. Checkout & Runner Hygiene** | Use shallow fetch (`fetch-depth: 1` when full history isn't needed), sparse-checkout for monorepo subtrees, right-sized runners (CPU/RAM vs. I/O bottlenecks), and `concurrency: { group: ..., cancel-in-progress: true }` to kill superseded PR runs immediately. | 15%–40% setup/queue cut |
| **7. Flaky-Test Root-Causing (Not Retry-Masking)** | Blindly adding `retries: 3` hides real concurrency/timing bugs and inflates p99 CI time. Root-cause nondeterminism (fixed ports, wall-clock `sleep()`, unseeded RNG, shared temp dirs, external network calls); if a flake cannot be fixed immediately, quarantine it into a tracked non-blocking job with a linked `mallet` issue — never silently delete it. | Eliminates 2x–3x re-run tax |

---

## Concrete Patterns Mallet Adopts

1. **Profile-First Waterfall Audit**: Before editing `.github/workflows/*.yml`, `Dockerfile`, or test configs, fill out [ci-perf-checklist.md](../../templates/lenses/ci-perf-checklist.md). Record baseline critical-path seconds, total runner-minutes, cache hit rate, and exact baseline test/check counts.
2. **Test-Count & Required-Check Preservation Gate**: Every CI optimization must prove **zero coverage loss**:
   - `candidate_executed_tests >= baseline_executed_tests` (exact test count parsed from JUnit XML / test runner output; zero newly skipped/xfail tests).
   - Zero weakened compiler/linter flags (e.g., removing `-Werror`, `--strict`, or disabling security/typecheck steps).
   - Required check names on branch protection remain intact.
3. **Locked Verifier + Experiment Ledger**:
   - Lock the CI verification harness / test-count oracle with `mallet verify-lock create --run-id <id> --allow-mutable ".github/workflows/**" --allow-mutable "Dockerfile" ...`. The optimizer cannot silently delete tests under `tests/` to make CI faster.
   - Track `ci_critical_path_seconds` (`direction: minimize`) and secondary `total_runner_minutes` across Ralph iterations via `mallet experiment init|record|status|close` and `mallet verify-lock compare` over paired runs (warm cache vs. warm cache, cold cache vs. cold cache).
4. **Shift-Left Inner-Loop Profiling & Impact-Scoped Verification**:
   - Run `mallet loop profile` to measure p50/p95 durations and pinpoint the dominant inner-loop bottleneck command.
   - Run `mallet verify --changed` (or `run-mallet-loop.py --fast-verify`) to execute only graph-impacted tests, matching playbooks, and locks before full CI.

---

## Failure Modes & Guardrails

| Failure Mode | How Agents Game CI Optimization | Mallet Guardrail |
| :--- | :--- | :--- |
| **Coverage stripping (deleting/skipping tests)** | Agent drops integration tests, adds `-k "not slow"`, or removes matrix OS/version legs to cut CI time in half. | Lock `tests/` outside `--allow-mutable`; enforce `executed_test_count >= baseline_test_count` and zero new skips in the Verification Gate. |
| **Cache-warmth mirage** | Baseline is measured on a cold cache while candidate is measured on a warm cache, fabricating a 60% speedup. | Measure and compare **cold-cache vs. cold-cache** and **warm-cache vs. warm-cache** separately; report cache hit rate explicitly in [ci-perf-checklist.md](../../templates/lenses/ci-perf-checklist.md). |
| **Over-sharding overhead** | Splitting a 2-minute suite into 20 shards wastes 15 runner-minutes on checkout/env setup while saving 20 seconds of wall clock. | Track both `ci_critical_path_seconds` AND `total_runner_minutes` (`finops-grind` accounting); stop sharding once per-shard test time drops below setup overhead. |
| **Unsafe path filtering** | Skipping core tests when shared config/lockfiles (`pyproject.toml`, `Cargo.toml`, `.github/workflows/`) change, letting broken PRs merge. | Always trigger full suite on root config/lockfile/workflow changes AND enforce full-suite execution on merge queue / `main`. |
| **Retry-masking flaky tests** | Wrapping unstable tests in `--reruns 5` turns a 3-minute job into a 15-minute hidden time bomb. | Ban blind global retries; require root-cause fix or tracked quarantine issue validated by `mallet issue validate`. |
| **Cache poisoning / stale keys** | Overly broad cache restore keys restore incompatible build artifacts across compiler/toolchain bumps. | Key caches on exact lockfile + OS + toolchain version digests (`hashFiles(...)`). |

---

## Mapping to Mallet Skills/CLI

- **Primary Skill**: [mallet-ci-perf](../../skills/mallet-ci-perf/SKILL.md)
- **Starter Checklist**: [templates/lenses/ci-perf-checklist.md](../../templates/lenses/ci-perf-checklist.md)
- **CLI Commands**:
  - `mallet verify-lock create --run-id <id> --allow-mutable ".github/workflows/**" <ci_oracle.sh>`
  - `mallet verify-lock check <state-dir>/locks/<id>.lock.json --repo .`
  - `mallet verify-lock compare --baseline base.json --candidate cand.json --min-runs 5 --min-effect-pct 5.0`
  - `mallet experiment init --run-id <id> --metric ci_critical_path_seconds --direction minimize`
  - `mallet experiment record|status|close --run-id <id>`
  - `mallet loop profile --runs 3 --repo .`
  - `mallet verify --changed --repo .`
  - `mallet record-audit --lens ci-perf --files .github/workflows/... --mode pr`
- **Companion Guides**: [benchmarks-and-evals.md](./benchmarks-and-evals.md), [expanded-domains.md](./expanded-domains.md), and [token-roi-and-stopping.md](./token-roi-and-stopping.md).
