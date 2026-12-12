# Query Performance Grinding Checklist (`query-perf`)

Use this checklist before and after every iteration when running the `mallet-query-perf` lens.

## 1. Lock the Benchmark Harness & Seed Dataset

- [ ] **Deterministic seed cardinality**: Lock the seed generator or fixture dump (`mallet verify-lock create ...`) with realistic production-like row counts and skew (e.g., Zipfian distributions, not 10-row unit fixtures where sequential scans beat indexes).
- [ ] **Exact result-set parity**: Hash or sort-compare query output rows (including `NULL` ordering and tie-breakers) against a locked reference digest so optimizations cannot silently drop rows or change semantics.
- [ ] **Cache & planner hygiene**:
  - Run `ANALYZE` after seeding or index changes so planner statistics reflect reality.
  - Record whether runs are warm-cache or cold-cache and keep buffer state consistent across interleaved baseline/candidate runs (`mallet verify-lock bench --order abba`).
  - Disable or flush application-level query caches unless caching itself is the explicitly scoped optimization.

## 2. Capture `EXPLAIN (ANALYZE, BUFFERS)` Before & After

| Metric | Baseline | Candidate | Notes |
| --- | ---: | ---: | --- |
| Planning time (ms) | | | |
| Execution time (ms) | | | |
| Shared buffer hits / reads | | | Watch for hidden disk I/O |
| Rows removed by filter | | | High ratio signals missing/selective index |
| Sort / Hash spill to disk | | | Check `work_mem` / temp files |
| N+1 query count per request | | | Assert query-count ceiling in test |

## 3. Index & Write-Amplification Guardrails

- [ ] **Write amplification check**: For every new or widened index, measure `INSERT` / `UPDATE` / `DELETE` throughput and index size growth on the locked dataset.
- [ ] **Redundant index check**: Verify the new index does not duplicate an existing left-prefix index (e.g., `(a)` when `(a, b)` already exists).
- [ ] **Locking / online DDL safety**: Confirm production index creation uses non-blocking DDL (`CREATE INDEX CONCURRENTLY` in Postgres, `ALGORITHM=INPLACE, LOCK=NONE` in MySQL) and document rollback (`DROP INDEX CONCURRENTLY`).
- [ ] **Parameterized plan stability**: Test across at least 3 parameter selectivity buckets (empty, median, heavy-hitter) to avoid overfitting a plan to a single constant.

## 4. Verification & Provenance Exit

- [ ] `mallet verify-lock check <lockfile>` passes (seed script, reference digest, and bench harness untouched).
- [ ] `mallet verify-lock compare` reports `IMPROVED` (non-overlapping MAD/IQR bands).
- [ ] Record winning iteration via `mallet experiment record` and emit `Mallet-*` trailers via `mallet record-audit --lens query-perf`.
