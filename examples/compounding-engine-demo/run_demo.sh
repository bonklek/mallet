#!/usr/bin/env bash
set -euo pipefail

export PYTHONDONTWRITEBYTECODE=1

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
MALLET_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
MALLET_CLI="$MALLET_ROOT/tools/mallet.py"

TMP_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/mallet-compounding-demo.XXXXXX")"
trap 'rm -rf "$TMP_ROOT"' EXIT

REPO_DIR="$TMP_ROOT/repo"
STATE_DIR="$TMP_ROOT/mallet-state"

echo "==> Scaffolding synthetic Python repo in $REPO_DIR"
mkdir -p "$REPO_DIR/src" "$REPO_DIR/tests"

cat <<'PYEOF' > "$REPO_DIR/src/__init__.py"
"""Compounding engine demo package."""
PYEOF

cat <<'PYEOF' > "$REPO_DIR/src/core.py"
"""Core arithmetic module."""

from __future__ import annotations


def compute_score(x: int) -> int:
    return x * 2
PYEOF

cat <<'PYEOF' > "$REPO_DIR/src/service.py"
"""Service layer importing src.core."""

from __future__ import annotations

from src.core import compute_score


def handle_request(val: int) -> int:
    return compute_score(val) + 1
PYEOF

cat <<'PYEOF' > "$REPO_DIR/tests/test_service.py"
"""Unit tests for service layer."""

from __future__ import annotations

import unittest

from src.service import handle_request


class ServiceTests(unittest.TestCase):
    def test_handle_request(self) -> None:
        self.assertEqual(handle_request(5), 11)


if __name__ == "__main__":
    unittest.main()
PYEOF

git -C "$REPO_DIR" init -q
git -C "$REPO_DIR" config user.name "Mallet Demo"
git -C "$REPO_DIR" config user.email "demo@mallet.local"
git -C "$REPO_DIR" add .
git -C "$REPO_DIR" commit -q -m "Initial commit: core + service + test"

# Add a fixup commit so distill-failures has a real git history episode to inspect
printf '\n# note: validated boundary\n' >> "$REPO_DIR/src/core.py"
git -C "$REPO_DIR" add src/core.py
git -C "$REPO_DIR" commit -q -m "fix: tighten core boundary handling"

echo "==> 1. mallet init (zero-pollution --state-dir)"
python3 "$MALLET_CLI" init --repo "$REPO_DIR" --state-dir "$STATE_DIR"

echo "==> 2. mallet meta record (3 telemetry events: 120s -> 80s -> 50s -> positive Wright's Law slope)"
python3 "$MALLET_CLI" meta record \
  --campaign-id camp-demo-1 \
  --lens efficiency \
  --wall-clock-sec 120 \
  --verify-sec 15 \
  --attempts 2 \
  --no-first-pass \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR"

python3 "$MALLET_CLI" meta record \
  --campaign-id camp-demo-2 \
  --lens efficiency \
  --wall-clock-sec 80 \
  --verify-sec 10 \
  --attempts 1 \
  --first-pass \
  --substrate-hit research \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR"

python3 "$MALLET_CLI" meta record \
  --campaign-id camp-demo-3 \
  --lens efficiency \
  --wall-clock-sec 50 \
  --verify-sec 6 \
  --attempts 1 \
  --first-pass \
  --substrate-hit oracle \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR"

META_JSON="$(python3 "$MALLET_CLI" meta measure \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR" \
  --format json)"

python3 - "$META_JSON" <<'PYEOF'
import json, sys
data = json.loads(sys.argv[1])
wl = data.get("wrights_law") or {}
slope = wl.get("slope_b")
assert slope is not None and slope > 0, f"Expected positive Wright's Law slope_b, got {wl}"
print(f"OK: Wright's Law slope_b={slope:.4f} (positive acceleration confirmed).")
PYEOF

echo "==> 3. mallet graph build, impact, and context"
python3 "$MALLET_CLI" graph build --repo "$REPO_DIR" --state-dir "$STATE_DIR"
python3 "$MALLET_CLI" graph impact --files src/core.py --repo "$REPO_DIR" --state-dir "$STATE_DIR"
python3 "$MALLET_CLI" graph context --target src/service.py --budget-lines 120 --repo "$REPO_DIR" --state-dir "$STATE_DIR"

echo "==> 4. mallet meta distill-failures"
python3 "$MALLET_CLI" meta distill-failures --repo "$REPO_DIR" --state-dir "$STATE_DIR"

echo "==> 5. mallet playbook scaffold-oracle + verify"
python3 "$MALLET_CLI" playbook scaffold-oracle \
  --id no-eval-calls \
  --title "Forbid raw eval() calls in src/" \
  --pattern '\beval\s*\(' \
  --applies-to "src/*.py" \
  --message "Replace eval() with ast.literal_eval() or explicit parsing." \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR"

python3 "$MALLET_CLI" playbook verify \
  --id no-eval-calls \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR"

echo "==> 6. mallet verify --changed --dry-run"
python3 "$MALLET_CLI" verify --changed --dry-run --repo "$REPO_DIR" --state-dir "$STATE_DIR"

echo "==> 7. mallet evolve init + record (3 candidates) + frontier + reflect + promote"
python3 "$MALLET_CLI" evolve init \
  --run-id evolve-demo \
  --target src/service.py \
  --description "Pareto harness evolution demo" \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR"

python3 "$MALLET_CLI" evolve record \
  --run-id evolve-demo \
  --candidate-id cand-base \
  --quality 0.70 \
  --efficiency 0.60 \
  --safety 0.90 \
  --hypothesis "Baseline implementation" \
  --failure-trace "timeout_spike on cold start" \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR"

python3 "$MALLET_CLI" evolve record \
  --run-id evolve-demo \
  --candidate-id cand-fast \
  --parent-id cand-base \
  --quality 0.82 \
  --efficiency 0.92 \
  --safety 0.95 \
  --hypothesis "Cache lookup table and guard boundaries" \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR"

python3 "$MALLET_CLI" evolve record \
  --run-id evolve-demo \
  --candidate-id cand-safe \
  --parent-id cand-base \
  --quality 0.94 \
  --efficiency 0.78 \
  --safety 0.99 \
  --hypothesis "Strict invariant assertions with minor overhead" \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR"

python3 "$MALLET_CLI" evolve frontier --run-id evolve-demo --repo "$REPO_DIR" --state-dir "$STATE_DIR"
python3 "$MALLET_CLI" evolve reflect --run-id evolve-demo --repo "$REPO_DIR" --state-dir "$STATE_DIR"
python3 "$MALLET_CLI" evolve promote \
  --run-id evolve-demo \
  --candidate-id cand-fast \
  --reason "Non-dominated balanced frontier winner" \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR"

echo "==> 8. mallet meta allocate (3-axis portfolio controller)"
ALLOC_JSON="$(python3 "$MALLET_CLI" meta allocate \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR" \
  --format json)"

python3 - "$ALLOC_JSON" <<'PYEOF'
import json, sys
data = json.loads(sys.argv[1])
alloc = data.get("allocation", {})
total = round(
    float(alloc.get("exploit_pct", 0.0))
    + float(alloc.get("explore_pct", 0.0))
    + float(alloc.get("compound_pct", 0.0)),
    4,
)
assert abs(total - 100.0) < 1e-3, f"Expected allocation sum == 100.0, got {total}: {alloc}"
print(
    f"OK: meta allocate -> exploit={alloc['exploit_pct']}%, explore={alloc['explore_pct']}%, "
    f"compound={alloc['compound_pct']}% (sum={total}%, recommended_axis={data.get('recommended_axis')})"
)
PYEOF

echo "==> 9. Verifying zero-pollution: target repo working tree must be clean"
DIRTY="$(git -C "$REPO_DIR" status --porcelain)"
if [ -n "$DIRTY" ]; then
  echo "ERROR: target repo was dirtied:" >&2
  echo "$DIRTY" >&2
  exit 1
fi
echo "OK: target repo git status is completely clean."
