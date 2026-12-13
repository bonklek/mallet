# Learnings: Expanded Hillclimbing Domains (7 Specialized Lenses)

Beyond core bug, security, efficiency, and formal verification audits, autonomous swarms convert tokens into verified wins across 7 specialized domains. These cover **Property-Based Fuzzing (`fuzz-pbt`)**, **Eval & Prompt Grinding (`eval-grind`)**, **Size & Memory Grinding (`size-mem-grind`)**, and **Query & Index Performance (`query-perf`)**. They also cover **Compatibility & Migrations (`compat-audit`)**, **FinOps Cost Grinding (`finops-grind`)**, and **Privacy & PII Auditing (`privacy-audit`)**.

Each domain fits `mallet`'s two archetypes once domain-specific reward-hacking vectors are locked down. **Exhaustible / Discovery** covers `compat-audit`, `privacy-audit`, and `fuzz-pbt`, while **Continuous Metric Grinder** covers `eval-grind`, `size-mem-grind`, `query-perf`, and `finops-grind`.

---

## Core Mechanism & Mental Model

### 1. Property-Based & Coverage-Guided Fuzzing (`fuzz-pbt`)
- **Mechanism**: Replace hand-written example tests with executable **invariants** over randomized or coverage-guided inputs (Hypothesis, Atheris, `cargo-fuzz`, `fast-check`, QuickCheck). High-signal properties include round-trip (`decode(encode(x)) == x`), idempotence (`f(f(x)) == f(x)`), and metamorphic relations (`len(filter(xs)) <= len(xs)`). Differential equivalence against a simple reference model works well too.
- **Hillclimb Loop**: Identify parsers, serializers, state machines, and boundary math → write property harness → shrink any counterexample to a minimal failing input → commit permanent unit regression test + fix.

### 2. Prompt, Eval & Agent-Harness Grinding (`eval-grind`)
- **Mechanism**: Treat prompts, few-shot selectors, retrieval configs, and agent scaffolds as mutable code. Optimize them against a **cryptographically locked held-out evaluation suite** (`mallet verify-lock`) with persistent iteration/island tracking (`mallet experiment`).
- **Critical Split**: Separate a **dev/tuning split** (inspectable for error analysis) from a **locked held-out test split** (used only for commit/revert gating). Track multi-objective Pareto trade-offs (accuracy vs. latency vs. token cost) across island branches.

### 3. Binary, Bundle & Memory Grinding (`size-mem-grind`)
- **Mechanism**: Use profile-guided reduction for artifact bytes (stripped binary size, gzip/brotli JS bundle, Docker image layers), peak RSS (`max_rss_kb`), or cold-start time. Run attribution tools (`bloaty`, `twiggy`, `webpack-bundle-analyzer`, `dive`, `heaptrack`, `tracemalloc`) before editing.
- **Gate**: Deterministic byte/RSS measurement via `mallet verify-lock bench` paired with a full functional E2E/unit correctness oracle so size cuts never strip required features or error handling.

### 4. Query & Index Performance Grinding (`query-perf`)
- **Mechanism**: Run `EXPLAIN (ANALYZE, BUFFERS)` against a **locked, realistic-cardinality seed dataset** (never a 10-row dev table where sequential scans look instant). Eliminate N+1 queries, full table scans, sort spills, and over-fetching.
- **Dual Metric**: Track both read latency/buffer hits **and** write-amplification / index bloat so adding 12 redundant indexes does not degrade `INSERT`/`UPDATE` throughput.

### 5. API Compatibility & Migration Auditing (`compat-audit`)
- **Mechanism**: Audit wire contracts (OpenAPI, Protobuf, GraphQL, JSON payloads, CLI flags) and database migrations for breaking changes. Catch removed/renamed fields, narrowed types, changed defaults, non-nullable columns without backfill, and locks blocking zero-downtime deploys.
- **Expand-and-Contract Discipline**: Every schema or wire change must support rolling deployment (`old code + new schema` and `new code + old schema`). Verify every migration with an explicit up → down → up rollback check.

### 6. FinOps & Compute/Token Cost Grinding (`finops-grind`)
- **Mechanism**: Optimize **unit cost** (`$/1k requests`, CI runner minutes per PR, LLM tokens per solved task, egress GB, idle storage/compute) attributed to concrete code/config hotspots.
- **SLA Floor**: Every cost reduction is gated by hard correctness, p95 latency, and quality/eval floors — cutting cost by breaking caching, dropping retries, or tanking accuracy scores `0`.

### 7. Privacy & PII Auditing (`privacy-audit`)
- **Mechanism**: Trace personal data (email, IP, tokens, payment/health identifiers) from ingress to every sink: application logs, error trackers, analytics/telemetry, caches, backups, and third-party webhooks. Verify retention TTLs, cascading deletion (DSAR/RTBF), and consent/cookie gating before non-essential trackers fire.

---

## Concrete Patterns Mallet Adopts

| Domain | Archetype | Primary Signal / Oracle | Starter Template |
| :--- | :--- | :--- | :--- |
| **`fuzz-pbt`** | Exhaustible | Shrunk failing counterexample → deterministic regression test | [fuzz-pbt-starter.py](../../templates/lenses/fuzz-pbt-starter.py) |
| **`eval-grind`** | Continuous | Locked held-out eval score + latency/token budget (`verify-lock` + `experiment`) | [eval-grind-verifier.sh](../../templates/lenses/eval-grind-verifier.sh) |
| **`size-mem-grind`** | Continuous | Artifact bytes / peak RSS via `verify-lock bench` + full functional test suite | [size-mem-bench.sh](../../templates/lenses/size-mem-bench.sh) |
| **`query-perf`** | Continuous | `EXPLAIN ANALYZE` buffers/cost on locked realistic seed DB + write-amp check | [query-perf-checklist.md](../../templates/lenses/query-perf-checklist.md) |
| **`compat-audit`** | Exhaustible | Wire-compat diff + expand-and-contract migration & rollback check | [compat-migration-checklist.md](../../templates/lenses/compat-migration-checklist.md) |
| **`finops-grind`** | Continuous | Unit-cost reduction (`$/unit`, CI mins, tokens) under locked latency/quality SLA | [finops-privacy-checklist.md](../../templates/lenses/finops-privacy-checklist.md) |
| **`privacy-audit`** | Exhaustible | Static/runtime PII sink trace + redaction/deletion/consent repro test | [finops-privacy-checklist.md](../../templates/lenses/finops-privacy-checklist.md) |

---

## Failure Modes & Guardrails

| Domain | Primary Failure Mode / Reward-Hacking Vector | Mallet Guardrail |
| :--- | :--- | :--- |
| **`fuzz-pbt`** | Over-constraining generators (`assume()` filtering out 99% of inputs) or testing trivial tautologies (`x == x`). | Track generator discard rate and branch coverage; require shrunk counterexamples to become permanent non-flaky regression tests. |
| **`eval-grind`** | **Eval overfitting**: hardcoding prompt rules for specific test examples or leaking held-out labels into few-shot prompts. | Lock held-out eval fixtures with `mallet verify-lock create --allow-mutable`; reject any edit touching eval scripts or datasets; track generalization across islands in `mallet experiment`. |
| **`size-mem-grind`** | Deleting error handling, stripping polyfills/locales, or disabling debug/telemetry hooks needed in production; swapping to lossy behavior. | Gate every byte/RSS win on full E2E + contract test suite; lock bundler/compiler config (`--allow-mutable` + `--lock-env`). |
| **`query-perf`** | Benchmarking on a tiny 10-row table (planner picks seq-scan regardless), adding excessive indexes that tank writes, or returning stale/unfiltered rows. | Lock realistic-cardinality seed dataset + result-set equivalence oracle via `mallet verify-lock`; check both read `EXPLAIN ANALYZE` and write-path benchmarks. |
| **`compat-audit`** | Testing only fresh-DB migrations while breaking in-place upgrades from `N-1`, or missing omitted optional fields in older clients. | Require `N-1` → `N` upgrade + rollback tests and backward wire-compat fixtures in [compat-migration-checklist.md](../../templates/lenses/compat-migration-checklist.md). |
| **`finops-grind`** | Shifting cost out of the measured bucket (e.g., cutting compute by exploding egress/storage) or silently degrading p99 latency / eval accuracy. | Measure end-to-end unit cost across compute + storage + egress + tokens, gated by locked latency/quality SLA assertions. |
| **`privacy-audit`** | Masking PII in one logger while leaving raw payloads in exception tracebacks, HTTP access logs, or analytics events; soft-delete leaving orphaned PII tables. | End-to-end ingress-to-sink trace matrix + automated log-capture assertion proving zero raw PII patterns leak on both success and error paths. |

---

## Mapping to Mallet Skills/CLI

- **New Skills**:
  - [mallet-fuzz-pbt](../../skills/mallet-fuzz-pbt/SKILL.md)
  - [mallet-eval-grind](../../skills/mallet-eval-grind/SKILL.md)
  - [mallet-size-mem-grind](../../skills/mallet-size-mem-grind/SKILL.md)
  - [mallet-query-perf](../../skills/mallet-query-perf/SKILL.md)
  - [mallet-compat-audit](../../skills/mallet-compat-audit/SKILL.md)
  - [mallet-finops-grind](../../skills/mallet-finops-grind/SKILL.md)
  - [mallet-privacy-audit](../../skills/mallet-privacy-audit/SKILL.md)
- **CLI Commands**:
  - Exhaustible lenses (`compat-audit`, `privacy-audit`, `fuzz-pbt`): `mallet next --lenses compat-audit,privacy-audit,fuzz-pbt`, `mallet scan --lens <lens>`, `mallet record-audit --lens <lens> --files <paths...>`.
  - Continuous grinders (`eval-grind`, `size-mem-grind`, `query-perf`, `finops-grind`): `mallet verify-lock create --run-id <id> --allow-mutable "<glob>" <verifier>`, `mallet verify-lock bench`, `mallet verify-lock compare`, and `mallet experiment init|record|status|close`.
- **Related Docs**: [architecture.md](../architecture.md), [benchmarks-and-evals.md](./benchmarks-and-evals.md), [security-and-sandboxing.md](./security-and-sandboxing.md), and [token-roi-and-stopping.md](./token-roi-and-stopping.md).
