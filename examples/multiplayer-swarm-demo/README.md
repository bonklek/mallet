# Multiplayer Swarm Demo (`multiplayer-swarm-demo`)

A self-contained, zero-dependency demonstration of Mallet's multiplayer issue/PR swarm coordination protocol (`mallet-multiplayer`) with two concurrent workers (`worker-alpha` and `worker-beta`) sharing a zero-pollution `--state-dir`.

## Workflow Demonstrated

1. **Deterministic Issue Creation (`mallet issue create`)**:
   Creates two schema-valid issues (`src/auth.py` at `P0`, `src/cache.py` at `P1`) with deterministic content fingerprints.
2. **Prioritized Queue Inspection (`mallet issue list`)**:
   Displays available, claimed, and blocked issues across the shared state directory.
3. **Dual-Mode Routing (`mallet next --mode hybrid`)**:
   Verifies that `mallet next` routes a fresh worker to `claim_issue` on the highest-priority open issue (`P0`).
4. **Atomic Lease Acquisition & Collision Guards (`mallet issue claim`)**:
   - `worker-alpha` claims the `P0` issue (`src/auth.py`).
   - `worker-beta` attempts to claim the same `P0` issue and is rejected with `LEASE_HELD`.
   - `worker-beta` attempts to claim the `P1` issue (`src/cache.py`) while a simulated open PR snapshot (`--prs-json`) already touches `src/cache.py`, and is rejected with `OPEN_PR_COLLISION`.
5. **Release with PR URL & Budget Accounting (`mallet issue release`, `mallet issue budget-check`)**:
   - `mallet issue budget-check` shows 2 open issues before release.
   - `worker-alpha` releases its lease with `--pr-url https://example.org/org/repo/pull/101`.
   - `mallet issue budget-check` confirms the open count cleanly decrements from 2 → 1.

## Run

```bash
./examples/multiplayer-swarm-demo/run_demo.sh
```
