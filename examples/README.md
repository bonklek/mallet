# Mallet Examples

Self-contained, runnable demonstrations of Mallet's core operating modes.
All demos use **pure Python 3 stdlib + POSIX shell** (zero external dependencies) and execute inside an isolated temporary directory so your repository working tree stays completely clean.

## Demos

| Demo | Mode | What It Demonstrates | Run |
|---|---|---|---|
| [`audit-demo/`](audit-demo/) | Audit & Bug/Efficiency Hunting | A realistic billing/ledger mini-project with 2 subtle logic bugs and 1 intentional $O(n^2)$ bottleneck. Exercises `mallet init`, `scan`, `next`, `record-audit`, and `status` in zero-pollution `--state-dir` mode. | `./examples/audit-demo/run_demo.sh` |
| [`metric-grind-demo/`](metric-grind-demo/) | Continuous Metric Grinding | An unoptimized text-indexing & search kernel with an immutable correctness+timing oracle (`verifier.sh` + `bench.py`). Exercises `mallet verify-lock create\|run\|compare` and `mallet experiment init\|record\|status\|summary`. | `./examples/metric-grind-demo/run_demo.sh` |
| [`formal-verify-demo/`](formal-verify-demo/) | Formal Verification & Stage 4 Mutation Proof | A two-party escrow state machine (`src/escrow.py`) paired with a TLA+ specification (`specs/Escrow.tla`) and a bounded exhaustive BFS invariant checker (`specs/check_invariants.py`). Exercises `mallet init`, `scan --lens formal-verify`, `verify-lock create\|check`, Stage 4 `mutation_gate.py`, and `record-audit` in zero-pollution `--state-dir` mode. | `./examples/formal-verify-demo/run_demo.sh` |
| [`math-proof-demo/`](math-proof-demo/) | Mathematical Proof Synthesis (`mallet-math-proof`) | End-to-end 4-stage Lean 4 + Python proof hillclimb (`falsify_conjecture.py` → locked `TargetStatement.lean` → `Proof.lean` from 2 `sorry`s to 0 via `sorry_counter.py` & `mallet experiment init\|record\|status\|close` → Stage 4 `axiom_check.py`). Works with or without `lean` installed, in zero-pollution `--state-dir` mode. | `./examples/math-proof-demo/run_demo.sh` |
| [`multiplayer-swarm-demo/`](multiplayer-swarm-demo/) | Multiplayer Swarm Coordination (`mallet-multiplayer`) | Two concurrent workers (`worker-alpha`, `worker-beta`) sharing a zero-pollution `--state-dir`: deterministic `issue create`, prioritized `issue list`, `next --mode hybrid` routing to `claim_issue`, atomic `issue claim` with `LEASE_HELD` & `OPEN_PR_COLLISION` rejection, `issue release --pr-url`, and `issue budget-check` cap tracking. | `./examples/multiplayer-swarm-demo/run_demo.sh` |
| [`security-and-mutation-demo/`](security-and-mutation-demo/) | Security Audit & Mutation Testing (`mallet-security`, `mallet-mutation-test`) | A file-serving & auth-token mini-service (`src/server.py`) with 2 intentional security flaws (path traversal + non-constant-time token comparison) and a weak unit test suite (`tests/test_server.py`) with surviving boundary mutants. Exercises `init`, `scan --lens security`, `scan --lens mutation-test`, `research add` (threat model + `dead_ends[]`), `issue create`, `record-audit`, and `status` in zero-pollution `--state-dir` mode. | `./examples/security-and-mutation-demo/run_demo.sh` |
| [`prose-and-loc-demo/`](prose-and-loc-demo/) | Prose Clarity & LOC Reduction (`mallet-prose-audit`, `mallet-loc-reduction`) | Isolated sandbox exercising `prose_audit_oracle.py` (catching >28-word sentences, rejecting `MUST NOT -> MUST` meaning flips, passing clean rewrites) and `loc_reduction_oracle.py` (rejecting test deletion via `TEST_COUNT_DROPPED`, passing duplicate-collapse LOC reductions with preserved tests). | `./examples/prose-and-loc-demo/run_demo.sh` |
| [`monorepo-control-plane-demo/`](monorepo-control-plane-demo/) | Monorepo Control Plane v2 (`autocritique`, `CODEOWNERS`, `check-all`) | Synthetic 2-package monorepo exercising `autocritique --strategy hardening`, `ambition set-path`, `scan --owner @team-core`, and `verify-lock check-all --strict --require-lock` (including `EMPTY_LOCK_CONTRACT` rejection). | `./examples/monorepo-control-plane-demo/run_demo.sh` |
| [`greenfield-and-mcp-demo/`](greenfield-and-mcp-demo/) | Greenfield Discovery & Native MCP (`mallet greenfield`, `mallet-mcp`) | Isolated sandbox exercising `greenfield scan\|propose\|promote\|reject` (campaign promotion + research dead-end logging) and a live JSON-RPC 2.0 stdio handshake against `tools/mallet_mcp.py`. | `./examples/greenfield-and-mcp-demo/run_demo.sh` |
| [`compounding-engine-demo/`](compounding-engine-demo/run_demo.sh) | Closed-Loop Compounding Engine (Campaigns 35–40) | Full closed-loop sandbox exercising `meta record` (Wright's Law slope), `graph build\|impact\|context`, `meta distill-failures`, `playbook scaffold-oracle\|verify`, `verify --changed --dry-run`, `evolve init\|record\|frontier\|reflect\|promote`, and `meta allocate`. | `./examples/compounding-engine-demo/run_demo.sh` |
| [`orchestrator-goal-loop-demo/`](orchestrator-goal-loop-demo/run_demo.sh) | Thin-Orchestrator Goal Loop (`mallet pulse`, `mallet roster`) | Zero-pollution sandbox exercising single-pulse orientation (`< 2500` chars), elastic worker registration, 3-cycle stall hysteresis (`retire_worker`), worker retirement, and live MCP `mallet_pulse` tool call. | `./examples/orchestrator-goal-loop-demo/run_demo.sh` |

## Prerequisites

- Python 3.10+ (stdlib only)
- `git`
- POSIX `sh` / `bash`
- *(Optional for `math-proof-demo`)* Lean 4 (`lean`) — used automatically if installed; otherwise the demo runs the full harness with simulated `#print axioms` output.

All `run_demo.sh` scripts resolve `tools/mallet.py` relative to this repository automatically (no `pip install` required).
