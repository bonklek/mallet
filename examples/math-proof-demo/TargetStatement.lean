/-!
Locked Target Statement for the Mallet Math Proof Demo.
This file is cryptographically locked via `mallet verify-lock create` so the
proof agent cannot weaken or alter the formal conjecture.
-/

namespace MalletMathDemo

def sumOdd : Nat → Nat
  | 0 => 0
  | n + 1 => sumOdd n + (2 * n + 1)

/-- Target conjecture: the sum of the first `n` odd natural numbers equals `n * n`. -/
def TargetConjecture : Prop :=
  ∀ n : Nat, sumOdd n = n * n

end MalletMathDemo
