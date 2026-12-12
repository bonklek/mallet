# Mallet Examples

Self-contained, runnable demonstrations of Mallet's core operating modes.
All demos use **pure Python 3 stdlib + POSIX shell** (zero external dependencies) and execute inside an isolated temporary directory so your repository working tree stays completely clean.

## Demos

| Demo | Mode | What It Demonstrates | Run |
|---|---|---|---|
| [`audit-demo/`](audit-demo/) | Audit & Bug/Efficiency Hunting | A realistic billing/ledger mini-project with 2 subtle logic bugs and 1 intentional $O(n^2)$ bottleneck. Exercises `mallet init`, `scan`, `next`, `record-audit`, and `status` in zero-pollution `--state-dir` mode. | `./examples/audit-demo/run_demo.sh` |
| [`metric-grind-demo/`](metric-grind-demo/) | Continuous Metric Grinding | An unoptimized text-indexing & search kernel with an immutable correctness+timing oracle (`verifier.sh` + `bench.py`). Exercises `mallet verify-lock create\|check\|compare` and `mallet experiment init\|record\|status`. | `./examples/metric-grind-demo/run_demo.sh` |
| [`formal-verify-demo/`](formal-verify-demo/) | Formal Verification & Stage 4 Mutation Proof | A two-party escrow state machine (`src/escrow.py`) paired with a TLA+ specification (`specs/Escrow.tla`) and a bounded exhaustive BFS invariant checker (`specs/check_invariants.py`). Exercises `mallet init`, `scan --lens formal-verify`, `verify-lock create\|check`, Stage 4 fault-injection mutation testing, and `record-audit` in zero-pollution `--state-dir` mode. | `./examples/formal-verify-demo/run_demo.sh` |

## Prerequisites

- Python 3.10+ (stdlib only)
- `git`
- POSIX `sh` / `bash`

All `run_demo.sh` scripts resolve `tools/mallet.py` relative to this repository automatically (no `pip install` required).
