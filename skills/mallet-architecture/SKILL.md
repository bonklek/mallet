---
name: mallet-architecture
description: Identify and simplify unnecessary coupling, leaky abstractions, dead layers, and circular dependencies in unaudited or modified modules, gated by the Rebuild Test.
---

# Mallet Architecture

## 1. Trigger & Scope

- **Trigger**: Reducing structural complexity, untangling cyclic dependencies, eliminating dead or speculative abstractions, or resolving validated `architecture` issues.
- **Archetype**: Exhaustible / Discovery.
- **Scope**: Module boundaries, dependency direction, redundant indirection layers, god files/functions with tangled responsibilities, duplicated state machines, and leaky abstractions. Exclude cosmetic renames or churn that increases indirection without clear simplification.
- **Reference**: [`docs/architecture.md`](../../docs/architecture.md), [`docs/learnings/ralph-mode.md`](../../docs/learnings/ralph-mode.md), [`templates/lenses/rebuild-test-checklist.md`](../../templates/lenses/rebuild-test-checklist.md).

## 2. Pre-flight

1. **Check cross-lens status and scan for unaudited or modified files** (use `--path` to scope to a monorepo subtree):
   ```bash
   python3 <mallet>/tools/mallet.py status --repo <target>
   python3 <mallet>/tools/mallet.py scan --lens architecture --path src/ --repo <target> --limit 10
   ```
2. **Check shared research** for intentional architectural constraints (ADRs, public API stability guarantees, rejected refactors):
   ```bash
   python3 <mallet>/tools/mallet.py research lookup "architecture adr boundary" --repo <target>
   ```
3. **Verify baseline build and test suite are green** before touching module boundaries.

## 3. Execution Loop

1. **Select one bounded subsystem** (1–5 files forming a cohesive boundary) in a fresh context (Ralph hygiene).
2. **Apply the Rebuild Test before editing** (fill out [`templates/lenses/rebuild-test-checklist.md`](../../templates/lenses/rebuild-test-checklist.md)):
   - *"If we were rebuilding this subsystem from scratch today with full knowledge of current requirements, would this abstraction, indirection, or split exist?"*
   - Identify concrete structural smells: circular imports, pass-through wrappers with a single caller, duplicated truth sources, or mismatched ownership boundaries.
3. **Design the minimal behavior-preserving simplification**:
   - Preserve external/public contracts unless the issue explicitly targets a breaking cleanup.
   - Aim for net reduction in conceptual surface area (fewer files/layers/concepts, clearer data flow, strictly acyclic dependencies).
4. **Apply the refactor in small, testable steps** and run the full build + test suite.
5. **3-Tier Plateau Escalation** (when a coupling knot resists clean untangling):
   - **Tier 1 (Prior-Art Research)**: Run [`mallet-prior-art`](../mallet-prior-art/SKILL.md) to check established module-boundary patterns (hexagonal/ports-and-adapters, functional core / imperative shell, etc.) and `.mallet/research/`.
   - **Tier 2 (Island Branch)**: Prototype the full boundary split on an isolated island branch to verify whether the resulting diff is genuinely simpler before committing to it.
   - **Tier 3 (Stop & Log Dead Ends)**: Revert tangled half-refactors, log why the boundary resisted simplification in `.mallet/research/` (`dead_ends[]`), and move on.

## 4. Verification Gate

An `architecture` change is **ONLY** accepted when ALL of the following hold:
- **Rebuild Test Passed**: The resulting design is clearly what a clean-slate rebuild would choose — simpler dependency graph, fewer leaky boundaries, and no speculative new abstraction layers.
- **Behavior Preserved**: Full build, typecheck, and test suite pass with zero regressions.
- **Net Simplification**: Measurable improvement in structure (e.g., broken import cycle, removed dead layer, reduced fan-in/fan-out, or cleaner single source of truth).
- *(In Generation Mode)*: Filed architecture issues specify the concrete coupling defect, affected files, and Rebuild Test rationale. Validate them via `python3 <mallet>/tools/mallet.py issue validate <issue-file> --forge-json /tmp/open_issues.json --prs-json /tmp/open_prs.json --repo <target>`.

## 5. Provenance & Multiplayer Exit

1. **Record every audited file**:
   ```bash
   python3 <mallet>/tools/mallet.py record-audit --lens architecture --files <paths...> --mode <pr|issue> --repo <target>
   ```
2. **Commit with `Mallet-*` trailers** and stage `.mallet/audits/<run-id>.json`.
3. **Exit**: Submit the PR (Execution Mode) or validated issue (Generation Mode). Record architectural invariants or rejected refactor ideas in `.mallet/research/` via `mallet research add`.
