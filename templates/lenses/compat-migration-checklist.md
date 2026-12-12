# Compatibility & Migration Audit Checklist (`compat-audit`)

Use this checklist when auditing API wire contracts and database/schema migrations under `mallet-compat-audit`.

## 1. Wire-Compatibility Matrix (OpenAPI / Protobuf / GraphQL / SDKs)

| Change Type | OpenAPI / REST | Protobuf / gRPC | GraphQL | Verdict |
| --- | --- | --- | --- | --- |
| Add optional request field / argument | Safe | Safe (new tag) | Safe (nullable/default) | Backward-compatible |
| Add required request field without default | Breaking | Breaking | Breaking | **Reject / Version** |
| Remove or rename response field | Breaking | Breaking (never reuse tag; `reserved`) | Breaking (deprecate first) | **Reject / Deprecate** |
| Narrow enum / change field type | Breaking | Breaking (wire type mismatch) | Breaking | **Reject / Version** |
| Change HTTP status code or error code | Breaking | Breaking (gRPC status) | Breaking (error extensions) | **Reject / Version** |
| Reorder / change default pagination or sort | Subtle break | Subtle break | Subtle break | **Verify clients** |

- [ ] Run automated contract diffing where available (`oasdiff`, `buf breaking`, `graphql-inspector`, or locked golden fixtures).
- [ ] Verify unknown-field handling (clients ignore new response fields; servers reject or safely ignore unknown request fields per contract).

## 2. Expand-and-Contract Database Migrations (Zero-Downtime N-1 / N Coexistence)

Every destructive schema change MUST be split across deploy-safe phases so old (`N-1`) and new (`N`) application binaries run concurrently against the same database:

1. **Expand (Deploy 1)**:
   - [ ] Add new nullable column / new table / dual-write triggers or application dual-write.
   - [ ] Avoid full-table rewrites or `ACCESS EXCLUSIVE` locks (e.g., avoid `ADD COLUMN ... NOT NULL` without safe fast default on legacy engines, or `ALTER COLUMN TYPE`).
2. **Backfill & Validate (Deploy 2)**:
   - [ ] Backfill historical rows in bounded, idempotent batches with throttling.
   - [ ] Add `NOT VALID` check constraints first, then `VALIDATE CONSTRAINT` (non-blocking).
   - [ ] Switch reads to new column/table with fallback/parity verification.
3. **Contract (Deploy 3, after N-1 is fully drained)**:
   - [ ] Stop dual-writing to old column/table.
   - [ ] Drop obsolete column/index/table only after confirming zero active readers in telemetry/codebase.

## 3. Rollback & Recovery Verification

- [ ] **Down-migration tested**: Apply `up` → seed representative rows → apply `down` → re-apply `up` cleanly in CI/temp DB.
- [ ] **Data-loss check**: Confirm rollback does not silently truncate or drop data written while version `N` was live.
- [ ] **Feature flag / dark-launch kill switch**: Confirm traffic can revert to `N-1` code paths without requiring an emergency schema rollback.
- [ ] Record findings via `mallet record-audit --lens compat-audit` (or file a `P0`/`P1` issue via `mallet issue create --lens compat-audit`).
