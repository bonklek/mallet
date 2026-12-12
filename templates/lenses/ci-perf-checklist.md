# CI Performance Optimization Checklist (`mallet-ci-perf`)

Copy this template into your PR description, issue body, or working notes before modifying any CI workflow or build configuration.

---

## 1. Critical-Path Waterfall (Profile Before Editing)

Source run(s): `<gh run view <id> --json jobs | JUnit XML | build trace>`

| Job / Stage | Critical Path? | Baseline Cold (s) | Baseline Warm (s) | Candidate Cold (s) | Candidate Warm (s) | Delta (s / %) |
| :--- | :---: | ---: | ---: | ---: | ---: | ---: |
| `checkout + setup` | Yes / No | | | | | |
| `dependency-install` | Yes / No | | | | | |
| `build / compile` | Yes / No | | | | | |
| `unit-tests` (shards: `N`) | Yes / No | | | | | |
| `lint / typecheck` | Yes / No | | | | | |
| **Critical-Path Wall-Clock (`ci_critical_path_seconds`)** | **Yes** | | | | | |

---

## 2. Cache Hit-Rate & Hygiene Checklist

- [ ] **Content-addressed keys**: Cache keys hash lockfiles/toolchain versions (`hashFiles(...)`), never mutable branch names alone.
- [ ] **Cold-cache correctness**: Verified workflow passes cleanly when the cache is completely empty (miss path works).
- [ ] **Warm-cache hit verified**: Second run logs explicit cache hit for dependencies, compiler (`sccache`/BuildKit), or build outputs.
- [ ] **Docker layer ordering**: Frequently changing app source is copied *after* OS packages and dependency installation layers.
- [ ] **No cross-PR cache poisoning**: PR branches cannot overwrite `main` base caches; restore-keys fall back safely.
- [ ] **Checkout depth tuned**: `fetch-depth: 1` (or sparse checkout) used only where full git history is unneeded; `fetch-depth: 0` retained for provenance/lock-verification jobs.

---

## 3. Anti-Gaming Test-Count & Required-Gate Preservation

| Invariant | Baseline | Candidate | Verified? |
| :--- | ---: | ---: | :---: |
| Required status checks executed | | | [ ] |
| Total tests executed (unit + integration) | | | [ ] |
| Skipped / xfailed tests (must not increase) | | | [ ] |
| Lint / typecheck / security gates active | | | [ ] |
| `mallet verify-lock check <lockfile>` exit code | `0` | `0` | [ ] |

- [ ] **Zero dropped tests**: No test files excluded, no `-k` narrowing, no assertions weakened.
- [ ] **No retry-masking of flakes**: Flaky tests were root-caused rather than hidden behind blind retry loops.
- [ ] **Affected-path safety**: Shared core/config changes and `main` pushes still trigger the full required suite.

---

## 4. Runner-Minute & Cost Accounting

| Metric | Baseline | Candidate | Delta |
| :--- | ---: | ---: | ---: |
| Critical-path wall-clock (`ci_critical_path_seconds`) | `s` | `s` | `%` |
| Total billable runner-minutes (sum across all jobs/shards) | `min` | `min` | `%` |
| Max concurrent runners (shards / matrix jobs) | | | |
| Paired comparison verdict (`mallet verify-lock compare`) | — | `IMPROVED / NO_CHANGE` | |
