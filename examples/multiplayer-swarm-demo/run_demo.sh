#!/usr/bin/env bash
set -euo pipefail

export PYTHONDONTWRITEBYTECODE=1

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
MALLET_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
MALLET_CLI="$MALLET_ROOT/tools/mallet.py"

TMP_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/mallet-multiplayer-demo.XXXXXX")"
trap 'rm -rf "$TMP_ROOT"' EXIT

REPO_DIR="$TMP_ROOT/repo"
STATE_DIR="$TMP_ROOT/mallet-state"
PRS_JSON="$TMP_ROOT/open_prs.json"

echo "==> Creating isolated demo repo in $REPO_DIR"
mkdir -p "$REPO_DIR/src"
cat <<'PYEOF' > "$REPO_DIR/src/auth.py"
"""Stub auth module for multiplayer swarm demo."""

def verify_token(token: str) -> bool:
    return bool(token)
PYEOF

cat <<'PYEOF' > "$REPO_DIR/src/cache.py"
"""Stub cache module for multiplayer swarm demo."""

def evict_oldest(entries: dict) -> None:
    if entries:
        entries.pop(next(iter(entries)))
PYEOF

git -C "$REPO_DIR" init -q
git -C "$REPO_DIR" config user.name "Mallet Demo"
git -C "$REPO_DIR" config user.email "demo@mallet.local"
git -C "$REPO_DIR" add .
git -C "$REPO_DIR" commit -q -m "Initial commit: auth and cache modules"

echo "==> 1. mallet init (zero-pollution --state-dir shared by worker-alpha & worker-beta)"
python3 "$MALLET_CLI" init --repo "$REPO_DIR" --state-dir "$STATE_DIR"

echo "==> 2. Creating two deterministic issues via mallet issue create"
ISSUE_P0_JSON="$(python3 "$MALLET_CLI" issue create \
  --lens bug-audit \
  --priority P0 \
  --title "Reject expired auth tokens in verify_token" \
  --scope src/auth.py \
  --evidence "verify_token returns True for any non-empty string without expiry check" \
  --acceptance "Expired tokens return False with unit test coverage" \
  --verify-cmd "python3 -m unittest" \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR" \
  --format json)"
ISSUE_P0_PATH="$(python3 -c 'import json, sys; print(json.loads(sys.argv[1])["path"])' "$ISSUE_P0_JSON")"
echo "Created P0 issue: $ISSUE_P0_PATH"

ISSUE_P1_JSON="$(python3 "$MALLET_CLI" issue create \
  --lens efficiency \
  --priority P1 \
  --title "Avoid O(n) eviction scan in cache module" \
  --scope src/cache.py \
  --evidence "Linear scan over dict keys on every eviction call" \
  --acceptance "O(1) LRU eviction with benchmark verification" \
  --verify-cmd "python3 -m unittest" \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR" \
  --format json)"
ISSUE_P1_PATH="$(python3 -c 'import json, sys; print(json.loads(sys.argv[1])["path"])' "$ISSUE_P1_JSON")"
echo "Created P1 issue: $ISSUE_P1_PATH"

echo "==> 3. Inspecting prioritized queue via mallet issue list"
python3 "$MALLET_CLI" issue list --repo "$REPO_DIR" --state-dir "$STATE_DIR"

echo "==> 4. Verifying mallet next --mode hybrid routes to claim_issue"
NEXT_JSON="$(python3 "$MALLET_CLI" next --lens bug-audit --mode hybrid --repo "$REPO_DIR" --state-dir "$STATE_DIR" --format json)"
python3 - "$NEXT_JSON" <<'PYEOF'
import json, sys
data = json.loads(sys.argv[1])
assert data["action"] == "claim_issue", f"Expected claim_issue, got {data['action']!r}"
print(f"OK: mallet next routed to action={data['action']!r} (reason={data['reason']})")
PYEOF

echo "==> 5. Checking initial open issue budget (expect 2 open issues)"
BUDGET_BEFORE="$(python3 "$MALLET_CLI" issue budget-check --repo "$REPO_DIR" --state-dir "$STATE_DIR" --format json)"
python3 - "$BUDGET_BEFORE" <<'PYEOF'
import json, sys
data = json.loads(sys.argv[1])
assert data["open_count"] == 2, f"Expected 2 open issues, got {data['open_count']}"
print(f"OK: budget-check before release -> open_count={data['open_count']}/{data['max_open']} (ok={data['ok']})")
PYEOF

echo "==> 6. worker-alpha claims P0 issue (src/auth.py)"
python3 "$MALLET_CLI" issue claim "$ISSUE_P0_PATH" \
  --worker worker-alpha \
  --lease-minutes 30 \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR"

echo "==> 7. worker-beta attempts to claim the same P0 issue (must fail with LEASE_HELD)"
set +e
COLLISION_OUT="$(python3 "$MALLET_CLI" issue claim "$ISSUE_P0_PATH" \
  --worker worker-beta \
  --lease-minutes 30 \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR" \
  --format json 2>&1)"
COLLISION_RC=$?
set -e
if [ "$COLLISION_RC" -eq 0 ]; then
  echo "ERROR: expected LEASE_HELD failure for worker-beta, got exit 0!" >&2
  exit 1
fi
python3 - "$COLLISION_OUT" <<'PYEOF'
import json, sys
data = json.loads(sys.argv[1])
assert data["status"] == "LEASE_HELD", f"Expected LEASE_HELD, got {data}"
print(f"OK: worker-beta rejected with status={data['status']!r} (held by {data.get('claim', {}).get('claimed_by')})")
PYEOF

echo "==> 8. worker-beta attempts to claim P1 issue while an open PR touches src/cache.py (must fail with OPEN_PR_COLLISION)"
cat <<'JSONEOF' > "$PRS_JSON"
[
  {
    "number": 42,
    "title": "WIP: optimize cache eviction",
    "headRefName": "perf/cache-lru",
    "url": "https://example.org/org/repo/pull/42",
    "files": [
      {"path": "src/cache.py"}
    ]
  }
]
JSONEOF

set +e
PR_COLLISION_OUT="$(python3 "$MALLET_CLI" issue claim "$ISSUE_P1_PATH" \
  --worker worker-beta \
  --prs-json "$PRS_JSON" \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR" \
  --format json 2>&1)"
PR_COLLISION_RC=$?
set -e
if [ "$PR_COLLISION_RC" -eq 0 ]; then
  echo "ERROR: expected OPEN_PR_COLLISION failure for worker-beta, got exit 0!" >&2
  exit 1
fi
python3 - "$PR_COLLISION_OUT" <<'PYEOF'
import json, sys
data = json.loads(sys.argv[1])
assert data["status"] == "OPEN_PR_COLLISION", f"Expected OPEN_PR_COLLISION, got {data}"
print(f"OK: worker-beta rejected with status={data['status']!r} (PR #{data['pr_collisions'][0]['number']} overlaps {data['pr_collisions'][0]['overlapping_files']})")
PYEOF

echo "==> 9. worker-alpha releases P0 issue with --pr-url"
python3 "$MALLET_CLI" issue release "$ISSUE_P0_PATH" \
  --worker worker-alpha \
  --pr-url "https://example.org/org/repo/pull/101" \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR"

echo "==> 10. Verifying mallet issue budget-check decremented open count (2 -> 1)"
BUDGET_AFTER="$(python3 "$MALLET_CLI" issue budget-check --repo "$REPO_DIR" --state-dir "$STATE_DIR" --format json)"
python3 - "$BUDGET_AFTER" <<'PYEOF'
import json, sys
data = json.loads(sys.argv[1])
assert data["open_count"] == 1, f"Expected 1 open issue after release with pr_url, got {data['open_count']}"
print(f"OK: budget-check after release -> open_count={data['open_count']}/{data['max_open']} (ok={data['ok']})")
PYEOF

echo "==> 11. Final queue state via mallet issue list"
python3 "$MALLET_CLI" issue list --repo "$REPO_DIR" --state-dir "$STATE_DIR"

echo "==> Verifying zero-pollution: target repo working tree must be clean"
DIRTY="$(git -C "$REPO_DIR" status --porcelain)"
if [ -n "$DIRTY" ]; then
  echo "ERROR: target repo was dirtied:" >&2
  echo "$DIRTY" >&2
  exit 1
fi
echo "OK: target repo git status is completely clean."
