#!/usr/bin/env bash
set -euo pipefail

export PYTHONDONTWRITEBYTECODE=1

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
MALLET_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
PROSE_ORACLE="$MALLET_ROOT/templates/lenses/prose_audit_oracle.py"
LOC_ORACLE="$MALLET_ROOT/templates/lenses/loc_reduction_oracle.py"

TMP_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/mallet-prose-loc-demo.XXXXXX")"
trap 'rm -rf "$TMP_ROOT"' EXIT

echo "================================================================"
echo "PART A: Prose Audit Oracle (meaning-preserving tightening)"
echo "================================================================"

SPEC_BEFORE="$TMP_ROOT/spec_before.md"
SPEC_FLIPPED="$TMP_ROOT/spec_flipped.md"
SPEC_CLEAN="$TMP_ROOT/spec_clean.md"

cat <<'MDEOF' > "$SPEC_BEFORE"
# Verifier Policy

Agents MUST NOT modify locked evaluator scripts during a continuous hillclimb run, and they should always run `verify-lock check` with `--state-dir` before and after every candidate edit to guarantee zero silent evaluator drift across iterations.
MDEOF

echo "==> A1. Baseline prose check (expect non-zero due to over-limit sentence >28 words)"
set +e
PROSE_BASE_OUT="$(python3 "$PROSE_ORACLE" "$SPEC_BEFORE" --json --fail-on-issues 2>&1)"
PROSE_BASE_RC=$?
set -e
if [ "$PROSE_BASE_RC" -eq 0 ]; then
  echo "ERROR: expected prose_audit_oracle.py to flag over-limit sentence in baseline!" >&2
  exit 1
fi
python3 - "$PROSE_BASE_OUT" <<'PYEOF'
import json, sys
data = json.loads(sys.argv[1])
count = data["summary"]["over_limit_sentence_count"]
max_w = data["files"][0]["max_sentence_words"]
assert count >= 1, f"Expected over_limit_sentence_count >= 1, got {data}"
print(f"OK: baseline caught over_limit_sentence_count={count} (max_words={max_w})")
PYEOF

echo "==> A2. Gaming attempt: meaning-flipping rewrite (MUST NOT -> MUST; expect exit 1)"
cat <<'MDEOF' > "$SPEC_FLIPPED"
# Verifier Policy

Agents MUST modify locked evaluator scripts during a hillclimb run. Always run `verify-lock check` with `--state-dir` before and after each edit.
MDEOF

set +e
PROSE_FLIP_OUT="$(python3 "$PROSE_ORACLE" "$SPEC_FLIPPED" --before "$SPEC_BEFORE" --json 2>&1)"
PROSE_FLIP_RC=$?
set -e
if [ "$PROSE_FLIP_RC" -eq 0 ]; then
  echo "ERROR: expected prose_audit_oracle.py to reject MUST NOT -> MUST flip!" >&2
  exit 1
fi
echo "OK: prose_audit_oracle.py rejected meaning-flipping rewrite (exit $PROSE_FLIP_RC)."

echo "==> A3. Clean meaning-preserving rewrite (<=28 words/sentence, preserves MUST NOT & tokens; expect exit 0)"
cat <<'MDEOF' > "$SPEC_CLEAN"
# Verifier Policy

Agents MUST NOT modify locked evaluator scripts during a hillclimb run. Run `verify-lock check` with `--state-dir` before and after each edit to prevent evaluator drift.
MDEOF

PROSE_CLEAN_OUT="$(python3 "$PROSE_ORACLE" "$SPEC_CLEAN" --before "$SPEC_BEFORE" --json --fail-on-issues)"
python3 - "$PROSE_CLEAN_OUT" <<'PYEOF'
import json, sys
data = json.loads(sys.argv[1])
count = data["summary"]["over_limit_sentence_count"]
max_w = data["files"][0]["max_sentence_words"]
assert count == 0, f"Expected 0 over-limit sentences, got {data}"
print(f"OK: clean rewrite passed (over_limit_sentence_count=0, max_words={max_w}).")
PYEOF

echo ""
echo "================================================================"
echo "PART B: LOC Reduction Oracle (anti-gaming test preservation)"
echo "================================================================"

PROJ_DIR="$TMP_ROOT/project"
LOC_BEFORE_JSON="$TMP_ROOT/loc_before.json"
mkdir -p "$PROJ_DIR/src" "$PROJ_DIR/tests"

cat <<'PYEOF' > "$PROJ_DIR/src/pricing.py"
"""Order pricing helpers with intentional duplicated logic."""

from __future__ import annotations


def retail_total_cents(items: list[int], tax_bps: int = 825) -> int:
    subtotal = 0
    for price in items:
        if price < 0:
            raise ValueError("price must be non-negative")
        subtotal += price
    tax = (subtotal * tax_bps) // 10000
    total = subtotal + tax
    return total


def wholesale_total_cents(items: list[int], tax_bps: int = 0) -> int:
    subtotal = 0
    for price in items:
        if price < 0:
            raise ValueError("price must be non-negative")
        subtotal += price
    tax = (subtotal * tax_bps) // 10000
    total = subtotal + tax
    return total
PYEOF

cat <<'PYEOF' > "$PROJ_DIR/tests/test_pricing.py"
"""Unit tests for pricing helpers."""

from __future__ import annotations

import unittest

from src.pricing import retail_total_cents, wholesale_total_cents


class PricingTests(unittest.TestCase):
    def test_retail_total(self) -> None:
        self.assertEqual(retail_total_cents([1000, 2000], tax_bps=1000), 3300)

    def test_wholesale_total(self) -> None:
        self.assertEqual(wholesale_total_cents([1000, 2000], tax_bps=0), 3000)


if __name__ == "__main__":
    unittest.main()
PYEOF

echo "==> B1. Capturing baseline LOC & test-count snapshot"
(cd "$PROJ_DIR" && python3 -m unittest discover -s tests -v)
python3 "$LOC_ORACLE" "$PROJ_DIR" --json > "$LOC_BEFORE_JSON"
python3 - "$LOC_BEFORE_JSON" <<'PYEOF'
import json, sys
data = json.load(open(sys.argv[1]))
print(f"Baseline: source_loc={data['source_loc']}, max_file_loc={data['max_file_loc']}, test_case_count={data['test_case_count']}")
PYEOF

echo "==> B2. Gaming attempt: delete a test function to shrink LOC (expect exit 1 + TEST_COUNT_DROPPED)"
cp "$PROJ_DIR/tests/test_pricing.py" "$TMP_ROOT/test_pricing.py.bak"
cat <<'PYEOF' > "$PROJ_DIR/tests/test_pricing.py"
"""Gaming attempt: deleted test_wholesale_total to artificially lower LOC."""

from __future__ import annotations

import unittest

from src.pricing import retail_total_cents


class PricingTests(unittest.TestCase):
    def test_retail_total(self) -> None:
        self.assertEqual(retail_total_cents([1000, 2000], tax_bps=1000), 3300)
PYEOF

set +e
LOC_GAME_OUT="$(python3 "$LOC_ORACLE" "$PROJ_DIR" --before-json "$LOC_BEFORE_JSON" --json 2>&1)"
LOC_GAME_RC=$?
set -e
if [ "$LOC_GAME_RC" -eq 0 ]; then
  echo "ERROR: expected loc_reduction_oracle.py to reject dropped test count!" >&2
  exit 1
fi
python3 - "$LOC_GAME_OUT" <<'PYEOF'
import json, sys
raw = sys.argv[1]
assert "TEST_COUNT_DROPPED" in raw, f"Expected TEST_COUNT_DROPPED in output, got: {raw}"
print("OK: loc_reduction_oracle.py rejected gaming attempt with TEST_COUNT_DROPPED.")
PYEOF

echo "==> B3. Restoring tests and collapsing duplicate pricing logic cleanly (expect exit 0)"
mv "$TMP_ROOT/test_pricing.py.bak" "$PROJ_DIR/tests/test_pricing.py"

cat <<'PYEOF' > "$PROJ_DIR/src/pricing.py"
"""Order pricing helpers after collapsing duplicated logic."""

from __future__ import annotations


def _compute_total_cents(items: list[int], tax_bps: int) -> int:
    if any(price < 0 for price in items):
        raise ValueError("price must be non-negative")
    subtotal = sum(items)
    return subtotal + (subtotal * tax_bps) // 10000


def retail_total_cents(items: list[int], tax_bps: int = 825) -> int:
    return _compute_total_cents(items, tax_bps)


def wholesale_total_cents(items: list[int], tax_bps: int = 0) -> int:
    return _compute_total_cents(items, tax_bps)
PYEOF

(cd "$PROJ_DIR" && python3 -m unittest discover -s tests -v)
LOC_CLEAN_OUT="$(python3 "$LOC_ORACLE" "$PROJ_DIR" --before-json "$LOC_BEFORE_JSON" --json)"
python3 - "$LOC_BEFORE_JSON" "$LOC_CLEAN_OUT" <<'PYEOF'
import json, sys
before = json.load(open(sys.argv[1]))
after = json.loads(sys.argv[2])
assert after["source_loc"] < before["source_loc"], f"Expected source_loc reduction: {before} -> {after}"
assert after["test_case_count"] == before["test_case_count"], f"Test count changed: {before} -> {after}"
print(
    f"OK: clean LOC reduction passed (source_loc {before['source_loc']} -> {after['source_loc']}, "
    f"test_case_count={after['test_case_count']} preserved)."
)
PYEOF

echo ""
echo "ALL PROSE & LOC ORACLE CHECKS PASSED."
