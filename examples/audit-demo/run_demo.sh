#!/usr/bin/env bash
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
MALLET_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
MALLET_CLI="$MALLET_ROOT/tools/mallet.py"

TMP_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/mallet-audit-demo.XXXXXX")"
trap 'rm -rf "$TMP_ROOT"' EXIT

REPO_DIR="$TMP_ROOT/repo"
STATE_DIR="$TMP_ROOT/mallet-state"

echo "==> Creating isolated demo repo in $REPO_DIR"
mkdir -p "$REPO_DIR"
cp -R "$SCRIPT_DIR/src" "$SCRIPT_DIR/tests" "$REPO_DIR/"

git -C "$REPO_DIR" init -q
git -C "$REPO_DIR" config user.name "Mallet Demo"
git -C "$REPO_DIR" config user.email "demo@mallet.local"
git -C "$REPO_DIR" add .
git -C "$REPO_DIR" commit -q -m "Initial commit: billing ledger mini-project"

echo "==> Running baseline unit tests"
(cd "$REPO_DIR" && python3 -m unittest discover -s tests -v)

echo "==> 1. mallet init (zero-pollution --state-dir)"
python3 "$MALLET_CLI" init --repo "$REPO_DIR" --state-dir "$STATE_DIR"

echo "==> 2. mallet scan --lens bug-audit (initial unaudited files)"
python3 "$MALLET_CLI" scan --lens bug-audit --repo "$REPO_DIR" --state-dir "$STATE_DIR"

echo "==> 3. mallet next --lens bug-audit (deterministic next bounded task)"
python3 "$MALLET_CLI" next --lens bug-audit --repo "$REPO_DIR" --state-dir "$STATE_DIR"

echo "==> 4. mallet record-audit (record bug-audit provenance for src/ledger.py)"
python3 "$MALLET_CLI" record-audit \
  --lens bug-audit \
  --files src/ledger.py \
  --summary "Identified split_cents rounding loss and mid-stream balance clamp in net_balance_cents" \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR"

echo "==> 5. mallet scan --lens bug-audit (src/ledger.py is now up-to-date)"
python3 "$MALLET_CLI" scan --lens bug-audit --repo "$REPO_DIR" --state-dir "$STATE_DIR"

echo "==> 6. mallet status (cross-lens coverage & state summary)"
python3 "$MALLET_CLI" status --repo "$REPO_DIR" --state-dir "$STATE_DIR"

echo "==> Verifying zero-pollution: target repo working tree must be clean"
DIRTY="$(git -C "$REPO_DIR" status --porcelain)"
if [ -n "$DIRTY" ]; then
  echo "ERROR: target repo was dirtied:" >&2
  echo "$DIRTY" >&2
  exit 1
fi
echo "OK: target repo git status is completely clean."
