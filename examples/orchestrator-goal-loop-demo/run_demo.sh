#!/usr/bin/env bash
set -euo pipefail

export PYTHONDONTWRITEBYTECODE=1

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
MALLET_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
MALLET_CLI="$MALLET_ROOT/tools/mallet.py"
MALLET_MCP="$MALLET_ROOT/tools/mallet_mcp.py"

TMP_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/mallet-goal-loop-demo.XXXXXX")"
trap 'rm -rf "$TMP_ROOT"' EXIT

REPO_DIR="$TMP_ROOT/repo"
STATE_DIR="$TMP_ROOT/mallet-state"

echo "==> Scaffolding minimal repo in $REPO_DIR"
mkdir -p "$REPO_DIR/src" "$REPO_DIR/tests"
cat <<'PYEOF' > "$REPO_DIR/src/engine.py"
"""Minimal engine module for orchestrator goal-loop demo."""


def step(x: int) -> int:
    return x + 1
PYEOF

cat <<'PYEOF' > "$REPO_DIR/tests/test_engine.py"
import unittest
from src.engine import step


class EngineTests(unittest.TestCase):
    def test_step(self) -> None:
        self.assertEqual(step(1), 2)
PYEOF

git -C "$REPO_DIR" init -q
git -C "$REPO_DIR" config user.name "Mallet Demo"
git -C "$REPO_DIR" config user.email "demo@mallet.local"
git -C "$REPO_DIR" add .
git -C "$REPO_DIR" commit -q -m "Initial commit: engine + test"

echo "==> 1. mallet init (zero-pollution --state-dir)"
python3 "$MALLET_CLI" init --repo "$REPO_DIR" --state-dir "$STATE_DIR"

echo "==> 2. mallet pulse --format json (assert < 2500 chars and orchestrator_actions present)"
PULSE_1="$(python3 "$MALLET_CLI" pulse \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR" \
  --format json)"

python3 - "$PULSE_1" <<'PYEOF'
import json, sys
raw = sys.argv[1]
assert len(raw) < 2500, f"Expected compact pulse < 2500 chars, got {len(raw)}"
data = json.loads(raw)
assert isinstance(data.get("orchestrator_actions"), list), f"Missing orchestrator_actions: {data}"
print(f"OK: initial mallet pulse compact ({len(raw)} chars < 2500), actions={len(data['orchestrator_actions'])}")
PYEOF

echo "==> 3. mallet roster register 2 workers (impl-1 implementer, rev-1 verifier-reviewer)"
python3 "$MALLET_CLI" roster register \
  --worker-id impl-1 \
  --role implementer \
  --objective-area "Optimize src/engine.py" \
  --assigned-path src/engine.py \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR"

python3 "$MALLET_CLI" roster register \
  --worker-id rev-1 \
  --role verifier-reviewer \
  --objective-area "Verify tests/test_engine.py" \
  --assigned-path tests/test_engine.py \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR"

echo "==> 4. mallet roster heartbeat for impl-1 (--progress --metric-delta 0.15)"
HB_IMPL="$(python3 "$MALLET_CLI" roster heartbeat \
  --worker-id impl-1 \
  --progress \
  --metric-delta 0.15 \
  --summary "status=ok; verified win on src/engine.py" \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR" \
  --format json)"

python3 - "$HB_IMPL" <<'PYEOF'
import json, sys
data = json.loads(sys.argv[1])
worker = data.get("worker", data)
assert worker.get("cycles_without_progress") == 0, f"Expected cycles_without_progress == 0, got {data}"
assert data.get("retirement_recommended") is False, f"Expected retirement_recommended == False, got {data}"
print("OK: impl-1 heartbeat recorded (cycles_without_progress=0, retirement_recommended=False).")
PYEOF

echo "==> 5. 3 consecutive --no-progress heartbeats for rev-1 (assert hysteresis: False, False, True)"
for cycle in 1 2 3; do
  HB_REV="$(python3 "$MALLET_CLI" roster heartbeat \
    --worker-id rev-1 \
    --no-progress \
    --summary "cycle $cycle: no new defects" \
    --repo "$REPO_DIR" \
    --state-dir "$STATE_DIR" \
    --format json)"
  python3 - "$HB_REV" "$cycle" <<'PYEOF'
import json, sys
data = json.loads(sys.argv[1])
cycle = int(sys.argv[2])
expected_retire = cycle >= 3
actual_retire = data.get("retirement_recommended")
assert actual_retire is expected_retire, f"Cycle {cycle}: expected retirement_recommended={expected_retire}, got {data}"
print(f"OK: rev-1 stalled cycle {cycle}/3 -> retirement_recommended={actual_retire}")
PYEOF
done

echo "==> 6. mallet pulse --format json (assert retire_worker action appears for rev-1)"
PULSE_2="$(python3 "$MALLET_CLI" pulse \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR" \
  --format json)"

python3 - "$PULSE_2" <<'PYEOF'
import json, sys
data = json.loads(sys.argv[1])
actions = data.get("orchestrator_actions", [])
retire_hits = [
    a for a in actions
    if a.get("action") == "retire_worker" and a.get("target") == "rev-1"
]
assert retire_hits, f"Expected retire_worker action for rev-1 in {actions}"
print(f"OK: mallet pulse emitted retire_worker action for rev-1: {retire_hits[0]}")
PYEOF

echo "==> 7. mallet roster retire rev-1 & verify only impl-1 remains active"
python3 "$MALLET_CLI" roster retire \
  --worker-id rev-1 \
  --reason "Hysteresis plateau" \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR"

ACTIVE_JSON="$(python3 "$MALLET_CLI" roster list \
  --status active \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR" \
  --format json)"

python3 - "$ACTIVE_JSON" <<'PYEOF'
import json, sys
data = json.loads(sys.argv[1])
workers = data.get("workers", [])
ids = [w["worker_id"] for w in workers]
assert ids == ["impl-1"], f"Expected only ['impl-1'] active, got {ids}"
print(f"OK: active roster after retirement -> {ids}")
PYEOF

echo "==> 8. Live MCP tools/call for mallet_pulse via tools/mallet_mcp.py"
python3 - "$MALLET_MCP" "$REPO_DIR" "$STATE_DIR" <<'PYEOF'
import json
import subprocess
import sys

mcp_script, repo_dir, state_dir = sys.argv[1:4]
requests = [
    {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "goal-loop-demo", "version": "1.0"},
        },
    },
    {"jsonrpc": "2.0", "method": "notifications/initialized"},
    {
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/call",
        "params": {
            "name": "mallet_pulse",
            "arguments": {"repo": repo_dir, "state_dir": state_dir},
        },
    },
]
stdin_payload = "\n".join(json.dumps(r) for r in requests) + "\n"
proc = subprocess.run(
    [sys.executable, mcp_script],
    input=stdin_payload,
    capture_output=True,
    text=True,
    check=True,
)
responses = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
by_id = {r["id"]: r for r in responses if "id" in r}
pulse_res = by_id[2]["result"]
assert not pulse_res.get("isError"), f"mallet_pulse MCP error: {pulse_res}"
pulse_data = json.loads(pulse_res["content"][0]["text"])
assert isinstance(pulse_data.get("orchestrator_actions"), list), f"Missing orchestrator_actions: {pulse_data}"
print(f"OK: MCP tools/call mallet_pulse -> isError=False, actions={len(pulse_data['orchestrator_actions'])}")
PYEOF

echo "==> 9. Machine-checked Goal Contract lifecycle (mallet goal set -> check active -> satisfy -> check satisfied -> pulse stop_goal_loop)"
python3 "$MALLET_CLI" goal set \
  --goal-id goal-demo-marker \
  --objective "Produce verified goal marker artifact in external state" \
  --criterion "marker-exists::Goal marker file exists::test -f \"$STATE_DIR/goal_marker.txt\"" \
  --max-cycles 5 \
  --max-stalled-cycles 2 \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR"

GOAL_ACTIVE_JSON="$(python3 "$MALLET_CLI" goal check \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR" \
  --format json)"

python3 - "$GOAL_ACTIVE_JSON" <<'PYEOF'
import json, sys
data = json.loads(sys.argv[1])
assert data.get("status") == "active", f"Expected status='active', got {data}"
assert data.get("continue_loop") is True, f"Expected continue_loop=True, got {data}"
print("OK: initial goal check -> status=active, continue_loop=True")
PYEOF

touch "$STATE_DIR/goal_marker.txt"

GOAL_SAT_JSON="$(python3 "$MALLET_CLI" goal check \
  --advance-cycle \
  --progress \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR" \
  --format json)"

python3 - "$GOAL_SAT_JSON" <<'PYEOF'
import json, sys
data = json.loads(sys.argv[1])
assert data.get("status") == "satisfied", f"Expected status='satisfied', got {data}"
assert data.get("continue_loop") is False, f"Expected continue_loop=False, got {data}"
print("OK: satisfied goal check -> status=satisfied, continue_loop=False")
PYEOF

PULSE_STOP="$(python3 "$MALLET_CLI" pulse \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR" \
  --format json)"

python3 - "$PULSE_STOP" <<'PYEOF'
import json, sys
data = json.loads(sys.argv[1])
actions = data.get("orchestrator_actions", [])
assert actions and actions[0].get("action") == "stop_goal_loop", f"Expected stop_goal_loop as #1 action, got {actions}"
print(f"OK: mallet pulse emitted #1 action stop_goal_loop: {actions[0]}")
PYEOF

echo "==> 9b. Reusable Goal Contract templates & append-only goal history"
TPL_LIST_JSON="$(python3 "$MALLET_CLI" goal template list --format json)"
python3 - "$TPL_LIST_JSON" <<'PYEOF'
import json, sys
data = json.loads(sys.argv[1])
assert data.get("count") == 6, f"Expected 6 goal templates, got {data}"
ids = {t.get("template_id") for t in data.get("templates", [])}
assert "mutation-gate" in ids and "code-golf" in ids, f"Expected mutation-gate and code-golf in templates, got {ids}"
print(f"OK: mallet goal template list -> {data['count']} built-in templates")
PYEOF

TPL_APPLY_JSON="$(python3 "$MALLET_CLI" goal template apply \
  --template ci-and-locks \
  --goal-id goal-demo-template \
  --max-cycles 4 \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR" \
  --format json)"

python3 - "$TPL_APPLY_JSON" <<'PYEOF'
import json, sys
data = json.loads(sys.argv[1])
assert data.get("goal_id") == "goal-demo-template", f"Unexpected applied template: {data}"
assert data.get("template_id") == "ci-and-locks", f"Missing template_id: {data}"
print(f"OK: applied goal template ci-and-locks -> {data['goal_id']}")
PYEOF

HIST_JSON="$(python3 "$MALLET_CLI" goal history \
  --limit 10 \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR" \
  --format json)"

python3 - "$HIST_JSON" <<'PYEOF'
import json, sys
data = json.loads(sys.argv[1])
events = [e.get("event") for e in data.get("events", [])]
assert "satisfied" in events and "replaced" in events, f"Expected satisfied+replaced in history, got {events}"
print(f"OK: mallet goal history recorded lifecycle events -> {events}")
PYEOF

echo "==> 10. Verifying zero-pollution: target repo working tree must be clean"
DIRTY="$(git -C "$REPO_DIR" status --porcelain)"
if [ -n "$DIRTY" ]; then
  echo "ERROR: target repo was dirtied:" >&2
  echo "$DIRTY" >&2
  exit 1
fi
echo "OK: target repo git status is completely clean."
