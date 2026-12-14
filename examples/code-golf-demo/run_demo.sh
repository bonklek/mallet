#!/usr/bin/env bash
set -euo pipefail

export PYTHONDONTWRITEBYTECODE=1

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
MALLET_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
MALLET_CLI="$MALLET_ROOT/tools/mallet.py"

TMP_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/mallet-golf.XXXXXX")"
trap 'rm -rf "$TMP_ROOT"' EXIT

echo "==> Part A: Readable Python solution -> AST minify + scope-aware --mangle + test oracle"
SRC_A="$TMP_ROOT/solve.py"
MIN_A="$TMP_ROOT/solve_min.py"
TEST_A="$TMP_ROOT/test_solve.py"

cat <<'PYEOF' > "$SRC_A"
"""Compute total seconds across a list of day counts."""

from __future__ import annotations


def solve(day_counts: list[int]) -> int:
    """Return sum of seconds for all given day counts."""
    # Constant expression foldable by AST optimizer
    seconds_per_day: int = 60 * 60 * 24
    accumulated_total: int = 0
    for single_day_count in day_counts:
        # Multiply each count by seconds per day
        converted_seconds: int = single_day_count * seconds_per_day
        accumulated_total = accumulated_total + converted_seconds
    return accumulated_total


if __name__ == "__main__":
    print(solve([1, 2, 3]))
PYEOF

cat <<'PYEOF' > "$TEST_A"
import runpy
import sys

ns = runpy.run_path(sys.argv[1])
fn = ns["solve"]
assert fn([0]) == 0
assert fn([1]) == 86400
assert fn([1, 2, 3]) == 518400
assert fn([7, 3]) == 864000
print("OK: solve() passed all assertions")
PYEOF

SCORE_JSON="$(python3 "$MALLET_CLI" golf score "$SRC_A" --format json)"
python3 - "$SCORE_JSON" <<'PYEOF'
import json, sys
data = json.loads(sys.argv[1])
b = data.get("bytes", data.get("utf8_bytes", 0))
assert b > 200, f"Expected baseline > 200 bytes, got {data}"
print(f"OK: baseline mallet golf score -> {b} bytes")
PYEOF

MIN_A_JSON="$(python3 "$MALLET_CLI" golf minify "$SRC_A" \
  --mangle \
  --output "$MIN_A" \
  --test-cmd "python3 $TEST_A $MIN_A" \
  --format json)"

python3 - "$MIN_A_JSON" <<'PYEOF'
import json, sys
data = json.loads(sys.argv[1])
assert data.get("ok") is True, f"Expected ok=True from minify, got {data}"
saved = data.get("saved_bytes", 0)
assert saved > 0, f"Expected saved_bytes > 0, got {data}"
orig_b = data.get("original_bytes")
min_b = data.get("minified_bytes")
assert isinstance(orig_b, int) and isinstance(min_b, int) and min_b < orig_b, f"Unexpected byte counts: {data}"
print(f"OK: Part A minify --mangle -> {orig_b}B -> {min_b}B (saved_bytes={saved})")
PYEOF

CMP_JSON="$(python3 "$MALLET_CLI" golf compare --baseline "$SRC_A" --candidate "$MIN_A" --format json)"
python3 - "$CMP_JSON" <<'PYEOF'
import json, sys
data = json.loads(sys.argv[1])
saved = data.get("saved_bytes", 0)
assert saved > 0, f"Expected saved_bytes > 0 in compare, got {data}"
print(f"OK: mallet golf compare -> saved_bytes={saved}")
PYEOF

echo "==> Part B: Repetitive lookup-table script (>300 bytes) -> --try-zlib raw DEFLATE wrapper"
SRC_B="$TMP_ROOT/table.py"
MIN_B="$TMP_ROOT/table_min.py"
TEST_B="$TMP_ROOT/test_table.py"

cat <<'PYEOF' > "$SRC_B"
TABLE = [
    "alpha-bravo-charlie-delta-echo-01",
    "alpha-bravo-charlie-delta-echo-02",
    "alpha-bravo-charlie-delta-echo-03",
    "alpha-bravo-charlie-delta-echo-04",
    "alpha-bravo-charlie-delta-echo-05",
    "alpha-bravo-charlie-delta-echo-06",
    "alpha-bravo-charlie-delta-echo-07",
    "alpha-bravo-charlie-delta-echo-08",
    "alpha-bravo-charlie-delta-echo-09",
    "alpha-bravo-charlie-delta-echo-10",
    "alpha-bravo-charlie-delta-echo-11",
    "alpha-bravo-charlie-delta-echo-12",
]
print(len(TABLE), TABLE[0], TABLE[-1])
PYEOF

cat <<'PYEOF' > "$TEST_B"
import subprocess
import sys

out = subprocess.check_output([sys.executable, sys.argv[1]], text=True).strip()
expected = "12 alpha-bravo-charlie-delta-echo-01 alpha-bravo-charlie-delta-echo-12"
assert out == expected, f"Expected {expected!r}, got {out!r}"
print("OK: compressed lookup-table script passed oracle")
PYEOF

MIN_B_JSON="$(python3 "$MALLET_CLI" golf minify "$SRC_B" \
  --try-zlib \
  --output "$MIN_B" \
  --test-cmd "python3 $TEST_B $MIN_B" \
  --format json)"

python3 - "$MIN_B_JSON" <<'PYEOF'
import json, sys
data = json.loads(sys.argv[1])
assert data.get("ok") is True, f"Expected ok=True from --try-zlib, got {data}"
assert data.get("strategy") == "zlib_raw_deflate", f"Expected strategy=='zlib_raw_deflate', got {data}"
assert data.get("saved_bytes", 0) > 0, f"Expected zlib wrapper to beat raw bytes, got {data}"
orig_b = data.get("original_bytes")
min_b = data.get("minified_bytes")
assert isinstance(orig_b, int) and isinstance(min_b, int) and min_b < orig_b, f"Unexpected byte counts: {data}"
print(
    f"OK: Part B --try-zlib -> strategy={data['strategy']}, "
    f"{orig_b}B -> {min_b}B (saved {data['saved_bytes']}B)"
)
PYEOF

echo "==> Part C: mallet golf idioms --lang python --format json"
IDIOMS_JSON="$(python3 "$MALLET_CLI" golf idioms --lang python --format json)"
python3 - "$IDIOMS_JSON" <<'PYEOF'
import json, sys
data = json.loads(sys.argv[1])
raw_idioms = data.get("idioms", {})
idioms = raw_idioms.get("python", []) if isinstance(raw_idioms, dict) else raw_idioms
assert len(idioms) >= 3, f"Expected >= 3 Python golf idioms, got {data}"
print(f"OK: Part C mallet golf idioms -> {len(idioms)} Python idiom(s) returned")
PYEOF

echo "OK: code-golf-demo completed cleanly."
