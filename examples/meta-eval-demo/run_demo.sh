#!/usr/bin/env bash
set -euo pipefail

export PYTHONDONTWRITEBYTECODE=1

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
MALLET_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
MALLET_CLI="$MALLET_ROOT/tools/mallet.py"

TMP_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/mallet-meta-eval.XXXXXX")"
trap 'rm -rf "$TMP_ROOT"' EXIT

REPO_DIR="$TMP_ROOT/repo"
STATE_DIR="$TMP_ROOT/state"
mkdir -p "$REPO_DIR/data" "$STATE_DIR"

echo "==> 1. mallet eval split + check-splits --lock-test (zero-leakage held-out lock)"
for i in $(seq -w 1 10); do
  printf "sample %s content\n" "$i" > "$REPO_DIR/data/case_${i}.txt"
done
git -C "$REPO_DIR" init -q
git -C "$REPO_DIR" config user.name "Mallet Demo"
git -C "$REPO_DIR" config user.email "demo@mallet.local"
git -C "$REPO_DIR" add .
git -C "$REPO_DIR" commit -q -m "Initial dataset"

SPLIT_JSON="$(python3 "$MALLET_CLI" eval split \
  --split-id meta-demo-s1 \
  --inputs "data/*.txt" \
  --seed 42 \
  --ratios 60,20,20 \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR" \
  --format json)"

python3 - "$SPLIT_JSON" <<'PYEOF'
import json, sys
data = json.loads(sys.argv[1])
assert data.get("split_id") == "meta-demo-s1", f"Unexpected split output: {data}"
counts = data.get("counts", {})
assert sum(counts.values()) == 10, f"Expected 10 total items across splits, got {counts}"
print(f"OK: eval split -> counts={counts}")
PYEOF

CHK_JSON="$(python3 "$MALLET_CLI" eval check-splits \
  --split-id meta-demo-s1 \
  --lock-test \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR" \
  --format json)"

python3 - "$CHK_JSON" <<'PYEOF'
import json, sys
data = json.loads(sys.argv[1])
assert data.get("ok") is True, f"Expected check-splits ok=True, got {data}"
print(f"OK: eval check-splits --lock-test -> ok={data['ok']}, overlap={data.get('overlap_count', 0)}")
PYEOF

echo "==> 2. mallet eval blind-pack + blind-lint + blind-score (50/50 indistinguishable) + goodhart-check"
GOLD_DIR="$TMP_ROOT/gold"
CAND_DIR="$TMP_ROOT/candidates"
PACK_DIR="$TMP_ROOT/blind-pack"
mkdir -p "$GOLD_DIR" "$CAND_DIR"

for i in $(seq -w 1 20); do
  printf "Concise reference solution for case %s.\n" "$i" > "$GOLD_DIR/item_${i}.txt"
  printf "Concise candidate solution for case %s.\n" "$i" > "$CAND_DIR/item_${i}.txt"
done

PACK_JSON="$(python3 "$MALLET_CLI" eval blind-pack \
  --gold "$GOLD_DIR" \
  --candidates "$CAND_DIR" \
  --output "$PACK_DIR" \
  --seed 7 \
  --pack-id meta-blind-1 \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR" \
  --format json)"

python3 - "$PACK_JSON" <<'PYEOF'
import json, sys
data = json.loads(sys.argv[1])
assert data.get("pair_count") == 20 and data.get("key_sealed") is True, f"Unexpected blind-pack: {data}"
print(f"OK: eval blind-pack -> {data['pair_count']} pairs sealed under state_dir")
PYEOF

LINT_JSON="$(python3 "$MALLET_CLI" eval blind-lint --pack "$PACK_DIR" --forbidden-term openai --format json)"
python3 - "$LINT_JSON" <<'PYEOF'
import json, sys
data = json.loads(sys.argv[1])
assert data.get("ok") is True, f"Expected clean blind-lint, got {data}"
print(f"OK: eval blind-lint -> ok=True ({data.get('checked_items')} items clean)")
PYEOF

# Build 50/50 reviewer guesses (10 correct, 10 wrong) using sealed key for deterministic demo
GUESSES_FILE="$TMP_ROOT/guesses.json"
python3 - "$STATE_DIR/evals/blind-keys/meta-blind-1.json" "$GUESSES_FILE" <<'PYEOF'
import json, sys
key = json.loads(open(sys.argv[1], encoding="utf-8").read())
pairs = key["pairs"]
guesses = []
for idx, p in enumerate(pairs):
    gold_slot = p["gold_slot"]
    other_slot = "B" if gold_slot == "A" else "A"
    pick = gold_slot if idx % 2 == 0 else other_slot
    guesses.append({"pair_id": p["pair_id"], "guessed_gold": pick})
open(sys.argv[2], "w", encoding="utf-8").write(json.dumps(guesses, indent=2))
PYEOF

BLIND_RES_FILE="$TMP_ROOT/blind_result.json"
python3 "$MALLET_CLI" eval blind-score \
  --pack-id meta-blind-1 \
  --guesses "$GUESSES_FILE" \
  --pack "$PACK_DIR" \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR" \
  --format json > "$BLIND_RES_FILE"

python3 - "$BLIND_RES_FILE" <<'PYEOF'
import json, sys
data = json.loads(open(sys.argv[1], encoding="utf-8").read())
assert data.get("accuracy") == 0.5, f"Expected 50% blind accuracy, got {data}"
assert data.get("classification") == "indistinguishable", f"Expected classification=='indistinguishable', got {data}"
print(f"OK: eval blind-score -> accuracy={data['accuracy']}, classification={data['classification']} (p={data.get('p_value')})")
PYEOF

AUTO_SCORES_FILE="$TMP_ROOT/auto_scores.json"
cat <<'JSONEOF' > "$AUTO_SCORES_FILE"
{"pass_rate": 0.92, "n": 20}
JSONEOF

GH_JSON="$(python3 "$MALLET_CLI" eval goodhart-check \
  --auto-scores "$AUTO_SCORES_FILE" \
  --blind-result "$BLIND_RES_FILE" \
  --format json)"

python3 - "$GH_JSON" <<'PYEOF'
import json, sys
data = json.loads(sys.argv[1])
assert data.get("goodhart_gap") is False and data.get("status") == "ALIGNED", f"Expected ALIGNED (no Goodhart gap): {data}"
print(f"OK: eval goodhart-check -> status={data['status']}, goodhart_gap={data['goodhart_gap']}")
PYEOF

echo "==> 3. mallet eval meta-test (rubber-stamp oracle FAILS; discriminating oracle PASSES kappa>=0.8)"
CONTROLS_FILE="$TMP_ROOT/controls.jsonl"
python3 - "$CONTROLS_FILE" <<'PYEOF'
import json, sys
rows = (
    [{"id": f"pos-{i}", "expected": True, "input": f"GOOD sample {i}"} for i in range(5)]
    + [{"id": f"neg-{i}", "expected": False, "input": f"BAD sample {i}"} for i in range(5)]
)
open(sys.argv[1], "w", encoding="utf-8").write("\n".join(json.dumps(r) for r in rows) + "\n")
PYEOF

# 3a. Rubber-stamp always-pass oracle must FAIL with META_EVAL_FAILED
set +e
RUBBER_JSON="$(python3 "$MALLET_CLI" eval meta-test \
  --eval-cmd "python3 -c 'import sys; sys.exit(0)'" \
  --controls "$CONTROLS_FILE" \
  --min-kappa 0.8 \
  --repo "$REPO_DIR" \
  --format json)"
RUBBER_RC=$?
set -e

python3 - "$RUBBER_JSON" "$RUBBER_RC" <<'PYEOF'
import json, sys
data = json.loads(sys.argv[1])
rc = int(sys.argv[2])
assert rc != 0 and data.get("ok") is False, f"Rubber-stamp oracle must fail: rc={rc}, data={data}"
assert data.get("status") == "META_EVAL_FAILED", f"Expected META_EVAL_FAILED, got {data}"
print(f"OK: rubber-stamp oracle rejected -> status={data['status']}, tnr={data['tnr']}, kappa={data['kappa']}")
PYEOF

# 3b. Discriminating oracle must PASS with kappa >= 0.8
STRONG_JSON="$(python3 "$MALLET_CLI" eval meta-test \
  --eval-cmd 'python3 -c "import json,sys; d=json.load(sys.stdin); sys.exit(0 if \"GOOD\" in d[\"input\"] else 1)"' \
  --controls "$CONTROLS_FILE" \
  --min-kappa 0.8 \
  --repo "$REPO_DIR" \
  --format json)"

python3 - "$STRONG_JSON" <<'PYEOF'
import json, sys
data = json.loads(sys.argv[1])
assert data.get("ok") is True and data.get("kappa", 0.0) >= 0.8, f"Expected discriminating oracle PASS kappa>=0.8: {data}"
print(f"OK: discriminating oracle passed -> status={data['status']}, tpr={data['tpr']}, tnr={data['tnr']}, kappa={data['kappa']}")
PYEOF

echo "==> 4. mallet eval bias-check (--swap & --invariance) + mallet eval calibrate (Rogan-Gladen)"
AB_FILE="$TMP_ROOT/ab.json"
BA_FILE="$TMP_ROOT/ba.json"
cat <<'JSONEOF' > "$AB_FILE"
[
  {"pair_id": "p1", "winner": "A"},
  {"pair_id": "p2", "winner": "B"},
  {"pair_id": "p3", "winner": "tie"},
  {"pair_id": "p4", "winner": "A"}
]
JSONEOF
cat <<'JSONEOF' > "$BA_FILE"
[
  {"pair_id": "p1", "winner": "B"},
  {"pair_id": "p2", "winner": "A"},
  {"pair_id": "p3", "winner": "tie"},
  {"pair_id": "p4", "winner": "B"}
]
JSONEOF

SWAP_JSON="$(python3 "$MALLET_CLI" eval bias-check --swap --results-ab "$AB_FILE" --results-ba "$BA_FILE" --format json)"
python3 - "$SWAP_JSON" <<'PYEOF'
import json, sys
data = json.loads(sys.argv[1])
assert data.get("ok") is True and data.get("swap_consistency") == 1.0, f"Unexpected swap bias check: {data}"
print(f"OK: eval bias-check --swap -> consistency={data['swap_consistency']}, bias={data['position_bias']}")
PYEOF

BASE_SC="$TMP_ROOT/base_scores.json"
PERT_SC="$TMP_ROOT/pert_scores.json"
cat <<'JSONEOF' > "$BASE_SC"
[{"id": "c1", "score": 0.90}, {"id": "c2", "score": 0.85}, {"id": "c3", "score": 0.40}, {"id": "c4", "score": 0.95}]
JSONEOF
cat <<'JSONEOF' > "$PERT_SC"
[{"id": "c1", "score": 0.91}, {"id": "c2", "score": 0.84}, {"id": "c3", "score": 0.41}, {"id": "c4", "score": 0.94}]
JSONEOF

INV_JSON="$(python3 "$MALLET_CLI" eval bias-check --invariance --baseline-scores "$BASE_SC" --perturbed-scores "$PERT_SC" --format json)"
python3 - "$INV_JSON" <<'PYEOF'
import json, sys
data = json.loads(sys.argv[1])
assert data.get("ok") is True, f"Unexpected invariance bias check: {data}"
drift = data.get("mean_drift", data.get("mean_abs_drift", 0.0))
print(f"OK: eval bias-check --invariance -> ok=True, mean_drift={drift}")
PYEOF

CAL_JSON="$(python3 "$MALLET_CLI" eval calibrate --raw-pass-rate 0.82 --n 200 --tpr 0.92 --tnr 0.88 --val-pos 60 --val-neg 60 --format json)"
python3 - "$CAL_JSON" <<'PYEOF'
import json, sys
data = json.loads(sys.argv[1])
cal = data.get("calibrated_pass_rate")
assert isinstance(cal, float) and 0.0 <= cal <= 1.0, f"Unexpected calibrate output: {data}"
assert "ci_low" in data and "ci_high" in data, f"Missing CI bounds in calibrate output: {data}"
print(f"OK: eval calibrate -> raw=0.82 -> calibrated={cal} (95% CI=[{data['ci_low']}, {data['ci_high']}])")
PYEOF

DIRTY="$(git -C "$REPO_DIR" status --porcelain)"
if [ -n "$DIRTY" ]; then
  echo "ERROR: target repo dirtied: $DIRTY" >&2
  exit 1
fi
echo "OK: meta-eval-demo completed cleanly (target repo git status 100% clean)."
