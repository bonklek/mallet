---
name: mallet-prior-art
description: Survey external algorithms, RFCs, papers, and production patterns to unblock plateaus, and persist non-duplicated findings and dead ends in .mallet/research/.
---

# Mallet Prior Art

## 1. Trigger & Scope

- **Trigger**: Tier 1 Plateau Escalation from any other lens, evaluating an unfamiliar domain/algorithm, or auditing a subsystem against state-of-the-art designs and standards.
- **Archetype**: Exhaustible / Discovery (research per canonical `domain/slug` topic).
- **Scope**: External literature, RFCs, upstream library idioms, open-source reference implementations, and internal `.mallet/research/` deduplication. Every finding must be grounded in verifiable sources and mapped to concrete repo actions.
- **Reference**: [`docs/remispec-research-format.md`](../../docs/remispec-research-format.md), [`docs/learnings/astra-persistent-mode.md`](../../docs/learnings/astra-persistent-mode.md).

## 2. Pre-flight

1. **Search existing `.mallet/research/` and check for stale dead ends first** to avoid duplicating an existing topic or overlooking a dead end whose invalidation condition was triggered (filter large registries with `--domain`, `--status`, or `--dead-ends-only`):
   ```bash
   python3 <mallet>/tools/mallet.py research lookup "<topic-keywords>" --domain <domain> --status active --repo <target>
   python3 <mallet>/tools/mallet.py research lookup "" --dead-ends-only --repo <target>
   python3 <mallet>/tools/mallet.py research check-stale --max-age-days 90 --repo <target>
   ```
2. **Optional incremental scan** if conducting a codebase-wide prior-art audit against current specs/standards:
   ```bash
   python3 <mallet>/tools/mallet.py scan --lens prior-art --repo <target> --limit 10
   ```
3. **Define the exact research question** and decision criteria (what would change our implementation or prove a hypothesis infeasible?).

## 3. Execution Loop

1. **Check canonical topic ID (`domain/slug`)**: If a matching topic already exists in `.mallet/research/`, you MUST append to its `evidence[]` or `dead_ends[]` (or supersede it via `supersedes`) rather than creating a duplicate file.
2. **Gather primary-source evidence** in a bounded, fresh context (Ralph hygiene):
   - Inspect RFCs, papers, official docs, benchmark suites, and mature open-source implementations.
   - Compare constraints against the target repo's actual workload, language, and dependency budget.
3. **Synthesize concrete options & trade-offs**: Extract actionable patterns, expected gains, risks, and explicit disqualifiers.
4. **Persist via CLI** (enforces canonical ID and keyword/tag deduplication; close the loop on any revisited stale dead ends via `research update-dead-end`):
   ```bash
   python3 <mallet>/tools/mallet.py research add --repo <target> ...
   # When revisiting a dead end flagged by `research check-stale`:
   python3 <mallet>/tools/mallet.py research update-dead-end <domain/slug> --index 0 --status revisited --note "<outcome>" --repo <target>
   ```
5. **3-Tier Plateau Escalation** (when literature search yields no clear winner):
   - **Tier 1 (Broaden Prior-Art Search)**: Reformulate terminology across adjacent domains (e.g., databases → compilers → distributed systems).
   - **Tier 2 (Island Branch)**: Build a minimal 1-file prototype/benchmark on an island branch to test the top competing prior-art candidate empirically.
   - **Tier 3 (Stop & Log Dead Ends)**: Mark infeasible approaches under `dead_ends[]` with rationale and citations, set status (`active | superseded | rejected | applied`), and return control to the calling lens.

## 4. Verification Gate

A `prior-art` output is **ONLY** accepted when ALL of the following hold:
- **Zero Duplication**: `mallet research lookup` confirms no duplicate topic file was created; updates append to `evidence[]` / `dead_ends[]` or set `supersedes`.
- **Schema Compliance**: The `.mallet/research/` entry conforms to [`schemas/research-claim.schema.json`](../../schemas/research-claim.schema.json) and [`docs/remispec-research-format.md`](../../docs/remispec-research-format.md).
- **Primary Sources & Actionability**: Every claim includes verifiable citations/links and maps to concrete next steps (or explicit `dead_ends[]`) for the target repository.

## 5. Provenance & Multiplayer Exit

1. **Record audit provenance** (when auditing repo files against prior art):
   ```bash
   python3 <mallet>/tools/mallet.py record-audit --lens prior-art --files <paths...> --mode <pr|issue> --repo <target>
   ```
2. **Commit `.mallet/research/` updates with `Mallet-*` trailers** so every swarm worker immediately inherits the new `evidence[]` and `dead_ends[]`.
3. **Exit**: Hand off the concrete winning hypothesis back to the calling lens (e.g., `metric-grind`, `efficiency`, `architecture`) or publish a validated implementation issue via `mallet issue validate`.
