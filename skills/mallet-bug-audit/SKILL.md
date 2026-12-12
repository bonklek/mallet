---
name: mallet-bug-audit
description: Incrementally audit unaudited or modified files for real functional bugs, prove each bug with a failing-to-passing reproduction test, and record blob-SHA audit provenance.
---

# Mallet Bug Audit

## 1. Trigger & Scope

- **Trigger**: Hunting for correctness defects in a target repo, sweeping newly modified code, or resolving validated `bug-audit` issues.
- **Archetype**: Exhaustible / Discovery.
- **Scope**: Logic errors, off-by-one bounds, null/nil dereferences, incorrect state transitions, concurrency races, error-swallowing, silent data corruption, and contract mismatches. Exclude pure style nitpicks and speculative refactors without a concrete failure mode.
- **Reference**: [`docs/audit-provenance.md`](../../docs/audit-provenance.md), [`docs/learnings/ralph-mode.md`](../../docs/learnings/ralph-mode.md).

## 2. Pre-flight

1. **Check overall status and scan for unaudited or modified files** (pass `--path <prefix>` to scope to a monorepo subtree, and `--format json` to inspect directory `clusters` of `modified_since_audit` files):
   ```bash
   python3 <mallet>/tools/mallet.py status --repo <target>
   python3 <mallet>/tools/mallet.py scan --lens bug-audit --format json --repo <target> --limit 10
   ```
   Skip all `up_to_date` files. If `scan` returns zero files and no `bug-audit` issues remain open, this lens is complete.
2. **Check shared research** for known invariants, intentional quirks, or dead-end bug hypotheses:
   ```bash
   python3 <mallet>/tools/mallet.py research lookup "<module-or-subsystem>" --repo <target>
   ```
3. **Confirm baseline test suite passes** before touching code.

## 3. Execution Loop

1. **Pick one bounded batch** (1–5 closely related files from `scan`, or 1 validated `bug-audit` issue) in a fresh context (Ralph hygiene).
2. **Trace real failure paths & run a Cross-File / Boundary Audit Pass**:
   - Inside each selected file, inspect boundary conditions, error returns, state invariants, and concurrent access.
   - **Cross-File / Boundary Audit Pass**: Use the `clusters` summary from `mallet scan --format json` (which groups `modified_since_audit` files by directory) to audit related modifications together. Whenever a file is classified as `modified_since_audit`, you MUST also inspect its direct **callers, callees, and shared-state boundaries** (lock acquisition order, FFI/ABI signatures, authz/middleware chains, shared schemas/caches) even if those neighboring files are `up_to_date`. Many severe bugs are emergent cross-file contract breaks.
3. **Write a minimal failing reproduction test FIRST**:
   - Execute the test and confirm it **fails** for the exact bug mechanism you identified (not a syntax or setup error).
   - If you cannot reproduce a failure after tracing inputs and invariants, it is not a verified bug — do not file speculative churn.
4. **Implement the minimal, root-cause fix** (avoid symptom-hiding band-aids).
5. **Re-run the reproduction test and full relevant test suite**; confirm the repro now passes and nothing regressed.
6. **3-Tier Plateau Escalation** (if a suspected bug cannot be reproduced or fixed cleanly after 2–3 attempts):
   - **Tier 1 (Prior-Art Research)**: Run [`mallet-prior-art`](../mallet-prior-art/SKILL.md) to check specs, upstream library behavior, and `.mallet/research/`.
   - **Tier 2 (Island Branch)**: Isolate the minimal repro on a clean branch or test an alternative root-cause fix without polluting main work.
   - **Tier 3 (Stop & Log Dead Ends)**: Revert partial edits, log the dead-end hypothesis and commit SHA in `.mallet/research/` (`dead_ends[]`), and move to the next file batch.

## 4. Verification Gate

A `bug-audit` fix is **ONLY** accepted when ALL of the following hold:
- **Failing → Passing Repro Test**: A concrete automated test failed before the fix and passes after the fix.
- **Regression-Free**: The target repository's existing test suite passes.
- **Root-Cause Diff**: The change addresses the underlying invariant violation rather than silencing errors or weakening assertions.
- *(In Generation Mode)*: Any filed issue includes the exact repro command/evidence and passes `python3 <mallet>/tools/mallet.py issue validate <issue-file> --repo <target>`.

## 5. Provenance & Multiplayer Exit

1. **Record every audited file** (both fixed files and files inspected and confirmed clean; pass `--scope-type subsystem` when you audited a cross-file caller/callee/shared-state boundary):
   ```bash
   python3 <mallet>/tools/mallet.py record-audit --lens bug-audit --files <paths...> --scope-type <file|subsystem> --mode <pr|issue> --repo <target>
   ```
2. **Commit with `Mallet-*` trailers** (`Mallet-Version`, `Mallet-Lens`, `Mallet-Run-Id`, `Mallet-Audited-Manifest`, `Mallet-Mode`) and stage `.mallet/audits/<run-id>.json`.
3. **Exit**: Open/land the PR (Execution Mode) or publish the validated issue (Generation Mode). Record any subtle invariants or rejected bug hypotheses in `.mallet/research/` via `mallet research add`.
