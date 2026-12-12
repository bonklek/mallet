---
name: mallet-autocritique
description: Zoom out to the repository and subsystem level to surface 3-5 high-leverage structural AREAS for 10x rewards instead of marginal single-file micro-nits.
---

# Mallet Autocritique (AREAS-Only Strategic Critic)

## 1. Trigger & Scope

- **Trigger**: Onboarding a repository in `--ambition high` mode, when `mallet next --ambition high` emits `action: "run_autocritique"`, after finishing a campaign, or whenever a swarm starts drifting into low-ROI file-level nits.
- **Archetype**: Strategic Work-Generation (Meta-Skill — feeds [`mallet-campaign`](../mallet-campaign/SKILL.md)).
- **Scope**: System-wide architecture, user-facing critical paths, hottest subsystems, test/CI/build bottlenecks, missing verification oracles, security trust boundaries, and SOTA prior-art gaps.
- **Hard Rule (NEVER VIOLATE)**: You do **NOT** emit single-file micro-nits, cosmetic lint fixes, or isolated patches. You ONLY emit **3–5 structural AREAS** (subsystem- or repo-wide blind spots, compounding leverage points, or 10x reward opportunities) ready for [`mallet-campaign`](../mallet-campaign/SKILL.md).
- **Reference**: [`docs/architecture.md`](../../docs/architecture.md), [`docs/learnings/ambition-and-work-generation.md`](../../docs/learnings/ambition-and-work-generation.md).

## 2. Pre-flight

1. **Generate the automated strategic dossier and inspect cross-lens health, active campaigns, and existing shared research**:
   ```bash
   python3 <mallet>/tools/mallet.py autocritique --repo <target>
   python3 <mallet>/tools/mallet.py status --repo <target>
   python3 <mallet>/tools/mallet.py research lookup "" --repo <target>
   python3 <mallet>/tools/mallet.py research lookup "" --dead-ends-only --repo <target>
   ```
2. **Survey repo purpose, hottest subsystems, and bottlenecks**:
   - Read the target repo's `README.md`, build/CI config, top-churn files (`mallet scan --lens bug-audit --format json --limit 20`), and open issues/PRs.
   - Never propose an AREA that duplicates an active campaign or a logged `dead_ends[]` entry.

## 3. Execution Loop

1. **Zoom out from files to outcomes** in a fresh context (Ralph hygiene). Ask: *"If a senior staff engineer had 1 week and unlimited focus to make this repo 5–10x faster, safer, simpler, or more reliable, what are the 3–5 biggest structural levers?"*
2. **Evaluate across 5 strategic dimensions**:
   - **Critical-Path Performance / Cost**: End-to-end load time, CI wall-clock, query/memory/token unit costs.
   - **Correctness & Reliability Boundaries**: Cross-file invariants, state machines, crash recovery, fuzz/formal-verification gaps.
   - **Security & Privacy Trust Boundaries**: Authz chains, untrusted parsers, PII/secret sinks, supply-chain/CI isolation.
   - **Architectural Leverage**: Coupling knots, duplicated truth sources, missing seams that block fast iteration.
   - **Prior-Art & Capability Gaps**: Established SOTA patterns or missing benchmarks/oracles ([`mallet-prior-art`](../mallet-prior-art/SKILL.md)).
3. **Draft 3–5 sharp AREAS**, each specifying:
   - **Area Title & Blast Radius** (`repo` or `subsystem`, never a trivial single-file nit)
   - **Core Tension & Failure Mode** (why the current design caps quality/speed/reliability)
   - **Quantifiable 10x North Star** (concrete metric or invariant proving a major win)
   - **Candidate Lenses** (which of Mallet's 19 lenses will execute the milestones)
4. **3-Tier Plateau Escalation** (if obvious structural AREAS are exhausted):
   - **Tier 1 (Prior-Art Research)**: Run [`mallet-prior-art`](../mallet-prior-art/SKILL.md) to compare the target repo against external SOTA implementations and benchmarks.
   - **Tier 2 (Cross-Lens Synthesis)**: Combine telemetry from `mallet status` across uncovered lenses (`security`, `formal-verify`, `ci-perf`, `query-perf`, `eval-grind`) to uncover cross-cutting AREAS.
   - **Tier 3 (Stop & Log Dead Ends)**: If the repo is genuinely converged on all high-impact surfaces, record the assessment in `.mallet/research/` and stop cleanly rather than inventing busywork.

## 4. Verification Gate

An `autocritique` output is **ONLY** accepted when ALL of the following hold:
- **Zero Micro-Nits**: Every AREA has `subsystem` or `repo` blast radius and a concrete `major` or `breakthrough` expected reward.
- **Measurable North Star**: Every AREA defines an objective before/after metric, invariant, or verification oracle.
- **Non-Duplicated**: No AREA duplicates an active campaign or active `dead_ends[]` in `.mallet/research/`.

## 5. Provenance & Multiplayer Exit

1. **Hand off top AREAS directly to [`skills/mallet-campaign/SKILL.md`](../mallet-campaign/SKILL.md)** to convert the highest-ROI AREA into a tracked campaign (`mallet campaign init`) with concrete milestones and `major`/`breakthrough` issues.
2. **Persist strategic findings** (and any rejected low-ROI areas) in `.mallet/research/` via `mallet research add` so peer workers and future sessions share the same strategic map.
