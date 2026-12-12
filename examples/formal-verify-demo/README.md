# Formal Verification Demo (`formal-verify-demo`)

A runnable, zero-dependency formal-verification demonstration pairing a Python two-party escrow state machine with a TLA+ specification, a bounded exhaustive BFS invariant checker, and a Stage 4 code-level fault-injection mutation test.

## Structure

- `src/escrow.py` — Immutable-transition two-party escrow state machine (`INIT` → `FUNDED` → `RELEASED` | `REFUNDED`, with `DISPUTED` arbitration).
- `specs/Escrow.tla` — Companion TLA+ specification encoding the state machine and safety invariants (`TypeOK`, `ConservationOfFunds`, `NonNegativeBalances`, `EscrowZeroWhenSettled`).
- `specs/check_invariants.py` — Executable zero-dependency bounded exhaustive BFS state explorer that drives `src/escrow.py` directly, verifies all safety invariants across every reachable state and transition, and prints a minimal counterexample trace if any invariant fails.
- `run_demo.sh` — Copies the project into a temporary git repository and walks through:
  1. `mallet init` (with `--state-dir` zero-pollution mode)
  2. `mallet scan --lens formal-verify`
  3. `mallet verify-lock create` & `check` (locking `specs/Escrow.tla` and `specs/check_invariants.py`, allowing only `src/*.py` to mutate)
  4. Exhaustive invariant verification on clean `src/escrow.py` (PASS)
  5. **Stage 4 Fault Injection**: injects a real double-payout bug into `src/escrow.py`, proves `specs/check_invariants.py` catches it with a concrete counterexample (non-vacuous proof), then reverts `src/escrow.py` and re-verifies lock + invariants
  6. `mallet record-audit --lens formal-verify` & `mallet status`

## Run

```bash
./examples/formal-verify-demo/run_demo.sh
```
