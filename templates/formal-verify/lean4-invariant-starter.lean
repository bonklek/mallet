/-
  Mallet Stage 2/3/4 Lean 4 State-Machine Invariant Starter Template

  Zero external dependencies (pure Lean 4 core). Copy into your target repo
  and replace `State`, `Step`, and `Inv` with the model from `spec-plan.md`.

  Quick run:
    lean lean4-invariant-starter.lean
    # or inside a Lake project:
    lake env lean <path/to/file.lean>
-/

namespace MalletInvariant

/-- Abstract state of the system under verification. -/
structure State where
  fromBal : Nat
  toBal   : Nat
  total   : Nat
  deriving Repr, DecidableEq

/-- Initial state predicate. -/
def Init (s : State) : Prop :=
  s.fromBal + s.toBal = s.total

/-- Atomic state transitions. -/
inductive Step : State → State → Prop where
  | transfer (s : State) (amt : Nat) (h : amt ≤ s.fromBal) :
      -- MUTATION HOOK (Stage 4 Anti-Vacuity):
      -- Temporarily change `s.toBal + amt` to `s.toBal + amt + 1` (or drop `h`)
      -- and verify that `inv_step` FAILS to typecheck.
      Step s { s with fromBal := s.fromBal - amt, toBal := s.toBal + amt }
  | noop (s : State) :
      Step s s

/-- Reflexive-transitive closure of `Step` (all reachable states). -/
inductive Reachable : State → Prop where
  | init {s : State} : Init s → Reachable s
  | step {s s' : State} : Reachable s → Step s s' → Reachable s'

/-- Target safety invariant (`INV-1`: conservation of total balance). -/
def Inv (s : State) : Prop :=
  s.fromBal + s.toBal = s.total

/-- Base case: every initial state satisfies `Inv`. -/
theorem inv_init {s : State} (h : Init s) : Inv s :=
  h

/-- Inductive step: every valid transition preserves `Inv`. -/
theorem inv_step {s s' : State} (hInv : Inv s) (hStep : Step s s') : Inv s' := by
  cases hStep with
  | transfer _ amt hLe =>
      unfold Inv at hInv ⊢
      omega
  | noop _ =>
      exact hInv

/-- Main safety theorem: `Inv` holds for all reachable states. -/
theorem inv_reachable {s : State} (hReach : Reachable s) : Inv s := by
  induction hReach with
  | init hInit => exact inv_init hInit
  | step _ hStep ih => exact inv_step ih hStep

-- Kernel Soundness Gate: verify only standard axioms are used (no `sorryAx`).
#print axioms inv_reachable

end MalletInvariant
