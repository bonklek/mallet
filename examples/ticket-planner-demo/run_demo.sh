#!/usr/bin/env bash
set -euo pipefail

export PYTHONDONTWRITEBYTECODE=1

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
MALLET_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
MALLET_CLI="$MALLET_ROOT/tools/mallet.py"

TMP_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/mallet-plan.XXXXXX")"
trap 'rm -rf "$TMP_ROOT"' EXIT

echo "==> 1. mallet plan detect across synthetic .github/, .papertiger/, and custom CLI tracker repos"

# 1a. GitHub tracker detection
GH_REPO="$TMP_ROOT/repo-github"
mkdir -p "$GH_REPO/.github/ISSUE_TEMPLATE"
GH_JSON="$(python3 "$MALLET_CLI" plan detect --repo "$GH_REPO" --state-dir "$TMP_ROOT/sd-gh" --format json)"
python3 - "$GH_JSON" <<'PYEOF'
import json, sys
data = json.loads(sys.argv[1])
detected = data.get("detected", [])
names = [d["adapter"] if isinstance(d, dict) else str(d) for d in detected]
assert "github" in names, f"Expected github in detected trackers, got {data}"
print(f"OK: .github/ repo detected trackers={names}, recommended={data.get('recommended')}")
PYEOF

# 1b. PaperTiger tracker detection
PT_REPO="$TMP_ROOT/repo-papertiger"
mkdir -p "$PT_REPO/.papertiger"
PT_JSON="$(python3 "$MALLET_CLI" plan detect --repo "$PT_REPO" --state-dir "$TMP_ROOT/sd-pt" --format json)"
python3 - "$PT_JSON" <<'PYEOF'
import json, sys
data = json.loads(sys.argv[1])
detected = data.get("detected", [])
names = [d["adapter"] if isinstance(d, dict) else str(d) for d in detected]
assert "papertiger" in names, f"Expected papertiger in detected trackers, got {data}"
print(f"OK: .papertiger/ repo detected trackers={names}, recommended={data.get('recommended')}")
PYEOF

# 1c. Custom CLI tracker config detection
CUST_REPO="$TMP_ROOT/repo-custom"
CUST_STATE="$TMP_ROOT/sd-custom"
mkdir -p "$CUST_REPO" "$CUST_STATE"
cat <<'JSONEOF' > "$CUST_STATE/config.json"
{
  "version": 1,
  "tracker": {
    "adapter": "custom",
    "create_cmd": "echo created-custom-ticket"
  }
}
JSONEOF
CUST_JSON="$(python3 "$MALLET_CLI" plan detect --repo "$CUST_REPO" --state-dir "$CUST_STATE" --format json)"
python3 - "$CUST_JSON" <<'PYEOF'
import json, sys
data = json.loads(sys.argv[1])
rec = data.get("recommended")
cfg = data.get("configured")
assert rec == "custom" or cfg == "custom", f"Expected custom tracker recommendation, got {data}"
print(f"OK: custom config detected configured={cfg}, recommended={rec}")
PYEOF

echo "==> 2. Scaffolding clean git repo for pure-planning ticket generation"
REPO_DIR="$TMP_ROOT/target-repo"
STATE_DIR="$TMP_ROOT/mallet-state"
mkdir -p "$REPO_DIR/src"
cat <<'PYEOF' > "$REPO_DIR/src/billing.py"
"""Sample billing module."""

from __future__ import annotations


def compute_total(items: list[float], discount_pct: float = 0.0) -> float:
    subtotal = sum(items)
    return subtotal * (1.0 - discount_pct / 100.0)
PYEOF
cat <<'PYEOF' > "$REPO_DIR/src/worker.py"
"""Sample worker module."""

from __future__ import annotations


def run_batch(jobs: list[dict]) -> int:
    return len(jobs)
PYEOF
cat <<'MDEOF' > "$REPO_DIR/README.md"
# Sample Target Repo

Minimal repository used to demonstrate Mallet pure-planning ticket mode.
MDEOF

git -C "$REPO_DIR" init -q
git -C "$REPO_DIR" config user.name "Mallet Demo"
git -C "$REPO_DIR" config user.email "demo@mallet.local"
git -C "$REPO_DIR" add .
git -C "$REPO_DIR" commit -q -m "Initial commit: billing and worker modules"

python3 "$MALLET_CLI" init --repo "$REPO_DIR" --state-dir "$STATE_DIR" > /dev/null

echo "==> 3. mallet plan generate --tracker local-json --max-tickets 3 (zero-pollution --state-dir)"
GEN_JSON="$(python3 "$MALLET_CLI" plan generate \
  --tracker local-json \
  --max-tickets 3 \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR" \
  --format json)"

PLAN_ID="$(python3 - "$GEN_JSON" <<'PYEOF'
import json, sys
data = json.loads(sys.argv[1])
assert data.get("execution_mode") == "plan_only", f"Expected plan_only mode: {data}"
assert data.get("repo") == ".", f"Expected portable repo='.', got {data.get('repo')!r}"
tickets = data.get("tickets", [])
assert 1 <= len(tickets) <= 3, f"Expected 1..3 generated tickets, got {len(tickets)}: {data}"
print(data["plan_id"])
PYEOF
)"
echo "OK: generated pure-planning ticket plan_id=$PLAN_ID"

echo "==> 4. mallet plan publish --dry-run (must write ZERO issue files)"
DRY_JSON="$(python3 "$MALLET_CLI" plan publish \
  --plan-id "$PLAN_ID" \
  --dry-run \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR" \
  --format json)"

python3 - "$DRY_JSON" "$STATE_DIR" <<'PYEOF'
import json, sys
from pathlib import Path
data = json.loads(sys.argv[1])
state_dir = Path(sys.argv[2])
issues_dir = state_dir / "issues"
written = list(issues_dir.glob("*.json")) if issues_dir.is_dir() else []
assert len(written) == 0, f"Dry-run must not write issue files, found: {written}"
print(f"OK: dry-run wrote 0 issue files (plan_id={data.get('plan_id')})")
PYEOF

echo "==> 5. mallet plan publish --apply (writes tickets) + second --apply (idempotent)"
APPLY1_JSON="$(python3 "$MALLET_CLI" plan publish \
  --plan-id "$PLAN_ID" \
  --apply \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR" \
  --format json)"

COUNT_AFTER_FIRST="$(python3 - "$APPLY1_JSON" "$STATE_DIR" <<'PYEOF'
import json, sys
from pathlib import Path
data = json.loads(sys.argv[1])
state_dir = Path(sys.argv[2])
issues_dir = state_dir / "issues"
written = sorted(issues_dir.glob("*.json")) if issues_dir.is_dir() else []
assert len(written) >= 1, f"Expected >= 1 published ticket in {issues_dir}, got 0 (payload={data})"
print(len(written))
PYEOF
)"
echo "OK: first --apply published $COUNT_AFTER_FIRST ticket file(s)"

APPLY2_JSON="$(python3 "$MALLET_CLI" plan publish \
  --plan-id "$PLAN_ID" \
  --apply \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR" \
  --format json)"

python3 - "$APPLY2_JSON" "$STATE_DIR" "$COUNT_AFTER_FIRST" <<'PYEOF'
import json, sys
from pathlib import Path
data = json.loads(sys.argv[1])
state_dir = Path(sys.argv[2])
expected = int(sys.argv[3])
issues_dir = state_dir / "issues"
written = sorted(issues_dir.glob("*.json")) if issues_dir.is_dir() else []
assert len(written) == expected, f"Second --apply must be idempotent ({expected}), got {len(written)}"
print(f"OK: second --apply is 100% idempotent ({len(written)} ticket file(s) unchanged)")
PYEOF

echo "==> 6. Verifying zero-execution immutability: target repo working tree must be clean"
DIRTY="$(git -C "$REPO_DIR" status --porcelain)"
if [ -n "$DIRTY" ]; then
  echo "ERROR: target repo was modified during pure planning:" >&2
  echo "$DIRTY" >&2
  exit 1
fi
echo "OK: target repo git status is 100% clean (pure planning — zero code edits)."
