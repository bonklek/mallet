---
name: mallet-visual-explainer
description: Explain complex algorithms, architectures, math, and parsers visually before formalism using Dual Coding, 3Blue1Brown/Distill intuition, C4 zoom, clean SVG/Mermaid diagrams, and rubric-anchored self-critique.
---

# Mallet Visual-First Technical Explainer

## 1. Trigger & Scope

- **Trigger**: Explaining non-trivial algorithms, compression/ML/math pipelines, distributed state machines, service architectures, or compiler/parser stages where prose walls or bare equations lose readers.
- **Archetype**: Hybrid (visual-first pedagogical design + rubric-anchored self-refinement).
- **Scope**: Intuition-before-formalism guides, clean SVG or Mermaid diagrams, worked small-N traces, C4 hierarchical architecture views, and parser/pipeline visualizations.
- **Hard Rule**: Build the reader's spatial and visual mental model **before** introducing dense formulas, formal specs, or full API tables. Every diagram MUST match real code symbols and invariants.
- **Reference**: [`docs/learnings/exemplar-driven-critique.md`](../../docs/learnings/exemplar-driven-critique.md), [`docs/remispec-research-format.md`](../../docs/remispec-research-format.md), [`templates/lenses/prose_audit_oracle.py`](../../templates/lenses/prose_audit_oracle.py).

## 2. Pre-flight

1. **Match repository features to curated exemplar packs**:
   ```bash
   python3 <mallet>/tools/mallet.py resources match --repo <target> --format json
   python3 <mallet>/tools/mallet.py resources show --pack-id math-and-algorithms
   ```
   Use `architecture-and-services` for distributed systems or `compilers-and-parsers` for lexers, ASTs, and typecheckers.
2. **Reuse persisted visual-pedagogy and rubric research**:
   ```bash
   python3 <mallet>/tools/mallet.py research lookup "visual pedagogy" --repo <target>
   python3 <mallet>/tools/mallet.py research lookup "rubric self-refine" --repo <target>
   ```
3. **Verify ground truth in code**: Inspect the exact source files, state transitions, and invariants you are explaining so every diagram reflects reality.

## 3. Execution Loop

1. **Climb Bret Victor's Ladder of Abstraction** in a fresh context (Ralph hygiene; see [`docs/learnings/ralph-mode.md`](../../docs/learnings/ralph-mode.md)):
   - **Concrete Example First**: Start with one tiny, hand-traceable input (`N = 3` or `4`) so the reader sees exact intermediate states.
   - **Visual Intuition Before Formalism**: Draw a clean SVG or Mermaid diagram showing data flow, geometry, or state transitions before showing equations or formal definitions.
   - **Hierarchical C4 Zoom**: For services or monorepos, progress cleanly from System Context → Containers → Components instead of cramming every box into one diagram.
2. **Apply Mayer's Dual Coding Principles**:
   - **Spatial Contiguity**: Place captions, labels, and worked steps directly beside the visual elements they explain.
   - **Coherence**: Cut decorative clutter; every arrow, color, and node must carry semantic meaning.
   - **Signaling**: Highlight the single critical path, invariant boundary, or bottleneck the reader should notice first.
3. **Run Rubric-Anchored Self-Critique**:
   - Score the explainer against the matched pack's `critique_rubric` (`pass_anchor` / `fail_anchor`).
   - Verify visual density, zero broken links, and prose clarity with both deterministic oracles:
     ```bash
     python3 <mallet>/templates/lenses/readme_visual_oracle.py <target-doc.md> --min-visuals 1 --fail-on-issues --json
     python3 <mallet>/templates/lenses/prose_audit_oracle.py <target-doc.md> --fail-on-issues --json
     ```
4. **3-Tier Plateau Escalation** (when a diagram feels cluttered or hard to read):
   - **Tier 1 (Prior-Art Research)**: Run [`mallet-prior-art`](../mallet-prior-art/SKILL.md) to survey Distill.pub, 3Blue1Brown, or C4 visual patterns in `.mallet/research/exemplars/`.
   - **Tier 2 (Island Branch)**: Split one overloaded diagram into a 2-step sequence (overview + zoomed invariant slice) or clean standalone SVG on an isolated branch.
   - **Tier 3 (Stop & Log Dead Ends)**: Document visual-layout limitations in `.mallet/research/` (`dead_ends[]`) and keep the clearest verified representation.

## 4. Verification Gate

A `mallet-visual-explainer` deliverable is **ONLY** accepted when ALL of the following hold:
- **Visual-First Structure**: Contains at least one clean SVG or Mermaid diagram placed *before* dense equations, schemas, or reference tables (`readme_visual_oracle.py` exits `0`).
- **Prose Clarity & Accuracy**: `prose_audit_oracle.py --fail-on-issues --json` exits `0`, and every symbol, state, or invariant in the diagram matches production code.
- **Rubric Anchors Passed**: Meets every `pass_anchor` in the matched resource pack's `critique_rubric`.

## 5. Provenance & Multiplayer Exit

1. **Record audit provenance**:
   ```bash
   python3 <mallet>/tools/mallet.py record-audit --lens prose-audit --files <doc-paths...> --mode pr --repo <target>
   ```
2. **Commit with `Mallet-*` trailers** and attach before/after oracle results in the PR summary.
3. **Persist reusable visual patterns and dead ends** in `.mallet/research/` via `mallet research add` so future explainers build on proven diagrams.
