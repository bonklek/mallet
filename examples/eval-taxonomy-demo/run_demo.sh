#!/usr/bin/env bash
set -euo pipefail

export PYTHONDONTWRITEBYTECODE=1

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
MALLET_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
MALLET_CLI="$MALLET_ROOT/tools/mallet.py"

TMP_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/mallet-eval-taxonomy.XXXXXX")"
trap 'rm -rf "$TMP_ROOT"' EXIT

REPO_DIR="$TMP_ROOT/repo"
STATE_DIR="$TMP_ROOT/mallet-state"

mkdir -p "$REPO_DIR/data"
for i in 1 2 3 4 5 6 7 8 9 10; do
  printf 'sample-%d: unique payload %d\n' "$i" "$i" > "$REPO_DIR/data/item_${i}.txt"
done

git -C "$REPO_DIR" init -q
git -C "$REPO_DIR" config user.name "Mallet Demo"
git -C "$REPO_DIR" config user.email "demo@mallet.local"
git -C "$REPO_DIR" add .
git -C "$REPO_DIR" commit -q -m "init eval dataset"

echo "==> 1. mallet eval taxonomy (7 kinds x 7 categories)"
TAX_JSON="$(python3 "$MALLET_CLI" eval taxonomy --format json)"
python3 - "$TAX_JSON" <<'PYEOF'
import json, sys
d = json.loads(sys.argv[1])
assert len(d["kinds"]) == 7, f"Expected 7 kinds, got {len(d['kinds'])}"
assert len(d["categories"]) == 7, f"Expected 7 categories, got {len(d['categories'])}"
print("OK: eval taxonomy -> 7 kinds x 7 categories")
PYEOF

echo "==> 2. mallet eval register uncalibrated rubric-llm-judge -> validate MUST fail"
python3 "$MALLET_CLI" eval register \
  --eval-id judge-uncalibrated \
  --kind rubric-llm-judge \
  --category reasoning-planning \
  --primary-metric rubric_score \
  --repo "$REPO_DIR" --state-dir "$STATE_DIR" --format json > /dev/null

if python3 "$MALLET_CLI" eval validate --repo "$REPO_DIR" --state-dir "$STATE_DIR" --format json > /dev/null; then
  echo "ERROR: uncalibrated rubric-llm-judge unexpectedly passed validate!" >&2
  exit 1
fi
echo "OK: uncalibrated rubric-llm-judge rejected by eval validate (exit 1)"

echo "==> 3. Re-register calibrated judge + deterministic-code suite -> validate MUST pass"
python3 "$MALLET_CLI" eval register \
  --eval-id judge-uncalibrated \
  --kind rubric-llm-judge \
  --category reasoning-planning \
  --primary-metric rubric_score \
  --lock-id lock-judge-v1 \
  --judge-model gemini-2.5-pro \
  --calibration-min-kappa 0.8 \
  --repo "$REPO_DIR" --state-dir "$STATE_DIR" --format json > /dev/null

python3 "$MALLET_CLI" eval register \
  --eval-id unit-core \
  --kind deterministic-code \
  --category correctness \
  --primary-metric pass_rate \
  --command "python3 -m unittest" \
  --repo "$REPO_DIR" --state-dir "$STATE_DIR" --format json > /dev/null

VAL_JSON="$(python3 "$MALLET_CLI" eval validate --repo "$REPO_DIR" --state-dir "$STATE_DIR" --format json)"
python3 - "$VAL_JSON" <<'PYEOF'
import json, sys
d = json.loads(sys.argv[1])
assert d["ok"] is True and d["passed"] == 2 and d["failed"] == 0, f"Unexpected validate: {d}"
print("OK: eval validate -> 2/2 passed")
PYEOF

echo "==> 4. mallet eval matrix (JSON + Markdown)"
MAT_JSON="$(python3 "$MALLET_CLI" eval matrix --repo "$REPO_DIR" --state-dir "$STATE_DIR" --format json)"
python3 - "$MAT_JSON" <<'PYEOF'
import json, sys
d = json.loads(sys.argv[1])
assert "correctness" in d["covered_categories"] and "reasoning-planning" in d["covered_categories"], d
assert len(d["missing_categories"]) == 5, d
print(f"OK: eval matrix -> covered={len(d['covered_categories'])}, missing={len(d['missing_categories'])}")
PYEOF
python3 "$MALLET_CLI" eval matrix --repo "$REPO_DIR" --state-dir "$STATE_DIR" --format markdown > /dev/null

echo "==> 5. mallet eval split & check-splits (deterministic 60/20/20, zero leakage)"
python3 "$MALLET_CLI" eval split \
  --split-id demo-split \
  --inputs "data/*.txt" \
  --seed 42 \
  --ratios 60,20,20 \
  --repo "$REPO_DIR" --state-dir "$STATE_DIR" --format json > /dev/null

CHK_JSON="$(python3 "$MALLET_CLI" eval check-splits --split-id demo-split --repo "$REPO_DIR" --state-dir "$STATE_DIR" --format json)"
python3 - "$CHK_JSON" <<'PYEOF'
import json, sys
d = json.loads(sys.argv[1])
assert d["ok"] is True, f"Split check failed: {d}"
assert not d["exact_overlaps"] and not d["near_duplicate_leaks"], d
print(f"OK: eval check-splits -> ok=True, counts={d['counts']}")
PYEOF

echo "==> 6. Verify target repo working tree is clean"
DIRTY="$(git -C "$REPO_DIR" status --porcelain)"
if [ -n "$DIRTY" ]; then
  echo "ERROR: target repo was dirtied: $DIRTY" >&2
  exit 1
fi
echo "OK: eval-taxonomy-demo completed cleanly."
