# Learnings: Token ROI, Lens Rotation & Clean Stopping

Unbounded autonomous swarms fail in two opposite ways. First, they risk **stopping too early** (abandoning a hard bug or metric after one failed attempt). Second, they risk **burning tokens on diminishing returns** (polishing cold code, filing low-value nitpick issues, or grinding a saturated local optimum). This guide defines quantitative ROI signals, parameter defaults, and concrete decision rules for rotating lenses, spawning island branches, or stopping cleanly.

---

## Core Mechanism & Mental Model

### 1. Yield vs. Churn Across the Two Archetypes
Token ROI means different things for `mallet`'s two hillclimb archetypes (see [architecture.md](../architecture.md)):

| Archetype | High-ROI Signal (Keep Going) | Low-ROI / Stop Signal |
| :--- | :--- | :--- |
| **Exhaustible / Discovery** (`bug-audit`, `security`, `reliability`, `a11y-ux`, `architecture`, `mutation-test`) | High-churn / critical-path files still `never_audited` or `modified_since_audit`; verified failing→passing repro tests or high-severity issues accepted. | `coverage_pct` approaches 100% on priority paths; last `K` audited files yield zero verified bugs; open issue queue hits `max_open_issues`. |
| **Continuous Metric Grinder** (`metric-grind`, `efficiency`, `formal-verify`, `math-proof`) | `verify-lock compare` returns `IMPROVED` above `min_effect_pct`; `remaining_sorry_count` or proof obligations strictly decrease; new island branch climbs steadily. | Active island hits `plateau_threshold` (`plateau_triggered: true`); Tier 1 prior art + Tier 2 island branch both stall (`tier3_stop_and_log`). |

### 2. Core Tunable Knobs

| Parameter | Where Configured | Recommended Default | Tuning Rule |
| :--- | :--- | :--- | :--- |
| `max_open_issues` | `.mallet/config.json` / `mallet issue budget-check` | `15` (small/medium repo), `25` (large monorepo) | Lower (`5–10`) in human-reviewed OSS repos to prevent maintainer DoS; never disable in multiplayer mode. |
| `plateau_threshold` | `mallet experiment init --plateau-threshold N` | `5` (fast unit/kernel bench), `3` (slow build/Lean proof) | Set to the number of consecutive non-improving trials before spending tokens on `mallet-prior-art` or an island fork. |
| `min_effect_pct` | `mallet verify-lock compare --min-effect-pct X` | `2.0` (wall-clock perf), `0.5` (deterministic cycle/byte counts) | Raise to `3.0–5.0` on noisy shared CI runners to avoid paying commit/review overhead for phantom gains. |
| `--max-age-days` | `mallet status` / `mallet research check-stale` | `90` | Lower to `30` in fast-moving repos so invalidated `dead_ends[]` surface promptly for reconsideration. |
| `priority_paths` | `.mallet/config.json` | Critical-path subtrees (`src/auth/`, `src/core/`) | Always populate in monorepos so `mallet scan` spends early tokens on high-impact subsystems rather than dead/low-churn utilities. |

---

## Concrete Patterns Mallet Adopts

### 1. Reading `mallet status` + `mallet experiment list` as an ROI Dashboard
Before launching or continuing a swarm wave, inspect two commands:
```bash
mallet status --forge-json /tmp/open_issues.json --format json
mallet experiment list --format json
```
- **Check `coverage_pct` per lens**: Suppose `bug-audit` is at 95%+ `up_to_date_files` on `priority_paths` while `security` or `reliability` is at 10%. Rotate lenses immediately via `mallet next --lenses security,reliability,efficiency`.
- **Check `issues` vs. `max_open_issues`**: If open issues (local + live `--forge-json`) are near cap, flip the swarm strictly to execution (`mallet next --mode pr`) to drain existing issues before discovering more.
- **Check `experiments`**: Use `mallet experiment list` to spot active runs stuck in `tier1_prior_art`, `tier2_island_branch`, or `tier3_stop_and_log`. Close finished or abandoned ledgers via `mallet experiment close --run-id <id>` so they stop cluttering orchestrator state.
- **Check `research.stale_dead_ends`**: If a recent refactor invalidated old `dead_ends[]`, re-evaluating a previously blocked high-leverage idea often beats brute-forcing new micro-optimizations.

### 2. Decision Matrix: Continue vs. Rotate vs. Escalate vs. Stop

| Observed State | Action | Exact Command / Next Step |
| :--- | :--- | :--- |
| Unclaimed open issues exist & `--mode hybrid\|pr` | **Execute (PR)** | `mallet next --lenses <list> --forge-json ... --prs-json ...` → `claim_issue` |
| Active lens has high-priority unaudited files & under issue cap | **Continue Lens** | `mallet scan --lens <lens> --path <subtree> --limit 5` |
| Active exhaustible lens hits 100% coverage (or 0 findings over 10+ low-churn files) | **Rotate Lens** | Pass ordered rotation to `mallet next --lenses bug-audit,security,reliability,efficiency` |
| Continuous grinder hits `tier1_prior_art` | **Research Pivot** | Invoke [mallet-prior-art](../../skills/mallet-prior-art/SKILL.md) before more local edits |
| Continuous grinder hits `tier2_island_branch` | **Island Fork** | Create isolated branch/worktree, record with `mallet experiment record --island <name>` |
| Continuous grinder hits `tier3_stop_and_log` on all islands | **Stop Cleanly** | Log `dead_ends[]` with `invalidated_when` in `.mallet/research/` + `mallet experiment close --run-id <id>` |
| All lenses in `--lenses` saturated & issue queue drained | **Stop Cleanly** | Exit outer loop (`mallet next` returns `stop`); re-trigger only on new commits or `--min-lens-version` bump |

---

## Failure Modes & Guardrails

| Failure Mode | How Token Waste Manifests | Mallet Guardrail |
| :--- | :--- | :--- |
| **Nitpick / Issue-spam DoS** | Exhausted swarm files low-ROI style or speculative issues just to keep busy. | `max_open_issues` cap enforced via `mallet issue budget-check --forge-json`; strict `Evidence` + `Verification Command` required by `mallet issue validate`. |
| **Sunk-cost grinding on a dead optimum** | Grinder spends 50 iterations chasing 0.2% noise after algorithmic headroom is gone. | `plateau_threshold` + `recommended_escalation` (`tier1_prior_art` → `tier2_island_branch` → `tier3_stop_and_log`) + `verify-lock compare --min-effect-pct`. |
| **Cold-path auditing in monorepos** | Unweighted scan spends tokens auditing deprecated scripts or generated wrappers. | `priority_paths` + 90-day git churn weighting in `mallet scan` + `--path <subtree>` scoping + default generated/vendored ignores. |
| **Zombie experiment ledgers** | Finished runs remain `active` forever, confusing `mallet status` and `mallet next`. | Explicitly close completed/stopped runs with `mallet experiment close --run-id <id>` and audit via `mallet experiment list`. |
| **Re-auditing unchanged code** | Fresh-context turns repeat completed audits on identical file blobs. | Blob-SHA provenance (`mallet scan` skips `up_to_date` files) and `mallet audit-compact --lens <lens>` to keep long-lived manifests fast. |

---

## Mapping to Mallet Skills/CLI

- **ROI & Health Inspection**: `mallet status --forge-json <issues.json> --format json` and `mallet experiment list --format json`.
- **Automated Lens Rotation & Stopping**: `mallet next --lenses <comma-list> --mode hybrid|pr|issue-only --format json` and [templates/loops/ralph-loop.sh](../../templates/loops/ralph-loop.sh).
- **Ledger Lifecycle**: `mallet experiment init|record|status|close|list`.
- **Related Docs**: [architecture.md](../architecture.md), [astra-persistent-mode.md](./astra-persistent-mode.md), and [self-dogfooding-report.md](./self-dogfooding-report.md).
