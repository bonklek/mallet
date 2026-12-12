# Audit Demo (`audit-demo`)

A small, realistic Python billing ledger mini-project designed to demonstrate Mallet's incremental audit workflow (`init`, `scan`, `next`, `record-audit`, `status`) using `--state-dir` zero-pollution mode.

## Structure

- `src/ledger.py` — Core billing ledger calculations containing three intentional defects for audit lenses to uncover:
  1. **Subtle Logic Bug #1 (`split_cents`)**: Truncates integer division without distributing remainder cents, violating conservation of money (`sum(parts) != total_cents` for non-divisible splits).
  2. **Subtle Logic Bug #2 (`net_balance_cents`)**: Clamps the running subtotal to `0` after every transaction instead of clamping only the final balance, so a credit followed by a charge produces an inflated balance.
  3. **Intentional $O(n^2)$ Bottleneck (`find_duplicate_transactions`)**: Uses a Python `list` membership check (`txn_id in seen`) inside a loop instead of a `set`, causing quadratic runtime on large ledgers.
- `src/reporting.py` — Clean summary formatter (included so `mallet scan` demonstrates partial per-file coverage after auditing `src/ledger.py`).
- `tests/test_ledger.py` — Passing `unittest` suite covering the happy paths (just like a real codebase prior to a Mallet audit).
- `run_demo.sh` — Copies the project into a temporary git repository, runs the test suite, and walks through a full `mallet` audit lifecycle with `--state-dir`.

## Run

```bash
./examples/audit-demo/run_demo.sh
```
