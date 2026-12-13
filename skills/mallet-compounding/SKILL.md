---
name: mallet-compounding
description: Measure second-order velocity and rework acceleration via mallet meta measure, invest in high-multiplier repository substrates, and verify rising verified-win throughput without rising rework rate.
---

# Mallet Meta-Compounding & Acceleration

## 1. Trigger & Scope

- **Trigger**: Running `mallet next --lens compounding` (or `--lens meta`), noticing rising rework or repeat-churn files, or allocating the configured `compounding_ratio` budget to second-order velocity upgrades.
- **Archetype**: Second-Order Meta-Hillclimbing (`d²Q/dt²` — accelerates every future first-order `dQ/dt` campaign).
- **Scope**: Upgrading the repository's compounding substrates across 4 leverage categories:
  - `knowledge-compression`: Distilling recurring gotchas, invariants, and dead ends into `.mallet/research/` and concise architecture/contract docs.
  - `feedback-loop-latency`: Cutting local test, typecheck, build, or CI feedback loops so every future Ralph turn runs faster.
  - `procedural-skill-library`: Turning repeated multi-step fixes into reusable scripts, generators, templates, or repo-local skills.
  - `evaluator-hardening`: Adding locked verifiers, contract dependencies, property/fuzz oracles, or CI gates that catch regressions before merge.
- **Hard Rule**: Never treat meta-work as unmeasured refactoring. Every substrate upgrade MUST target a measurable bottleneck reported by `mallet meta measure` and improve downstream throughput or cut rework.
- **Reference**: [`docs/learnings/compounding-and-meta-hillclimbing.md`](../../docs/learnings/compounding-and-meta-hillclimbing.md), [`docs/config-reference.md`](../../docs/config-reference.md), [`docs/architecture.md`](../../docs/architecture.md).

## 2. Pre-flight

1. **Measure baseline compounding velocity, rework rate, and substrate density**:
   ```bash
   python3 <mallet>/tools/mallet.py meta measure --repo <target> --format json
   ```
   Inspect `recent` vs. `prior` windows (`verified_wins`, `rework_rate_pct`, `repeat_churn_files`), `knowledge_substrate`, `acceleration.trajectory`, and ranked `meta_leverage_opportunities`.
2. **Check active policy and shared research** before selecting a substrate upgrade:
   ```bash
   python3 <mallet>/tools/mallet.py ambition explain --repo <target>
   python3 <mallet>/tools/mallet.py research lookup "" --dead-ends-only --repo <target>
   ```
3. **Confirm baseline test suite passes** so you can attribute downstream speed or rework gains cleanly.

## 3. Execution Loop

1. **Select the #1 `meta_leverage_opportunities` item** in a fresh context (Ralph hygiene; see [`docs/learnings/ralph-mode.md`](../../docs/learnings/ralph-mode.md)).
   - High `repeat_churn_files` or rising `rework_rate_pct`? Prioritize `evaluator-hardening` or `knowledge-compression`.
   - Slow edit-test cycles blocking throughput? Prioritize `feedback-loop-latency`.
   - Repeated manual multi-step patterns across PRs? Prioritize `procedural-skill-library`.
2. **Define a falsifiable acceleration hypothesis** before editing. For example: *"A contract-dependency rule plus fast local smoke runner cuts edit-verify time 4x and stops repeat churn in `src/api/`."*
3. **Implement the bounded substrate upgrade**:
   - Keep the change cohesive, zero-bloat, and immediately usable by both humans and fresh-context agents.
   - Add automated tests or oracle checks proving the new substrate works deterministically.
4. **Re-run `mallet meta measure` and verify downstream metrics**:
   ```bash
   python3 <mallet>/tools/mallet.py meta measure --repo <target> --format json
   ```
   Confirm `knowledge_substrate` density improved, local feedback latency dropped (if targeted), and rework rate did not rise.
5. **3-Tier Plateau Escalation** (if `acceleration.trajectory` stays in `diminishing_returns`):
   - **Tier 1 (Prior-Art Research)**: Run [`mallet-prior-art`](../mallet-prior-art/SKILL.md) to survey build-graph caching, test-selection, or formal-oracle patterns.
   - **Tier 2 (Island Branch)**: Prototype a deeper tooling or architecture seam on an isolated branch and benchmark before/after turn latency.
   - **Tier 3 (Stop & Log Dead Ends)**: Revert speculative meta-tooling that adds complexity without measurable acceleration, log it in `.mallet/research/` (`dead_ends[]`), and return to first-order campaigns.

## 4. Verification Gate

A `compounding` upgrade is **ONLY** accepted when ALL of the following hold:
- **Grounded in `mallet meta measure`**: Targets a concrete bottleneck from `meta_leverage_opportunities`, `repeat_churn_files`, or `rework_rate_pct`.
- **Measured Acceleration or Hardening**: Demonstrates a verifiable improvement in feedback-loop latency, substrate coverage (`knowledge_substrate`), or regression-catching oracle strength.
- **Zero Rework or Test Regressions**: Full test suite passes and `rework_rate_pct` does not increase.
- **Zero Dead Meta-Abstraction**: New helpers, skills, or gates are exercised immediately by at least one real workflow or CI check.

## 5. Provenance & Multiplayer Exit

1. **Record provenance for every upgraded substrate file**:
   ```bash
   python3 <mallet>/tools/mallet.py record-audit --lens compounding --files <paths...> --mode pr --repo <target>
   ```
2. **Commit with `Mallet-*` trailers** and include the before/after `mallet meta measure` summary in the PR description.
3. **Persist compounding learnings** (and any rejected meta-tooling dead ends) in `.mallet/research/` via `mallet research add` before returning to first-order `mallet next --ambition high` execution.
