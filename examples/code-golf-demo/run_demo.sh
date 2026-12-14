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

echo "==> Part D: mallet golf breakdown (structural byte budget & recommended lever)"
BREAKDOWN_JSON="$(python3 "$MALLET_CLI" golf breakdown "$SRC_A" --format json)"
python3 - "$BREAKDOWN_JSON" <<'PYEOF'
import json, sys
data = json.loads(sys.argv[1])
buckets = data.get("buckets")
lever = data.get("recommended_lever")
assert isinstance(buckets, dict) and len(buckets) >= 1, f"Expected non-empty buckets, got {data}"
assert isinstance(lever, str) and lever.strip(), f"Expected non-empty recommended_lever, got {data}"
print(f"OK: Part D mallet golf breakdown -> {len(buckets)} bucket(s), recommended_lever={lever!r}")
PYEOF

echo "==> Part E: mallet golf minify --structural --optimize-for-zlib --try-zlib"
SRC_E="$TMP_ROOT/struct_opt.py"
MIN_E="$TMP_ROOT/struct_opt_min.py"
TEST_E="$TMP_ROOT/test_struct_opt.py"

cat <<'PYEOF' > "$SRC_E"
def transform_grid_values(grid_rows):
    output_rows = []
    for row_index in range(len(grid_rows)):
        current_row = grid_rows[row_index]
        doubled_row = []
        for col_index in range(len(current_row)):
            cell_value = current_row[col_index]
            if cell_value > 0:
                doubled_row.append(cell_value * 2 + 1)
            else:
                doubled_row.append(0)
        output_rows.append(doubled_row)
    return output_rows


if __name__ == "__main__":
    print(transform_grid_values([[1, 0, 2], [3, -1, 4]]))
PYEOF

cat <<'PYEOF' > "$TEST_E"
import subprocess
import sys

out = subprocess.check_output([sys.executable, sys.argv[1]], text=True).strip()
expected = "[[3, 0, 5], [7, 0, 9]]"
assert out == expected, f"Expected {expected!r}, got {out!r}"
print("OK: Part E structural+zlib minified script passed oracle")
PYEOF

MIN_E_JSON="$(python3 "$MALLET_CLI" golf minify "$SRC_E" \
  --structural \
  --optimize-for-zlib \
  --try-zlib \
  --output "$MIN_E" \
  --test-cmd "python3 $TEST_E $MIN_E" \
  --format json)"

python3 - "$MIN_E_JSON" <<'PYEOF'
import json, sys
data = json.loads(sys.argv[1])
assert data.get("ok") is True, f"Expected ok=True from Part E minify, got {data}"
assert data.get("saved_bytes", 0) > 0, f"Expected saved_bytes > 0 in Part E, got {data}"
print(
    f"OK: Part E --structural --optimize-for-zlib --try-zlib -> "
    f"strategy={data.get('strategy')}, {data.get('original_bytes')}B -> {data.get('minified_bytes')}B "
    f"(saved {data['saved_bytes']}B)"
)
PYEOF

echo "==> Part F: mallet golf archive add|list|search (isolated --state-dir, zero home-path leaks)"
GOLF_STATE="$TMP_ROOT/golf-state"
mkdir -p "$GOLF_STATE"

ADD_JSON="$(python3 "$MALLET_CLI" golf archive add \
  --task-id demo-grid-01 \
  --file "$MIN_A" \
  --language python \
  --tags grid,transform \
  --idioms comprehension \
  --strategy ast-mangle \
  --repo "$TMP_ROOT" \
  --state-dir "$GOLF_STATE" \
  --format json)"

python3 - "$ADD_JSON" "$GOLF_STATE" <<'PYEOF'
import json, os, sys
from pathlib import Path
data = json.loads(sys.argv[1])
state_dir = Path(sys.argv[2])
home = os.path.expanduser("~")
for p in state_dir.rglob("*.json*"):
    raw = p.read_text(encoding="utf-8")
    assert home not in raw, f"Home path leaked into archive file {p}"
print(f"OK: Part F archive add -> task_id={data.get('task_id', 'demo-grid-01')}, zero home-path leaks")
PYEOF

LIST_JSON="$(python3 "$MALLET_CLI" golf archive list --repo "$TMP_ROOT" --state-dir "$GOLF_STATE" --format json)"
SEARCH_JSON="$(python3 "$MALLET_CLI" golf archive search --query grid --language python --repo "$TMP_ROOT" --state-dir "$GOLF_STATE" --format json)"

python3 - "$LIST_JSON" "$SEARCH_JSON" <<'PYEOF'
import json, sys
listed = json.loads(sys.argv[1])
searched = json.loads(sys.argv[2])
list_entries = listed.get("entries", listed.get("items", []))
search_entries = searched.get("entries", searched.get("matches", searched.get("results", [])))
assert len(list_entries) >= 1, f"Expected >= 1 archived entry in list, got {listed}"
assert len(search_entries) >= 1, f"Expected >= 1 search hit for 'grid', got {searched}"
print(f"OK: Part F archive list ({len(list_entries)}) & search ({len(search_entries)} hit(s))")
PYEOF

echo "OK: code-golf-demo completed cleanly."
