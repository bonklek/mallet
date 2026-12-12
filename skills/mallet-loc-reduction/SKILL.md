---
name: mallet-loc-reduction
description: Systematically eliminate dead code, duplicated abstractions, redundant wrappers, and monolithic sprawl under locked test-count invariants and unweighted code-health metrics without code-golf obfuscation.
---

# Mallet LOC Reduction & Codebase Simplification

## 1. Trigger & Scope

- **Trigger**: Auditing a codebase for net source-LOC reduction — eliminating dead code, collapsing duplicated logic, removing single-caller pass-through wrappers, and simplifying overgrown monoliths while keeping behavior and test strength 100% intact.
- **Archetype**: Hybrid (incremental `mallet scan` discovery + continuous multi-metric simplification tracked against locked test invariants).
- **Scope**: Dead functions/branches/imports, copy-pasted code blocks, redundant adapter/wrapper layers, over-engineered abstractions, and bloated control flow. Strictly exclude code-golfing (compressing readable code onto unreadable one-liners), stripping error handling/validation guards, or deleting tests.
- **Reference**: [`docs/audit-provenance.md`](../../docs/audit-provenance.md), [`docs/learnings/prose-and-loc-hillclimbing.md`](../../docs/learnings/prose-and-loc-hillclimbing.md), [`templates/lenses/loc_reduction_oracle.py`](../../templates/lenses/loc_reduction_oracle.py).

## 2. Pre-flight

1. **Check cross-lens status and scan unaudited or modified source files**:
   ```bash
   python3 <mallet>/tools/mallet.py status --repo <target>
   python3 <mallet>/tools/mallet.py scan --lens loc-reduction --path src/ --repo <target> --limit 10
   ```
2. **Lock test suites & assertion-count invariants BEFORE touching code** (prevents gaming LOC reduction by deleting tests, guards, or error checks):
   ```bash
   python3 <mallet>/tools/mallet.py verify-lock create \
     --run-id <run-id> \
     tests/test_core.py \
     --allow-mutable "src/**" \
     --repo <target>
   python3 <mallet>/tools/mallet.py verify-lock check .mallet/locks/<run-id>.lock.json --repo <target>
   ```
3. **Capture the baseline unweighted code-health snapshot** using [`templates/lenses/loc_reduction_oracle.py`](../../templates/lenses/loc_reduction_oracle.py) and initialize an experiment ledger (`--direction minimize` on `source_loc`):
   ```bash
   python3 <mallet>/templates/lenses/loc_reduction_oracle.py src/ --json > /tmp/loc_before.json
   python3 <mallet>/tools/mallet.py experiment init \
     --run-id <run-id> \
     --metric source_loc \
     --direction minimize \
     --plateau-threshold 5 \
     --island main \
     --repo <target>
   ```
4. **Check shared research** for public API compatibility guarantees, dynamic-dispatch entrypoints (reflection/plugins), and previously rejected simplifications:
   ```bash
   python3 <mallet>/tools/mallet.py research lookup "loc-reduction dead-code api" --repo <target>
   ```

## 3. Execution Loop

1. **Target one bounded simplification per fresh context** (Ralph hygiene; see [`docs/learnings/ralph-mode.md`](../../docs/learnings/ralph-mode.md)):
   - Remove provably dead code, unreachable branches, or unused helpers.
   - Collapse exact/near-duplicate blocks (`duplicate_block_lines`) into one shared helper with clear ownership.
   - Inline single-caller pass-through wrappers that add indirection without enforcing a boundary.
   - Split or simplify monolithic files (`max_file_loc`) and flatten deeply nested control flow.
2. **Reject code-golf obfuscation**: Every deletion or consolidation must leave the remaining code *at least as readable and debuggable* as before. Never sacrifice explicit error handling, input validation, or type annotations to shave lines.
3. **Run the locked test suite, `verify-lock check`, and unweighted LOC oracle**:
   ```bash
   python3 <mallet>/tools/mallet.py verify-lock check .mallet/locks/<run-id>.lock.json --repo <target>
   python3 <mallet>/templates/lenses/loc_reduction_oracle.py src/ --json > /tmp/loc_after.json
   ```
   Verify all unweighted metrics separately: `source_loc` (net reduction), `max_file_loc`, `duplicate_block_lines`, `file_count`, and `test_case_count` (must never decrease — fails closed with `TEST_COUNT_DROPPED`).
4. **Commit on verified win; revert on regression**: Record `keep` in `mallet experiment record` when tests pass, locks hold, `test_case_count` is preserved, and `source_loc` decreases cleanly; otherwise revert and log the dead end.
5. **3-Tier Plateau Escalation** (when remaining duplication is coupled across module boundaries):
   - **Tier 1 (Prior-Art Research)**: Run [`mallet-prior-art`](../mallet-prior-art/SKILL.md) to survey idiomatic stdlib replacements or data-driven table patterns that eliminate boilerplate.
   - **Tier 2 (Island Branch)**: Prototype a deeper cross-module consolidation on an isolated island branch and compare via `mallet experiment diff`.
   - **Tier 3 (Stop & Log Dead Ends)**: Close the experiment (`mallet experiment close`) and log public-API or reflection constraints that prevented further removal in `.mallet/research/` (`dead_ends[]`).

## 4. Verification Gate

A `loc-reduction` change is **ONLY** accepted when ALL of the following hold:
- **Locked Test & Assertion Preservation**: `mallet verify-lock check` passes (zero edits to locked tests), the full test suite is 100% green, and `loc_reduction_oracle.py` confirms `after.test_case_count >= before.test_case_count` (no `TEST_COUNT_DROPPED`).
- **Unweighted Multi-Metric Health**: Net `source_loc` decreases while `max_file_loc`, `duplicate_block_lines`, and nesting/cyclomatic complexity improve or hold steady.
- **No Code-Golf or Guard Stripping**: Readability is equal or better; no error handling, boundary checks, or public API contracts were weakened.
- *(In Generation Mode)*: Filed simplification issues include exact dead-code/duplication evidence, target LOC delta, and pass `python3 <mallet>/tools/mallet.py issue validate <issue-file> --forge-json /tmp/open_issues.json --prs-json /tmp/open_prs.json --repo <target>`.

## 5. Provenance & Multiplayer Exit

1. **Record every audited source file**:
   ```bash
   python3 <mallet>/tools/mallet.py record-audit --lens loc-reduction --files <paths...> --mode <pr|issue> --repo <target>
   ```
2. **Emit PR-ready experiment summary & close the ledger when finished**:
   ```bash
   python3 <mallet>/tools/mallet.py experiment summary --run-id <run-id> --format markdown --repo <target>
   python3 <mallet>/tools/mallet.py experiment close --run-id <run-id> --status completed --reason "<net LOC delta summary>" --repo <target>
   ```
3. **Commit with `Mallet-*` trailers** (include before/after unweighted metrics table in PR body) and log rejected refactors in `.mallet/research/` via `mallet research add`.
