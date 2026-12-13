---
name: mallet-readme-explainer
description: Craft high-leverage, visual-first READMEs and onboarding docs using Diataxis navigation, above-the-fold hero diagrams, 3-minute quickstarts, progressive disclosure, and rubric-anchored self-refinement.
---

# Mallet README & Onboarding Explainer

## 1. Trigger & Scope

- **Trigger**: Authoring or overhauling a repository's `README.md`, landing guide, or developer onboarding documentation when readers face prose walls, missing visuals, or buried quickstarts.
- **Archetype**: Hybrid (exemplar-anchored documentation synthesis + deterministic oracle verification).
- **Scope**: Repository landing pages, 3-minute copy-paste quickstarts, and above-the-fold SVG or Mermaid hero diagrams. Also covers Diátaxis navigation maps (Tutorials, How-To, Reference, Explanation) and `<details>` progressive disclosure for large reference blocks.
- **Hard Rule**: Never bury the quickstart under conceptual essays or dump uncollapsed 40+ line reference tables above the fold. Preserve every accurate command, flag, and safety invariant.
- **Reference**: [`docs/learnings/exemplar-driven-critique.md`](../../docs/learnings/exemplar-driven-critique.md), [`docs/learnings/prose-and-loc-hillclimbing.md`](../../docs/learnings/prose-and-loc-hillclimbing.md), [`templates/lenses/prose_audit_oracle.py`](../../templates/lenses/prose_audit_oracle.py).

## 2. Pre-flight

1. **Match domain resource packs and inspect the `readme-and-docs` exemplar pack**:
   ```bash
   python3 <mallet>/tools/mallet.py resources match --repo <target> --format json
   python3 <mallet>/tools/mallet.py resources show --pack-id readme-and-docs
   ```
2. **Load persisted Diátaxis and rubric-refinement research** before external searching:
   ```bash
   python3 <mallet>/tools/mallet.py research lookup "diataxis" --repo <target>
   python3 <mallet>/tools/mallet.py research lookup "rubric self-refine" --repo <target>
   ```
3. **Baseline both deterministic oracles** (`readme_visual_oracle.py` and `prose_audit_oracle.py`):
   ```bash
   python3 <mallet>/templates/lenses/readme_visual_oracle.py README.md --require-quickstart --fail-on-issues --json
   python3 <mallet>/templates/lenses/prose_audit_oracle.py README.md --fail-on-issues --json
   ```

## 3. Execution Loop

1. **Apply the 5-part visual-first README blueprint** in a fresh context (Ralph hygiene; see [`docs/learnings/ralph-mode.md`](../../docs/learnings/ralph-mode.md)):
   - **1-Sentence Hook**: State what the project does, who it serves, and why it matters in one crisp sentence.
   - **Visual Hero Diagram Above the Fold**: Place a clean SVG or Mermaid architecture/workflow diagram right below the hook so readers grasp the mental model in 10 seconds.
   - **3-Minute Copy-Paste Quickstart**: Put a runnable install-and-verify snippet within the first 120 lines using real, tested commands.
   - **Diátaxis Navigation Compass**: Route readers cleanly to **Tutorials**, **How-To Guides**, **Reference**, and **Explanation** instead of mixing all four in one wall of text.
   - **Progressive Disclosure (`<details>`)**: Wrap long CLI flag catalogs, config dumps, or matrices (> 35 lines) inside collapsible `<details>` blocks.
2. **Run Rubric-Anchored Self-Refine (`Draft → Score → Critique → Refine`)**:
   - Score the draft against every `pass_anchor` / `fail_anchor` criterion in `mallet resources show --pack-id readme-and-docs`.
   - Fix every criterion scoring below anchor while checking meaning preservation with `prose_audit_oracle.py --before <orig>`.
3. **Iterate until BOTH deterministic oracles exit `0`**:
   ```bash
   python3 <mallet>/templates/lenses/readme_visual_oracle.py README.md --require-quickstart --fail-on-issues --json
   python3 <mallet>/templates/lenses/prose_audit_oracle.py README.md --fail-on-issues --json
   ```
4. **3-Tier Plateau Escalation** (when a complex monorepo resists concise framing):
   - **Tier 1 (Prior-Art Research)**: Run [`mallet-prior-art`](../mallet-prior-art/SKILL.md) to study Stripe/Twilio/Diátaxis landing layouts and `.mallet/research/exemplars/`.
   - **Tier 2 (Island Branch)**: Split deep reference tables into `docs/` files on an isolated branch and link them cleanly from the Diátaxis compass.
   - **Tier 3 (Stop & Log Dead Ends)**: Record layout constraints or required legal/compliance blocks in `.mallet/research/` (`dead_ends[]`) and move on.

## 4. Verification Gate

A `mallet-readme-explainer` PR is **ONLY** accepted when ALL of the following hold:
- **Visual Oracle Green**: `readme_visual_oracle.py README.md --require-quickstart --fail-on-issues --json` exits `0`. This proves a visual hero, quickstart above the fold, zero broken local links, zero uncollapsed large code blocks, and zero prose walls.
- **Prose Oracle Green**: `prose_audit_oracle.py README.md --fail-on-issues --json` exits `0` (`<= 28` words/sentence, zero hedges, balanced code fences, `preserved: true` vs. baseline).
- **Commands Verified**: Every quickstart command and relative link resolves cleanly in the target repository.

## 5. Provenance & Multiplayer Exit

1. **Record audit provenance**:
   ```bash
   python3 <mallet>/tools/mallet.py record-audit --lens prose-audit --files README.md --mode pr --repo <target>
   ```
2. **Commit with `Mallet-*` trailers** and include before/after oracle summaries in the PR body.
3. **Persist reusable documentation learnings** in `.mallet/research/` via `mallet research add` so future agents inherit the repo's Diátaxis structure.
