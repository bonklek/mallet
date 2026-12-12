# Prose Audit & LOC Reduction Demo (`prose-and-loc-demo`)

A zero-dependency, self-contained sandbox demonstrating Mallet's two anti-gaming quality oracles (`templates/lenses/prose_audit_oracle.py` and `templates/lenses/loc_reduction_oracle.py`) in an isolated temporary directory.

## What `run_demo.sh` Demonstrates

### Part A — Prose Audit Oracle (`mallet-prose-audit`)
1. **Over-limit detection**: Runs `prose_audit_oracle.py --fail-on-issues` on a verbose Markdown spec containing a >28-word sentence and confirms non-zero exit.
2. **Meaning-flip rejection**: Tests a shortened rewrite that flips `MUST NOT` → `MUST` with `--before` and confirms `prose_audit_oracle.py` rejects it (exit 1).
3. **Meaning-preserving pass**: Splits the sentence cleanly into <=28-word sentences while preserving `MUST NOT`, `--state-dir`, and `` `verify-lock check` ``, and confirms exit 0.

### Part B — LOC Reduction Oracle (`mallet-loc-reduction`)
1. **Baseline snapshot**: Measures production LOC and `test_function_count` on a mini pricing module with duplicated logic and 2 passing unit tests.
2. **Anti-gaming rejection (`TEST_COUNT_DROPPED`)**: Deletes one unit test to artificially shrink LOC and confirms `loc_reduction_oracle.py --before-json` fails (exit 1) with `TEST_COUNT_DROPPED`.
3. **Clean duplicate-collapse pass**: Restores all tests and collapses duplicated pricing logic into a shared helper. Runs `unittest` and confirms `loc_reduction_oracle.py` exits 0 with lower LOC and preserved tests.

## Run

```bash
./examples/prose-and-loc-demo/run_demo.sh
```
