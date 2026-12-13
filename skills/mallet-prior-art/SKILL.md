---
name: mallet-prior-art
description: Survey external algorithms, RFCs, papers, and production patterns to unblock plateaus, and persist non-duplicated findings and dead ends in .mallet/research/.
---

# Mallet Prior Art

## 1. Trigger & Scope

- **Trigger**: Tier 1 Plateau Escalation from any other lens, evaluating an unfamiliar domain/algorithm, or auditing a subsystem against state-of-the-art designs and standards.
- **Archetype**: Exhaustible / Discovery (research per canonical `domain/slug` topic).
- **Scope**: External literature, RFCs, upstream library idioms, open-source reference implementations, and internal `.mallet/research/` deduplication. Every finding must be grounded in verifiable sources and mapped to concrete repo actions.
- **Reusable Research Principle**: Every Mallet project treats research as a **reusable compounding asset**. Always run `mallet research lookup` first, persist findings with `evidence[]`, `dead_ends[]`, `aliases[]`, `watch_files`, and `invalidated_when`, and cross-link campaigns to canonical research IDs. Later rounds build on persisted findings instead of re-searching.
- **Reference**: [`docs/remispec-research-format.md`](../../docs/remispec-research-format.md), [`docs/learnings/astra-persistent-mode.md`](../../docs/learnings/astra-persistent-mode.md).

## 2. Pre-flight

1. **Search existing `.mallet/research/` and check for stale dead ends first**. This avoids duplicating an existing topic or overlooking a triggered dead end (filter large registries with `--domain`, `--status`, or `--dead-ends-only`):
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

1. **Check canonical topic ID (`domain/slug`)**: If a matching topic already exists in `.mallet/research/`, you MUST append to its `evidence[]` or `dead_ends[]`. Supersede it via `supersedes` rather than creating a duplicate file.
2. **Gather primary-source evidence** in a bounded, fresh context (Ralph hygiene):
   - Inspect RFCs, papers, official docs, benchmark suites, and mature open-source implementations.
   - Compare constraints against the target repo's actual workload, language, and dependency budget.
3. **Synthesize concrete options & trade-offs**: Extract actionable patterns, expected gains, risks, and explicit disqualifiers.
4. **Persist via CLI** (enforces canonical ID, `aliases[]`, `watch_files`, and `invalidated_when` triggers; close revisited stale dead ends via `research update-dead-end`):
   ```bash
   python3 <mallet>/tools/mallet.py research add --id <domain/slug> --title "<title>" --aliases "<alias1,alias2>" --watch-files "<path-or-glob>" --invalidated-when "<condition>" --repo <target> ...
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
- **Reusable Compounding Asset**: Entry includes `aliases[]` for cross-vocabulary lookup, `watch_files` / `invalidated_when` triggers for dead ends, and canonical IDs cross-linked from any resulting campaign or issue.

## 5. Provenance & Multiplayer Exit

1. **Record audit provenance** (when auditing repo files against prior art):
   ```bash
   python3 <mallet>/tools/mallet.py record-audit --lens prior-art --files <paths...> --mode <pr|issue> --repo <target>
   ```
2. **Commit `.mallet/research/` updates with `Mallet-*` trailers** so every swarm worker immediately inherits the new `evidence[]` and `dead_ends[]`.
3. **Exit**: Cross-link the canonical `domain/slug` research ID into the resulting campaign or issue. Hand off the winning hypothesis to the calling lens or publish a validated issue via `mallet issue validate`.
