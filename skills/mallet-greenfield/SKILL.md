---
name: mallet-greenfield
description: Discover orthogonal negative-space capabilities across seven greenfield archetypes, write falsifiable 1-PR validation spikes with kill criteria, promote winners to campaigns, and log rejected ideas as dead ends.
---

# Mallet Greenfield Discovery Engine

## 1. Trigger & Scope

- **Trigger**: Running `mallet next --lens greenfield`, receiving `action: "run_greenfield_discovery"` under the exploration dial (`allow_greenfield: true`), or stepping outside existing code to find new product leverage.
- **Archetype**: Strategic Negative-Space Exploration (Meta-Skill — feeds [`mallet-campaign`](../mallet-campaign/SKILL.md)).
- **Scope**: Identifying absent capabilities across 7 orthogonal archetypes that existing file-level audits and exploitation lenses will never surface.
  - `new-workflow`: End-to-end user or operator workflows missing from the repository.
  - `ecosystem-bridge`: Integrations with external tools, forges, editors, or runtimes.
  - `compounding-primitive`: Reusable building blocks that multiply leverage across multiple lenses.
  - `observability-feedback`: Dashboards, telemetry, diagnostics, or closed-loop verification signals.
  - `interactive-surface`: Guided CLI flows, TUI/UI surfaces, or runnable sandboxes.
  - `migration-onboarding`: Zero-friction adoption, auto-detection, or upgrade paths.
  - `adversarial-simulation`: Chaos harnesses, red-team scenarios, or synthetic stress tests.
- **Hard Rule (Anti-Vibes Discipline)**: Never propose vague wishlists or incremental polish on existing files. Every proposal MUST declare `why_absent`, `orthogonal_to`, a falsifiable `user_value_hypothesis`, a 1-PR `validation_spike`, and explicit `kill_criteria`.
- **Reference**: [`docs/config-reference.md`](../../docs/config-reference.md), [`docs/architecture.md`](../../docs/architecture.md), [`docs/learnings/ambition-and-work-generation.md`](../../docs/learnings/ambition-and-work-generation.md).

## 2. Pre-flight

1. **Run the deterministic negative-space profiler**:
   ```bash
   python3 <mallet>/tools/mallet.py greenfield scan --repo <target> --format json
   ```
   Inspect `present_archetypes`, `absent_archetypes`, `negative_space_opportunities`, and `avoid_dead_ends`.
2. **Inspect existing proposals, active campaigns, and shared research** so you never re-propose a rejected idea:
   ```bash
   python3 <mallet>/tools/mallet.py greenfield list --repo <target>
   python3 <mallet>/tools/mallet.py campaign list --repo <target>
   python3 <mallet>/tools/mallet.py research lookup "" --dead-ends-only --repo <target>
   ```
3. **Verify the active exploration policy** via `mallet ambition explain --repo <target>`. Confirm `allow_greenfield` and `exploration_ratio` match the target repository's risk envelope.

## 3. Execution Loop

1. **Step outside existing files and lenses** in a fresh context (Ralph hygiene; see [`docs/learnings/ralph-mode.md`](../../docs/learnings/ralph-mode.md)).
2. **Pick one absent or under-served archetype** from `mallet greenfield scan`. Ask: *"What orthogonal capability is completely absent here that would unlock 5–10x user or swarm leverage?"*
3. **Cross-check prior art** via [`mallet-prior-art`](../mallet-prior-art/SKILL.md) to verify the capability is proven in adjacent ecosystems and not already ruled out in `.mallet/research/`.
4. **Register a falsifiable proposal** with a concrete 1-PR validation spike and explicit kill criteria:
   ```bash
   python3 <mallet>/tools/mallet.py greenfield propose \
     --opportunity-id <slug> \
     --title "<concise capability title>" \
     --archetype <archetype> \
     --why-absent "<structural reason this does not exist today>" \
     --orthogonal-to "<existing lenses or modules this steps outside>" \
     --user-value-hypothesis "<quantified user or operator value hypothesis>" \
     --validation-spike "<bounded 1-PR experiment or prototype command>" \
     --kill-criteria "<objective condition that kills this proposal>" \
     --repo <target>
   ```
5. **Execute the 1-PR validation spike** on an isolated branch (or review the concrete spike evidence) against `kill_criteria`.
6. **Decide cleanly — Promote or Reject**:
   - **Spike succeeds** (passes `user_value_hypothesis` and avoids `kill_criteria`): promote into a `breakthrough` repo-wide campaign via `mallet greenfield promote`.
   - **Spike fails or hits `kill_criteria`**: reject immediately via `mallet greenfield reject`. This marks `status: "rejected_dead_end"` and logs a `dead_end` in `.mallet/research/` automatically.
7. **3-Tier Plateau Escalation** (when greenfield candidates feel speculative):
   - **Tier 1 (Prior-Art Research)**: Survey adjacent tools, RFCs, and user workflows via [`mallet-prior-art`](../mallet-prior-art/SKILL.md).
   - **Tier 2 (Island Branch)**: Build a minimal throwaway prototype on an isolated branch to test feasibility before promoting.
   - **Tier 3 (Stop & Log Dead Ends)**: Reject weak proposals via `mallet greenfield reject` and return control to exploitation campaigns.

## 4. Verification Gate

A greenfield proposal is **ONLY** promoted when ALL of the following hold:
- **Anti-Vibes Schema Complete**: `mallet greenfield propose` accepted non-empty `why_absent`, `orthogonal_to`, quantified `user_value_hypothesis`, 1-PR `validation_spike`, and `kill_criteria`.
- **Non-Duplicated**: No active campaign, existing proposal, or `.mallet/research/` `dead_ends[]` entry already covers the same opportunity.
- **Falsifiable Spike Verified**: The 1-PR validation spike demonstrated concrete signal without triggering `kill_criteria`.
- **Clean Campaign Promotion**: `mallet greenfield promote` creates a schema-valid `breakthrough` campaign under `.mallet/campaigns/` with a quantified north star.

## 5. Provenance & Multiplayer Exit

1. **Promote a winning proposal into a tracked campaign**:
   ```bash
   python3 <mallet>/tools/mallet.py greenfield promote --opportunity-id <slug> --repo <target>
   ```
   Hand off execution to [`skills/mallet-campaign/SKILL.md`](../mallet-campaign/SKILL.md) and [`skills/mallet-multiplayer/SKILL.md`](../mallet-multiplayer/SKILL.md).
2. **Reject a falsified proposal and persist its dead end**:
   ```bash
   python3 <mallet>/tools/mallet.py greenfield reject --opportunity-id <slug> --reason "<measured kill-criteria failure>" --repo <target>
   ```
3. **Record provenance** on any landed spike PR via `mallet record-audit` with `Mallet-*` git trailers so peer workers immediately see the new capability.
