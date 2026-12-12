# Mutation Plan Starter (`mallet-mutation-test`)

Use this plan to audit 1–3 critical functions per fresh context without polluting production code.

## 1. Target Surface
- **Source File(s)**: `<path/to/file>`
- **Existing Test Command**: `<fast targeted test command>`
- **Baseline Suite Status**: `PASS` (must be 100% green before mutating)

## 2. Candidate Single-Operator Mutants
| # | Location (`file:line`) | Mutation Operator | Result (`KILLED` / `SURVIVED` / `EQUIVALENT`) | Action |
|---|---|---|---|---|
| 1 | `src/foo.py:42` | `<` → `<=` (boundary flip) | | Add boundary assertion |
| 2 | `src/foo.py:58` | Invert boolean guard `if not x:` | | Add negative-branch test |
| 3 | `src/foo.py:73` | Drop error return / early return | | Assert error propagation |
| 4 | `src/foo.py:91` | Perturb arithmetic / return value | | Assert exact behavioral output |

## 3. Anti-Fluff & Equivalent Mutant Rules
- Revert every mutant before writing the new test.
- Confirm the new test **fails** when the mutant is re-applied and **passes** on unmodified production code.
- Log confirmed equivalent mutants in `.mallet/research/` (`dead_ends[]`) so future runs skip them.
