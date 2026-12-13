---
name: mallet-mutation-test
description: Systematically inject small semantic mutations into unaudited or modified source files to expose weak tests, then write targeted assertions that kill surviving mutants.
---

# Mallet Mutation Test

## 1. Trigger & Scope

- **Trigger**: Hardening test suites that have high line coverage but weak assertions, verifying critical business logic, or resolving `mutation-test` issues.
- **Archetype**: Exhaustible / Discovery.
- **Scope**: Conditional boundary flips (`<` ↔ `<=`), boolean inversions, arithmetic/off-by-one mutations, return-value perturbations, dropped error checks, and removed state updates. Exclude equivalent mutants (mutations that produce identical observable behavior).
- **Reference**: [`docs/audit-provenance.md`](../../docs/audit-provenance.md), [`docs/learnings/formal-verification.md`](../../docs/learnings/formal-verification.md), [`templates/lenses/mutation-plan-starter.md`](../../templates/lenses/mutation-plan-starter.md), [`templates/lenses/mutation_oracle.py`](../../templates/lenses/mutation_oracle.py).

## 2. Pre-flight

1. **Check cross-lens status and scan for unaudited or modified source files** (use `--path` to scope to a monorepo subtree):
   ```bash
   python3 <mallet>/tools/mallet.py status --repo <target>
   python3 <mallet>/tools/mallet.py scan --lens mutation-test --path src/ --repo <target> --limit 10
   ```
2. **Check shared research** for known equivalent-mutant patterns or intentionally untested glue code:
   ```bash
   python3 <mallet>/tools/mallet.py research lookup "mutation-test coverage" --repo <target>
   ```
3. **Confirm baseline test suite is fast and 100% green** before injecting any mutant.

## 3. Execution Loop

1. **Select one bounded source file** (or 1–3 critical functions) in a fresh context (Ralph hygiene).
2. **Generate and evaluate candidate mutants** with [`templates/lenses/mutation_oracle.py`](../../templates/lenses/mutation_oracle.py), [`templates/lenses/mutation-plan-starter.md`](../../templates/lenses/mutation-plan-starter.md), or a language runner (`mutmut`, `stryker`, `cargo-mutants`):
   ```bash
   python3 <mallet>/templates/lenses/mutation_oracle.py \
     --repo <target> --target <path/to/module.py> \
     --test-cmd "python3 -m unittest <path/to/test.py>" \
     --fail-below 0.70 --format json
   ```
   The oracle runs in an isolated temporary overlay workspace so the working tree is never mutated in place.
3. **Run the test suite against each mutant**:
   - **Killed**: Tests fail → existing coverage is strong.
   - **Survived**: Tests still pass → inspect whether the mutant is *equivalent* or a real test gap (or even a latent bug!).
4. **Revert the mutant cleanly** before writing tests.
5. **Write minimal, behavior-focused tests** (asserting observable outcomes and edge cases, never brittle implementation details) that **fail** on the mutant and **pass** on the original code.
6. **3-Tier Plateau Escalation** (when mutants are hard to isolate or test):
   - **Tier 1 (Prior-Art Research)**: Run [`mallet-prior-art`](../mallet-prior-art/SKILL.md) to check property-based testing or fuzzing patterns for the domain.
   - **Tier 2 (Island Branch)**: Test introducing a lightweight seam/dependency injection on an island branch if tight coupling prevents testing a critical branch.
   - **Tier 3 (Stop & Log Dead Ends)**: Document equivalent mutants or untestable legacy seams in `.mallet/research/` (`dead_ends[]`) and move on.

## 4. Verification Gate

A `mutation-test` change is **ONLY** accepted when ALL of the following hold:
- **Mutant Killed**: The newly added or strengthened test demonstrably **fails** when the target mutant is applied and **passes** on unmodified production code.
- **Zero Production Regressions**: Production code is unchanged (unless a real latent bug was uncovered and fixed with its own repro test) and the full test suite passes.
- **Non-Trivial Assertion**: Tests validate meaningful behavioral invariants, not tautologies or mock-echoes.
- *(In Generation Mode)*: Filed test-gap issues specify the exact surviving mutant and line/branch. Validate them via `python3 <mallet>/tools/mallet.py issue validate <issue-file> --forge-json /tmp/open_issues.json --prs-json /tmp/open_prs.json --repo <target>`.

## 5. Provenance & Multiplayer Exit

1. **Record every mutation-audited source file**:
   ```bash
   python3 <mallet>/tools/mallet.py record-audit --lens mutation-test --files <paths...> --mode <pr|issue> --repo <target>
   ```
2. **Commit with `Mallet-*` trailers** and stage `.mallet/audits/<run-id>.json`.
3. **Exit**: Submit the PR (Execution Mode) or validated issue (Generation Mode). Record equivalent-mutant exclusions or testing dead ends in `.mallet/research/` via `mallet research add`.
