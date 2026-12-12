#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
MALLET_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
MALLET_CLI="$MALLET_ROOT/tools/mallet.py"

TMP_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/mallet-formal-verify-demo.XXXXXX")"
trap 'rm -rf "$TMP_ROOT"' EXIT

REPO_DIR="$TMP_ROOT/repo"
STATE_DIR="$TMP_ROOT/mallet-state"
RUN_ID="fv-escrow-demo"
LOCKFILE="$STATE_DIR/locks/${RUN_ID}.lock.json"

echo "==> Creating isolated demo repo in $REPO_DIR"
mkdir -p "$REPO_DIR"
cp -R "$SCRIPT_DIR/src" "$SCRIPT_DIR/specs" "$REPO_DIR/"
chmod +x "$REPO_DIR/specs/check_invariants.py"

git -C "$REPO_DIR" init -q
git -C "$REPO_DIR" config user.name "Mallet Demo"
git -C "$REPO_DIR" config user.email "demo@mallet.local"
git -C "$REPO_DIR" add .
git -C "$REPO_DIR" commit -q -m "Initial commit: escrow state machine + TLA+ spec & invariant checker"

echo "==> 1. mallet init (zero-pollution --state-dir)"
python3 "$MALLET_CLI" init --repo "$REPO_DIR" --state-dir "$STATE_DIR"

echo "==> 2. mallet scan --lens formal-verify (initial unaudited files)"
python3 "$MALLET_CLI" scan --lens formal-verify --repo "$REPO_DIR" --state-dir "$STATE_DIR"

echo "==> 3. mallet verify-lock create (lock specs/Escrow.tla & specs/check_invariants.py)"
python3 "$MALLET_CLI" verify-lock create \
  --run-id "$RUN_ID" \
  --command "python3 specs/check_invariants.py" \
  --allow-mutable "src/*.py" \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR" \
  specs/Escrow.tla specs/check_invariants.py

echo "==> 4. mallet verify-lock check (verify spec & checker integrity)"
python3 "$MALLET_CLI" verify-lock check "$LOCKFILE" \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR"

echo "==> 5. Running bounded exhaustive invariant checker on clean src/escrow.py"
python3 "$REPO_DIR/specs/check_invariants.py"

echo "==> 6. Stage 4 code-level fault injection (inject double-payout bug in src/escrow.py)"
python3 - "$REPO_DIR/src/escrow.py" <<'PYEOF'
import sys
from pathlib import Path

p = Path(sys.argv[1])
text = p.read_text(encoding="utf-8")
target = '        status="RELEASED",\n        buyer_bal=state.buyer_bal,\n        seller_bal=state.seller_bal + payout,\n        escrow_bal=0,'
mutated = '        status="RELEASED",\n        buyer_bal=state.buyer_bal,\n        seller_bal=state.seller_bal + payout,\n        escrow_bal=state.escrow_bal,  # INJECTED FAULT: forgot to zero escrow_bal'
assert target in text, "Expected target snippet not found in escrow.py"
p.write_text(text.replace(target, mutated, 1), encoding="utf-8")
PYEOF

echo "==>    Running invariant checker against mutated src/escrow.py (must fail with counterexample)"
if python3 "$REPO_DIR/specs/check_invariants.py"; then
  echo "ERROR: Stage 4 fault injection was NOT caught by check_invariants.py!" >&2
  exit 1
fi
echo "OK: Stage 4 fault injection caught by invariant checker (non-vacuous verification proven)."

echo "==> 7. Restoring clean src/escrow.py and re-verifying lock + invariants"
git -C "$REPO_DIR" checkout -- src/escrow.py
python3 "$MALLET_CLI" verify-lock check "$LOCKFILE" \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR"
python3 "$REPO_DIR/specs/check_invariants.py"

echo "==> 8. mallet record-audit --lens formal-verify"
python3 "$MALLET_CLI" record-audit \
  --lens formal-verify \
  --files src/escrow.py \
  --summary "Verified TypeOK, ConservationOfFunds, NonNegativeBalances, EscrowZeroWhenSettled, TerminalStatesAbsorbing via exhaustive BFS + Stage 4 fault injection" \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR"

echo "==> 9. mallet scan --lens formal-verify & mallet status"
python3 "$MALLET_CLI" scan --lens formal-verify --repo "$REPO_DIR" --state-dir "$STATE_DIR"
python3 "$MALLET_CLI" status --repo "$REPO_DIR" --state-dir "$STATE_DIR"

echo "==> Verifying zero-pollution: target repo working tree must be clean"
DIRTY="$(git -C "$REPO_DIR" status --porcelain)"
if [ -n "$DIRTY" ]; then
  echo "ERROR: target repo was dirtied:" >&2
  echo "$DIRTY" >&2
  exit 1
fi
echo "OK: target repo git status is completely clean."
