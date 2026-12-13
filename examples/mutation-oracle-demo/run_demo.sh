#!/usr/bin/env bash
set -euo pipefail

export PYTHONDONTWRITEBYTECODE=1

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
MALLET_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
MUTATION_ORACLE="$MALLET_ROOT/templates/lenses/mutation_oracle.py"

TMP_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/mallet-mut.XXXXXX")"
trap 'rm -rf "$TMP_ROOT"' EXIT

REPO_DIR="$TMP_ROOT/repo"
mkdir -p "$REPO_DIR/src" "$REPO_DIR/tests"

echo "==> 1. Creating synthetic Python module and weak test suite in $REPO_DIR"
cat <<'PYEOF' > "$REPO_DIR/src/pricing.py"
"""Discount pricing helper for mutation-oracle demo."""


def apply_discount(amount: int, pct: int, is_vip: bool) -> int:
    if amount <= 0:
        return 0
    if is_vip and pct >= 10:
        return amount - (amount * pct) // 100
    return amount
PYEOF

cat <<'PYEOF' > "$REPO_DIR/tests/test_pricing.py"
import unittest
from src.pricing import apply_discount


class PricingTests(unittest.TestCase):
    def test_zero_amount(self) -> None:
        # Weak suite: only checks amount == 0, misses VIP/percentage branches!
        self.assertEqual(apply_discount(0, 20, True), 0)
PYEOF

SHA_BEFORE="$(python3 -c 'import hashlib,pathlib,sys; print(hashlib.sha256(pathlib.Path(sys.argv[1]).read_bytes()).hexdigest())' "$REPO_DIR/src/pricing.py")"

echo "==> 2. Running mutation_oracle.py --fail-below 0.75 on weak test suite (expect FAIL)"
set +e
WEAK_JSON="$(python3 "$MUTATION_ORACLE" \
  --repo "$REPO_DIR" \
  --target src/pricing.py \
  --test-cmd "python3 -m unittest tests/test_pricing.py" \
  --fail-below 0.75 \
  --format json)"
WEAK_RC=$?
set -e

if [ "$WEAK_RC" -eq 0 ]; then
  echo "ERROR: Expected mutation_oracle.py to fail on weak test suite, but it exited 0!" >&2
  exit 1
fi

python3 - "$WEAK_JSON" <<'PYEOF'
import json, sys
data = json.loads(sys.argv[1])
assert data["survived"] > 0, f"Expected surviving mutants on weak suite, got {data}"
assert data["mutation_score"] < 0.75, f"Expected score < 0.75, got {data}"
print(f"OK: weak suite rejected by --fail-below 0.75 (score={data['mutation_score']}, survived={data['survived']})")
PYEOF

echo "==> 3. Hardening test suite with boundary & branch assertions"
cat <<'PYEOF' > "$REPO_DIR/tests/test_pricing.py"
import unittest
from src.pricing import apply_discount


class PricingTests(unittest.TestCase):
    def test_non_positive_amounts(self) -> None:
        self.assertEqual(apply_discount(0, 20, True), 0)
        self.assertEqual(apply_discount(-50, 20, True), 0)

    def test_vip_discount_boundaries(self) -> None:
        self.assertEqual(apply_discount(100, 10, True), 90)
        self.assertEqual(apply_discount(200, 25, True), 150)
        self.assertEqual(apply_discount(100, 9, True), 100)

    def test_non_vip_no_discount(self) -> None:
        self.assertEqual(apply_discount(100, 20, False), 100)
PYEOF

echo "==> 4. Re-running mutation_oracle.py --fail-below 0.75 on hardened suite (expect PASS)"
STRONG_JSON="$(python3 "$MUTATION_ORACLE" \
  --repo "$REPO_DIR" \
  --target src/pricing.py \
  --test-cmd "python3 -m unittest tests/test_pricing.py" \
  --fail-below 0.75 \
  --format json)"

python3 - "$STRONG_JSON" <<'PYEOF'
import json, sys
data = json.loads(sys.argv[1])
assert data["mutation_score"] >= 0.75, f"Expected score >= 0.75, got {data}"
assert data["killed"] > 0, f"Expected killed > 0, got {data}"
print(f"OK: hardened suite passed --fail-below 0.75 (score={data['mutation_score']}, killed={data['killed']}/{data.get('total_mutants', data.get('evaluated_mutants', '?'))})")
PYEOF

SHA_AFTER="$(python3 -c 'import hashlib,pathlib,sys; print(hashlib.sha256(pathlib.Path(sys.argv[1]).read_bytes()).hexdigest())' "$REPO_DIR/src/pricing.py")"
if [ "$SHA_BEFORE" != "$SHA_AFTER" ]; then
  echo "ERROR: Target file SHA-256 changed ($SHA_BEFORE -> $SHA_AFTER)!" >&2
  exit 1
fi
echo "OK: target src/pricing.py SHA-256 unchanged ($SHA_AFTER)."
