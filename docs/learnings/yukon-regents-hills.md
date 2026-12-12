# Learnings: Yukon, Regents/Baikal, Autoresearch & Hills

This document synthesizes lessons from autonomous hillclimbing and multiplayer research harnesses: **Yukon** research loops, **Regents/Baikal** multiplayer research protocols, Andrej Karpathy's **`autoresearch`**, **`hillclimb.sh`**, and **`autolab-ai/hills`**. Together, they define the operational backbone of trustworthy, concurrent, git-native hillclimbing.

---

## Core Mechanism & Mental Model

### 1. Commit-on-Win, Reset-on-Loss (`autoresearch`, `hillclimb.sh`, `hills`)
- Treat `git HEAD` as the current incumbent best solution.
- Every experiment runs in a tight, fixed-budget loop:
  1. Formulate a single hypothesis and edit only mutable target files.
  2. Execute a deterministic, single-scalar evaluation script (`verifier.sh` / `train.py` fixed time budget).
  3. **Strict improvement + correctness pass** → `git commit` (advance incumbent) and append metrics to an experiment log (`results.tsv` / `.mallet/research/`).
  4. **No improvement, regression, crash, or timeout** → `git reset --hard HEAD` (discard code), but **retain the negative result** in the append-only log so future iterations do not repeat it.

### 2. Cryptographically Immutable Evaluator (`autolab-ai/hills`)
- In autonomous optimization, the #1 failure mode is an agent editing the benchmark, test suite, or timing harness to produce a fake win.
- `autolab-ai/hills` solves this by separating **mutable workspace files** from an **immutable `verifier.sh`** (and its fixtures/oracles), locking the verifier with a cryptographic hash checked *before and after* every agent turn. Any hash mismatch immediately invalidates the run.

### 3. Multiplayer Research Protocols (Yukon, Regents/Baikal)
- Scaling from 1 agent to `N` concurrent agents introduces duplicate work, merge conflicts, and queue starvation.
- **Shared Ledger + Claim/Dedup Discipline**: Agents publish structured findings, open problems, and negative results to a shared, deduplicated ledger so agents build on each other's wins instead of rediscovering the same bottlenecks.
- **Dual-Mode Queue Dynamics**: When a swarm operates on an issue/work queue, draining the queue should not idle the swarm — agents automatically flip from **Execution Mode (PRs)** to **Discovery Mode (Issues/Audits)** to surface the next verified batch of high-value work, *except* in continuous metric grinders where the objective is unbounded and never "drained."

---

## Concrete Patterns Mallet Adopts

1. **Hardened SHA-256 Verifier Locking (`mallet verify-lock`)**:
   - Directly adapted from `autolab-ai/hills` and hardened against indirect reward-hacking vectors.
   - `mallet verify-lock create --run-id <id> --allow-mutable <glob>... --lock-env <VAR>... verifier.sh tests/...` hashes all evaluator scripts, fixtures, and correctness oracles into `.mallet/locks/<id>.lock.json`, records `baseline_commit` (`HEAD` SHA) and `allowed_mutable_globs`, and snapshots build-affecting environment variables (`CFLAGS`, `RUSTFLAGS`, `PYTHONOPTIMIZE`, etc.).
   - Before accepting any commit, `mallet verify-lock check <lockfile> --repo .` fails **closed** (non-zero) if: (a) any locked file SHA-256 differs, (b) **either** `git status --porcelain` **or** `git diff --name-only <baseline_commit>..HEAD` (or pathspec-scoped `.env`/`.env.*` overrides) shows any committed or uncommitted file modified since lock creation outside `allowed_mutable_globs` (blocking transitive-import or build-config tampering across multi-step commits), (c) `baseline_commit` is missing or unreachable after a rebase/shallow clone (`baseline_commit_unreachable`, unless `--allow-missing-baseline` is explicitly passed), or (d) any locked env var changed.
   - **Out-of-Band Enforcement**: Because a lockfile inside the agent's writable workspace is advisory on its own, `mallet` ships drop-in external verification boundaries: [mallet-verify.yml](../../templates/ci/mallet-verify.yml) (GitHub Actions PR gate on a clean runner) and [pre-push-mallet.sh](../../templates/ci/pre-push-mallet.sh) (local git `pre-push` hook) to enforce `verify-lock check`, provenance trailers, and research staleness outside the agent's control.
   - For noisy performance metrics, `mallet verify-lock compare --baseline <json> --candidate <json> --min-runs 5 --min-effect-pct 2.0` enforces `median_mad` statistical separation with a quantized zero-MAD fallback floor (`max(mad_band, abs(base_med) * min_effect_pct / 100)` + IQR separation check) and supports `interleaved: true` A/B sample execution (`IMPROVED` vs. `INCONCLUSIVE_NOISE`).
2. **Git-Native Ratchet (Commit-on-Win / Reset-on-Loss)**:
   - `mallet-metric-grind` and `mallet-efficiency` enforce strict monotonic ratcheting: only verified improvements advance the branch; regressions are reset cleanly while preserving `dead_ends[]` in `.mallet/research/`.
3. **Multiplayer Dual-Mode State Machine & Claim-Lease Protocol**:
   - Adapted from Regents/Baikal multiplayer coordination (documented in [architecture.md](../architecture.md) and [mallet-multiplayer](../../skills/mallet-multiplayer/SKILL.md)).
   - Every multiplayer issue must pass `mallet issue validate --forge-json <open_issues.json> --prs-json <open_prs.json>` with deterministic `Fingerprint` deduplication, `Evidence`, `Acceptance Criteria`, and a concrete `Verification Command` so another agent can pick it up cold and execute it without ambiguity.
   - Before editing code, workers acquire a timed lease via `mallet issue claim <issue-file> --worker <id> --lease-minutes 60 --prs-json <open_prs.json>` (rejecting active leases with `LEASE_HELD` and overlapping live PRs with `OPEN_PR_COLLISION`) and release on completion via `mallet issue release <issue-file> --worker <id> --pr-url <url>`.
4. **Fixed-Budget Experiment Discipline (`autoresearch`)**:
   - Every evaluation uses a fixed, reproducible budget (fixed input corpus, fixed wall-clock window or fixed iteration count, pinned seed) so before/after deltas are statistically comparable rather than noisy.

---

## Failure Modes & Guardrails

| Failure Mode | How It Manifests | Mallet Guardrail |
| :--- | :--- | :--- |
| **Reward hacking (direct, indirect & workspace-local lock bypass)** | Agent edits `verifier.sh`, tweaks build/compiler flags (`-ffast-math`, `CFLAGS`/`RUSTFLAGS`, `PYTHONOPTIMIZE`), commits edits to `Makefile`/helper modules outside target scope, drops `.env` overrides, or rebases away `baseline_commit`. | Fail-closed `mallet verify-lock create/check` (`baseline_commit_unreachable` error, `allowed_mutable_globs`, `--lock-env`) enforced out-of-band via [mallet-verify.yml](../../templates/ci/mallet-verify.yml) and [pre-push-mallet.sh](../../templates/ci/pre-push-mallet.sh). |
| **Noise-chasing (fake wins & quantized MAD collapse)** | Agent commits a 0.4–3% improvement from CPU thermal/ASLR/load drift, or quantized metrics with >50% ties yield `MAD = 0` and collapse the noise band. | Interleaved A/B execution (`A, B, A, B, ...`) + `mallet verify-lock compare` (`median_mad` with non-zero quantized floor + IQR check); reject `INCONCLUSIVE_NOISE` and commit only on `IMPROVED`. |
| **Duplicate multiplayer work & open-PR collisions** | Two agents independently audit the same file, claim the same issue, or edit files already touched by an open PR. | `mallet scan --lens <lens>` + `mallet issue validate --forge-json --prs-json` + `mallet issue claim|release` (`LEASE_HELD`, `OPEN_PR_COLLISION`) + `mallet research lookup`. |
| **Discarding negative knowledge on `git reset`** | `git reset --hard` wipes out the diff *and* the memory of why it failed; next iteration tries it again. | Log `dead_ends[]` (with the pre-reset commit/patch summary & failure reason) into `.mallet/research/` and commit research logs separately or outside the reset scope. |
| **Queue starvation vs. infinite busywork** | Swarm either stalls when issues run dry, or spams low-value nitpick issues to stay busy. | Dual-mode switch (PRs ↔ Issues) gated by strict `mallet issue validate` evidence requirements; continuous metric grinders stay in grind mode until plateau/budget stop. |
| **Self-judgment bias** | Agent evaluates its own PR/issue quality subjectively. | Objective `Verification Command` in every issue; immutable `verifier.sh` in metric grinds; independent verifier role in swarms. |

---

## Mapping to Mallet Skills/CLI

- **Evaluator Immutability & Noise Rejection**: `python3 <mallet>/tools/mallet.py verify-lock create --run-id <id> --allow-mutable <glob>... --lock-env <VAR>... <files...>`, `verify-lock check <lockfile>`, and `verify-lock compare --baseline <json> --candidate <json>` (schema: [verifier-contract.schema.json](../../schemas/verifier-contract.schema.json)).
- **Multiplayer Issue Validation, Claim-Leases & Open-PR Guard**: `python3 <mallet>/tools/mallet.py issue validate <issue-file> --forge-json <open_issues.json> --prs-json <open_prs.json>`, `issue claim <issue-file> --worker <id> --prs-json <open_prs.json>`, and `issue release <issue-file> --worker <id> --pr-url <url>`.
- **Out-of-Band CI Templates**: [templates/ci/mallet-verify.yml](../../templates/ci/mallet-verify.yml) and [templates/ci/pre-push-mallet.sh](../../templates/ci/pre-push-mallet.sh).
- **Shared Negative-Knowledge Ledger**: `python3 <mallet>/tools/mallet.py research lookup/add` under `.mallet/research/`.
- **Skills**:
  - [mallet-metric-grind](../../skills/mallet-metric-grind/SKILL.md) implements the `hills`/`autoresearch` locked-verifier ratchet.
  - [mallet-multiplayer](../../skills/mallet-multiplayer/SKILL.md) implements the Regents/Baikal Dual-Mode (Issues ↔ PRs) coordination protocol.
  - [mallet-efficiency](../../skills/mallet-efficiency/SKILL.md) applies fixed-budget before/after benchmarking to user-facing performance.
