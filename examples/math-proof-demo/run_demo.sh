#!/usr/bin/env bash
set -euo pipefail

export PYTHONDONTWRITEBYTECODE=1

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
MALLET_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
MALLET_CLI="$MALLET_ROOT/tools/mallet.py"
SORRY_COUNTER="$MALLET_ROOT/templates/math-proof/sorry_counter.py"
AXIOM_CHECK="$MALLET_ROOT/templates/math-proof/axiom_check.py"

TMP_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/mallet-math-proof-demo.XXXXXX")"
trap 'rm -rf "$TMP_ROOT"' EXIT

REPO_DIR="$TMP_ROOT/repo"
STATE_DIR="$TMP_ROOT/mallet-state"
RUN_ID="math-proof-demo"
LOCKFILE="$STATE_DIR/locks/${RUN_ID}.lock.json"

echo "==> Creating isolated demo repo in $REPO_DIR"
mkdir -p "$REPO_DIR"
cp "$SCRIPT_DIR/falsify_conjecture.py" \
   "$SCRIPT_DIR/TargetStatement.lean" \
   "$SCRIPT_DIR/Proof.lean" \
   "$REPO_DIR/"
chmod +x "$REPO_DIR/falsify_conjecture.py"

git -C "$REPO_DIR" init -q
git -C "$REPO_DIR" config user.name "Mallet Demo"
git -C "$REPO_DIR" config user.email "demo@mallet.local"
git -C "$REPO_DIR" add .
git -C "$REPO_DIR" commit -q -m "Initial commit: conjecture falsifier, TargetStatement.lean, Proof.lean (2 sorrys)"

echo "==> 1. mallet init (zero-pollution --state-dir)"
python3 "$MALLET_CLI" init --repo "$REPO_DIR" --state-dir "$STATE_DIR"

echo "==> 2. Stage 1 — Empirical falsification before proof search"
python3 "$REPO_DIR/falsify_conjecture.py"

echo "==> 3. Stage 2 — Lock TargetStatement.lean (allow only Proof.lean to mutate)"
python3 "$MALLET_CLI" verify-lock create \
  --run-id "$RUN_ID" \
  --command "python3 $SORRY_COUNTER --fail-on-nonzero Proof.lean" \
  --metric-direction minimize \
  --allow-mutable "Proof.lean" \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR" \
  TargetStatement.lean

python3 "$MALLET_CLI" verify-lock check "$LOCKFILE" \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR"

echo "==> 4. Stage 3 — Initialize experiment ledger (minimize remaining_sorrys)"
python3 "$MALLET_CLI" experiment init \
  --run-id "$RUN_ID" \
  --metric remaining_sorrys \
  --direction minimize \
  --plateau-threshold 3 \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR"

SCORE_0="$(python3 "$SORRY_COUNTER" --score-only "$REPO_DIR/Proof.lean")"
echo "==>    Baseline sorry count: $SCORE_0"
python3 "$MALLET_CLI" experiment record \
  --run-id "$RUN_ID" \
  --score "$SCORE_0" \
  --status keep \
  --hypothesis "Initial lemma DAG skeleton (2 sorrys)" \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR"

echo "==>    Hillclimb iter 2: prove helper theorem sq_succ (2 -> 1 sorry)"
cat <<'LEANEOF' > "$REPO_DIR/Proof.lean"
/-!
Proof in progress (1 `sorry` remaining): helper `sq_succ` proved.
-/

namespace MalletMathDemo

theorem sq_succ (n : Nat) : (n + 1) * (n + 1) = n * n + (2 * n + 1) := by
  simp [Nat.mul_add, Nat.add_mul, Nat.two_mul, Nat.add_assoc, Nat.add_comm]

theorem sum_odd_eq_sq (n : Nat) : sumOdd n = n * n := by
  induction n with
  | zero => rfl
  | succ k ih =>
    sorry

theorem target_proved : TargetConjecture :=
  sum_odd_eq_sq

end MalletMathDemo
LEANEOF

git -C "$REPO_DIR" add Proof.lean
git -C "$REPO_DIR" commit -q -m "Prove sq_succ helper theorem (1 sorry remaining)"

SCORE_1="$(python3 "$SORRY_COUNTER" --score-only "$REPO_DIR/Proof.lean")"
echo "==>    After proving sq_succ: sorry count = $SCORE_1"
python3 "$MALLET_CLI" experiment record \
  --run-id "$RUN_ID" \
  --score "$SCORE_1" \
  --status keep \
  --hypothesis "Prove helper algebraic identity sq_succ" \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR"

echo "==>    Hillclimb iter 3: complete induction in sum_odd_eq_sq (1 -> 0 sorrys)"
cat <<'LEANEOF' > "$REPO_DIR/Proof.lean"
/-!
Completed Proof (0 `sorry`s): proves MalletMathDemo.TargetConjecture.
-/

namespace MalletMathDemo

theorem sq_succ (n : Nat) : (n + 1) * (n + 1) = n * n + (2 * n + 1) := by
  simp [Nat.mul_add, Nat.add_mul, Nat.two_mul, Nat.add_assoc, Nat.add_comm]

theorem sum_odd_eq_sq (n : Nat) : sumOdd n = n * n := by
  induction n with
  | zero => rfl
  | succ k ih =>
    rw [sumOdd, ih, sq_succ]

theorem target_proved : TargetConjecture :=
  sum_odd_eq_sq

end MalletMathDemo
LEANEOF

git -C "$REPO_DIR" add Proof.lean
git -C "$REPO_DIR" commit -q -m "Complete induction proof of sum_odd_eq_sq (0 sorrys)"

SCORE_2="$(python3 "$SORRY_COUNTER" --score-only "$REPO_DIR/Proof.lean")"
echo "==>    After completing induction: sorry count = $SCORE_2"
python3 "$MALLET_CLI" experiment record \
  --run-id "$RUN_ID" \
  --score "$SCORE_2" \
  --status keep \
  --hypothesis "Close inductive step using ih and sq_succ" \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR"

echo "==> 5. Stage 4 — Lock integrity, zero-sorry gate, and axiom soundness check"
python3 "$MALLET_CLI" verify-lock check "$LOCKFILE" \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR"

python3 "$SORRY_COUNTER" --fail-on-nonzero "$REPO_DIR/Proof.lean"

if command -v lean >/dev/null 2>&1; then
  echo "==>    Detected lean on PATH; running live Lean 4 kernel + #print axioms"
  CHECK_LEAN="$TMP_ROOT/verify_axioms.lean"
  cat "$REPO_DIR/TargetStatement.lean" "$REPO_DIR/Proof.lean" > "$CHECK_LEAN"
  printf '\n#print axioms MalletMathDemo.target_proved\n' >> "$CHECK_LEAN"
  lean -DwarningAsError=true "$CHECK_LEAN" | python3 "$AXIOM_CHECK" --theorem MalletMathDemo.target_proved
else
  echo "==>    lean not installed on PATH; running Stage 4 axiom_check.py on simulated #print axioms output"
  printf "'MalletMathDemo.target_proved' depends on axioms: [propext]\n" \
    | python3 "$AXIOM_CHECK" --theorem MalletMathDemo.target_proved
fi

echo "==>    Verifying fail-closed rejection of sorryAx in axiom_check.py"
if printf "'MalletMathDemo.target_proved' depends on axioms: [propext, sorryAx]\n" \
    | python3 "$AXIOM_CHECK" --theorem MalletMathDemo.target_proved >/dev/null 2>&1; then
  echo "ERROR: axiom_check.py failed to reject sorryAx!" >&2
  exit 1
fi
echo "OK: axiom_check.py rejected sorryAx (fail-closed)."

echo "==> 6. Close experiment ledger and display final status"
python3 "$MALLET_CLI" experiment close \
  --run-id "$RUN_ID" \
  --status completed \
  --reason "Hillclimbed 2 -> 1 -> 0 sorrys; TargetStatement.lean lock & Stage 4 axiom check passed" \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR"

python3 "$MALLET_CLI" experiment status \
  --run-id "$RUN_ID" \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR"

echo "==> Verifying zero-pollution: target repo working tree must be clean"
DIRTY="$(git -C "$REPO_DIR" status --porcelain)"
if [ -n "$DIRTY" ]; then
  echo "ERROR: target repo was dirtied:" >&2
  echo "$DIRTY" >&2
  exit 1
fi
echo "OK: target repo git status is completely clean."
