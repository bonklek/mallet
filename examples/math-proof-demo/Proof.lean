/-!
Initial Proof Skeleton (2 `sorry`s) for the Mallet Math Proof Demo.
Hillclimbed monotonically from 2 -> 1 -> 0 `sorry`s in `run_demo.sh`.
-/

namespace MalletMathDemo

theorem sq_succ (n : Nat) : (n + 1) * (n + 1) = n * n + (2 * n + 1) := by
  sorry

theorem sum_odd_eq_sq (n : Nat) : sumOdd n = n * n := by
  induction n with
  | zero => rfl
  | succ k ih =>
    sorry

theorem target_proved : TargetConjecture :=
  sum_odd_eq_sq

end MalletMathDemo
