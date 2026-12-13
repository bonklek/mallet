---
name: mallet-query-perf
description: Profile and grind SQL/ORM query latency, EXPLAIN ANALYZE plan cost, N+1 query storms, and index efficiency against a locked realistic seed dataset while guarding write amplification.
---

# Mallet Query Performance Grind

## 1. Trigger & Scope

- **Trigger**: Optimizing slow database queries, ORM N+1 waterfalls, full-table scans, inefficient joins/sorts, or over-indexed write paths in a target repository.
- **Archetype**: Hybrid / Continuous Metric Grinder (discovers slow query hotspots, then grinds query latency/plan cost against locked seed data).
- **Scope**: SQL/ORM query rewrites, covering/composite/partial indexes, batch loading (`JOIN`/`IN`/DataLoader), keyset pagination replacing `OFFSET`, and pruning redundant indexes that hurt write throughput. Always measure against realistic table cardinalities — never empty dev tables.
- **Reference**: [`docs/learnings/expanded-domains.md`](../../docs/learnings/expanded-domains.md), [`docs/learnings/benchmarks-and-evals.md`](../../docs/learnings/benchmarks-and-evals.md), [`templates/lenses/query-perf-checklist.md`](../../templates/lenses/query-perf-checklist.md).

## 2. Pre-flight

1. **Scan unaudited or modified query/repository/migration files**:
   ```bash
   python3 <mallet>/tools/mallet.py status --repo <target>
   python3 <mallet>/tools/mallet.py scan --lens query-perf --path src/ --repo <target> --limit 10
   ```
2. **Lock the deterministic seed dataset, query benchmark & result-equivalence oracle** (guided by [`templates/lenses/query-perf-checklist.md`](../../templates/lenses/query-perf-checklist.md)):
   ```bash
   python3 <mallet>/tools/mallet.py verify-lock create \
     --run-id <run-id> \
     bench/seed_data.sql bench/query_bench.sh tests/query_equiv_test.py \
     --allow-mutable "src/**" "migrations/**" \
     --repo <target>
   python3 <mallet>/tools/mallet.py experiment init \
     --run-id <run-id> \
     --metric query_p95_ms \
     --direction minimize \
     --plateau-threshold 5 \
     --island main \
     --repo <target>
   ```
3. **Check shared research** for production table cardinalities, write-heavy tables, and previously rejected index/query plans:
   ```bash
   python3 <mallet>/tools/mallet.py research lookup "query sql index explain" --repo <target>
   ```

## 3. Execution Loop

1. **Capture baseline `EXPLAIN (ANALYZE, BUFFERS)` plan and query count** in a fresh context (Ralph hygiene): record execution time, shared buffer hits/reads, rows scanned vs. returned, and total round-trips per request.
2. **Target the #1 query bottleneck** (N+1 loops, sequential scans on large tables, non-sargable predicates wrapping indexed columns in functions, deep `OFFSET` pagination, or unbatched writes).
3. **Implement the query or index optimization** (ensure any new index uses safe online creation such as `CONCURRENTLY` where supported, and check write-amplification overhead).
4. **Verify result equivalence + run interleaved A/B benchmark**:
   - Confirm exact result-set equivalence (same rows, ordering, null handling, and edge cases) against the locked oracle.
   - Run `mallet verify-lock run` and `mallet verify-lock bench` (or `verify-lock compare`) across ≥ 5 interleaved runs to confirm statistically separated improvement.
5. **Commit on Win / Revert on Loss & Record to Ledger**:
   - Record `keep` in `mallet experiment record` on verified speedup + green equivalence + acceptable write cost; otherwise revert, record `revert`, and log the dead end in `.mallet/research/`.
6. **3-Tier Plateau Escalation** (when query planner resists further gains):
   - **Tier 1 (`tier1_prior_art`)**: Run [`mallet-prior-art`](../mallet-prior-art/SKILL.md) to research engine-specific planner patterns (partial/expression indexes, CTE materialization, keyset pagination, materialized views).
   - **Tier 2 (`tier2_island_branch`)**: Prototype a schema denormalization or pre-aggregated summary table on an isolated island branch and compare via `mallet experiment diff`.
   - **Tier 3 (`tier3_stop_and_log`)**: Close the experiment and document planner/schema bottlenecks in `.mallet/research/`.

## 4. Verification Gate

A `query-perf` change is **ONLY** accepted when ALL of the following hold:
- **Locked Seed & Plan Evidence**: Before/after `EXPLAIN ANALYZE` plans and interleaved timings on realistic locked seed cardinality pass `verify-lock compare` (`IMPROVED`).
- **Exact Result Equivalence**: Locked equivalence oracle confirms identical rows, ordering, pagination boundaries, and NULL semantics.
- **Write-Amplification & Migration Safety**: Any added index is justified against write throughput and uses non-blocking migration practices.
- *(In Generation Mode)*: Filed query-perf issues include the `EXPLAIN ANALYZE` plan, seed cardinality, and repro command. Validate them via `python3 <mallet>/tools/mallet.py issue validate <issue-file> --forge-json /tmp/open_issues.json --prs-json /tmp/open_prs.json --repo <target>`.

## 5. Provenance & Multiplayer Exit

1. **Record every audited query/migration file**:
   ```bash
   python3 <mallet>/tools/mallet.py record-audit --lens query-perf --files <paths...> --mode <pr|issue> --repo <target>
   ```
2. **Emit PR-ready summary & close the ledger when finished**:
   ```bash
   python3 <mallet>/tools/mallet.py experiment summary --run-id <run-id> --format markdown --repo <target>
   python3 <mallet>/tools/mallet.py experiment close --run-id <run-id> --status completed --reason "<before/after query p95>" --repo <target>
   ```
3. **Commit with `Mallet-*` trailers** (include before/after `EXPLAIN ANALYZE` summary in PR body) and log rejected plans in `.mallet/research/` via `mallet research add`.
