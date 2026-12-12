/-
  Mallet Stage 2/3/4 Lean 4 Lemma DAG Starter Template

  Anti-Statement-Gaming Layout (REQUIRED for real proof runs):
    Split into TWO files so the theorem statement cannot be weakened:
      1. `TargetStatement.lean` (IMMUTABLE — lock immediately with
         `python3 <mallet>/tools/mallet.py verify-lock create --run-id <id> TargetStatement.lean`):
           -- TargetStatement.lean
           namespace MalletMathProof
           def TargetProp (n : Int) : Prop := 2 * n - 1 ≤ n * n
           end MalletMathProof
      2. `Proof.lean` (MUTABLE — `import TargetStatement`):
           Provides the helper Lemma DAG and proves
           `theorem main_theorem (n : Int) : MalletMathProof.TargetProp n`.

  Incremental Build Discipline (Stage 3):
    - ALWAYS check isolated files/lemmas with a timeout:
        timeout 60 lake env lean Proof.lean
        # or standalone:
        timeout 60 lean -DwarningAsError=true Proof.lean
    - NEVER run full `lake build` / Mathlib rebuilds inside a tactic loop.

  Workflow:
    1. Stage 1: Confirm `falsify_starter.py` exits 0 (no small counterexample).
    2. Stage 2: Lock `TargetStatement.lean` via `mallet verify-lock create`, then
       typecheck `Proof.lean` with `sorry`-stubbed leaf helper lemmas.
    3. Stage 3: Hillclimb `(remaining_sorry_count, subgoal_count)` monotonically
       down to `(0, 0)`. Assign disjoint leaf lemmas to parallel swarm workers.
    4. Stage 4: Kernel Soundness Gate — `mallet verify-lock check`, zero `sorry`,
       zero warnings (`-DwarningAsError=true`), and `#print axioms main_theorem`
       prints ONLY standard axioms (`propext`, `Classical.choice`, `Quot.sound` — or none).
-/

namespace MalletMathProof

/-! ## Locked Statement Section (move into immutable `TargetStatement.lean`) -/

/-- Exact target proposition; lock in `TargetStatement.lean` via `mallet verify-lock`. -/
def TargetProp (n : Int) : Prop :=
  2 * n - 1 ≤ n * n

/-! ## Mutable Proof Section (`Proof.lean` — `import TargetStatement`) -/

/-! ### Helper Lemma DAG (Disjoint Leaves) -/

/-- [LEAF-1 | Worker-A] Algebraic lower bound for squares. -/
lemma sq_sub_two_mul_add_one_nonneg (n : Int) :
    0 ≤ n * n - 2 * n + 1 := by
  -- Stage 2 skeleton: start with `sorry`, then discharge with fast tactics first.
  have h : n * n - 2 * n + 1 = (n - 1) * (n - 1) := by
    omega
  rw [h]
  exact Int.mul_self_nonneg (n - 1)

/-- [LEAF-2 | Worker-B] Rearrangement helper connecting difference to inequality. -/
lemma le_of_sub_add_one_nonneg {a b : Int} (h : 0 ≤ a - b + 1) :
    b - 1 ≤ a := by
  omega

/-! ### Main Theorem (Assembled from Helper DAG against locked `TargetProp`) -/

/-- Target theorem: proves the locked `TargetProp n` for all integers `n`.
    In Stage 2, this body must already typecheck using the helper lemmas,
    even while leaf lemmas are still `sorry`. -/
theorem main_theorem (n : Int) : TargetProp n := by
  unfold TargetProp
  have h1 : 0 ≤ n * n - 2 * n + 1 := sq_sub_two_mul_add_one_nonneg n
  exact le_of_sub_add_one_nonneg h1

/-! ## Stage 4: Kernel Soundness Gate -/
-- Must show NO `sorryAx` and NO custom/unsound axioms.
#print axioms main_theorem

end MalletMathProof
