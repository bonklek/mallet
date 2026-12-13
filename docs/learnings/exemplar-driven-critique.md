# Learnings: Exemplar-Driven Critique, Visual-First Pedagogy & Cross-Domain Resource Matching

Generic prompts like *"make this better"* produce shallow polish because the agent lacks a concrete quality bar. High-leverage self-refinement requires **external gold-standard exemplars**, **visual-first mental models**, **anchored pass/fail rubrics**, and **automatic feature-to-resource matching** tailored to each repository's domain.

---

## Core Mechanism & Mental Model (4 Generalizable Learnings)

### 1. Exemplar-Anchored Critique Beats Open-Ended Polish
- **Principle**: Compare every artifact against named, best-in-class external references rather than abstract adjectives like "clean" or "readable."
- **Mechanism**: Before editing, retrieve domain exemplars (e.g., Stripe DevEx docs, `clig.dev`, 3Blue1Brown, OWASP ASVS, C4+ADR) via `mallet resources match` and `.mallet/research/exemplars/`.
- **Why It Works**: Concrete exemplars expose structural gaps (missing 3-minute quickstart, absent visual intuition, weak error diagnostics) that generic linters never catch.

### 2. Visual-First Pedagogy & Dual Coding Before Formalism
- **Principle**: Build a visual mental model *before* introducing dense equations, schemas, or multi-step API tables.
- **Foundations**: Draws on 3Blue1Brown's intuition-first pacing, Distill.pub interactive diagrams, Bret Victor's Explorable Explanations, Paivio's Dual Coding Theory, and Mayer's Multimedia Learning principles (Spatial Contiguity, Coherence, Signaling).
- **Operational Rule**: Pair every complex architecture, algorithm, or protocol explanation with a clean Mermaid diagram, state-machine graph, or concrete worked trace placed directly beside the prose.

### 3. Rubric-Anchored Self-Refine (`Draft → Score → Critique → Refine`)
- **Principle**: Ground iterative refinement in explicit **Pass=5 / Fail=1** domain anchors (Constitutional AI + Self-Refine discipline).
- **Mechanism**: Score each draft against every rubric criterion in the matched resource pack. Emit targeted critiques only for criteria below anchor, refine, and re-verify deterministically.
- **Anti-Pattern**: Never iterate in an unbounded loop without exit thresholds or domain anchors; unanchored self-critique oscillates on style and burns tokens.

### 4. Feature-Detected Resource Matching (`mallet resources match`)
- **Principle**: One generic checklist fails across polyglot repositories. Match curated resource packs automatically from repository structure and file signals.
- **Mechanism**: `mallet resources match --repo <target>` scans tracked files and ranks matching packs from `resources/catalog.json`. Each pack returns exemplars, pedagogy rules, rubrics, and starter research queries.

---

## 8-Domain Cross-Codebase Exemplar Matrix

| Domain Pack (`pack_id`) | Target Codebase Features | Gold-Standard Exemplars | Visual-First & Rubric Focus |
| :--- | :--- | :--- | :--- |
| `readme-and-docs` | `README.md`, guides, onboarding docs | Diátaxis 4-quadrant docs, Stripe & Twilio DevEx | 3-minute quickstart above the fold; separate tutorials from reference tables. |
| `math-and-algorithms` | Compression, numerical, ML, crypto, Lean 4 | 3Blue1Brown, Distill.pub, Bret Victor, Mayer Dual Coding | Intuitive visual trace before equations; concrete small-N worked examples. |
| `cli-tools` | CLI entrypoints, flags, shell adapters | `clig.dev`, POSIX/GNU conventions | Predictable stdout/stderr split, actionable error hints, `--json` parity. |
| `api-and-sdk` | OpenAPI, REST/RPC handlers, client SDKs | OpenAPI 3.1, Stripe API, Google API Design Guide | Request/response sequence diagrams; idempotency, pagination, and versioning. |
| `web-ui-and-dashboards` | Frontend components, dashboards, CSS | Refactoring UI, WCAG 2.2 AA, Nielsen Norman | Clear visual hierarchy, keyboard/focus flow, contrast >= 4.5:1. |
| `architecture-and-services` | Services, monorepos, workers, queues | C4 Model, ADRs, 12-Factor App, Google SRE | Context-to-component C4 diagrams; explicit trust and failure boundaries. |
| `security-and-auth` | Auth middleware, parsers, crypto, IPC | OWASP ASVS, STRIDE, RFC 9700 OAuth | Data-flow trust-boundary diagrams; fail-closed checks and PoC tests. |
| `compilers-and-parsers` | Lexers, ASTs, DSLs, typecheckers | Crafting Interpreters, Rust/Elm diagnostics | AST/pipeline diagrams; span-pointed diagnostics with fix suggestions. |

---

## Concrete Workflow in Mallet

1. **Detect matching packs**: Run `python3 <mallet>/tools/mallet.py resources match --repo <target> --format json` (or invoke MCP tool `mallet_resources_match`).
2. **Inspect a specific pack**: Run `python3 <mallet>/tools/mallet.py resources show --pack-id <pack-id>` to load its `exemplars`, `visual_first_guidance`, and `critique_rubric`.
3. **Reuse persisted research**: Query `.mallet/research/exemplars/` via `mallet research lookup "diataxis"` or `mallet research lookup "visual pedagogy"` before running external searches.
4. **Score and refine**: Apply the pack's `pass_anchor` / `fail_anchor` rubric, verify prose clarity with [prose_audit_oracle.py](../../templates/lenses/prose_audit_oracle.py), and log new insights or dead ends via `mallet research add`.

---

## Failure Modes & Guardrails

| Failure Mode | How Critique Degrades | Mallet Guardrail |
| :--- | :--- | :--- |
| **Unanchored "make it better" loops** | Agents oscillate on phrasing without fixing structural blind spots. | Require matched `critique_rubric` (`pass_anchor` / `fail_anchor`) from `mallet resources show`. |
| **Prose walls before mental models** | Readers bounce off dense formulas or CLI tables without grasping intent. | Enforce Visual-First Dual Coding: place a diagram or worked trace before formal details. |
| **One-size-fits-all lint rules** | Applying web-UI or generic README rules to compilers or math repos creates noise. | Auto-select domain packs via `mallet resources match` based on repo signals. |
| **Re-searching known exemplars** | Every fresh Ralph turn wastes tokens rediscovering Diátaxis or `clig.dev`. | Persist reusable exemplar lineages under `.mallet/research/exemplars/` and query via `research lookup`. |

---

## Mapping to Mallet Skills/CLI

- **CLI Commands**:
  - `mallet resources list [--domain DOMAIN] [--format text|json]`
  - `mallet resources match [--repo PATH] [--state-dir PATH] [--format text|json]`
  - `mallet resources show --pack-id <id> [--format text|json]`
- **MCP Tool**: `mallet_resources_match` (`repo`, `state_dir`).
- **Companion Skills & Docs**: [mallet-prose-audit](../../skills/mallet-prose-audit/SKILL.md), [mallet-prior-art](../../skills/mallet-prior-art/SKILL.md), [prose-and-loc-hillclimbing.md](./prose-and-loc-hillclimbing.md), and [remispec-research-format.md](../remispec-research-format.md).
