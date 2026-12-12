# Math Proof Demo (`math-proof-demo`)

A self-contained Lean 4 + Python demonstration of the 4-stage `mallet-math-proof` pipeline in zero-pollution `--state-dir` mode.

## Pipeline Demonstrated

1. **Stage 1 — Empirical Falsification (`falsify_conjecture.py`)**:
   Tests the conjecture $\sum_{k=0}^{n-1} (2k + 1) = n^2$ (`sumOdd n = n * n`) across small and random cases before investing proof effort.
2. **Stage 2 — Lock the Target Statement (`TargetStatement.lean`)**:
   Locks `TargetStatement.lean` via `mallet verify-lock create --allow-mutable Proof.lean` so the agent cannot weaken or alter the formal statement.
3. **Stage 3 — Monotonic `sorry` Hillclimbing (`Proof.lean`)**:
   Starts with 2 `sorry` placeholders in `Proof.lean` and hillclimbs `2 → 1 → 0`, tracking the remaining `sorry` count with `templates/math-proof/sorry_counter.py --score-only` and `mallet experiment init|record|status|close`.
4. **Stage 4 — Kernel & Axiom Soundness Gate**:
   Verifies `TargetStatement.lean` lock integrity (`mallet verify-lock check`), asserts zero remaining `sorry`/`admit`/custom `axiom` (`sorry_counter.py --fail-on-nonzero`), and validates `#print axioms` output via `templates/math-proof/axiom_check.py` (using `lean` if installed, or simulated `#print axioms` output otherwise).

## Run

```bash
./examples/math-proof-demo/run_demo.sh
```
