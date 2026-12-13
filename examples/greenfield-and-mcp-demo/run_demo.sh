#!/usr/bin/env bash
set -euo pipefail

export PYTHONDONTWRITEBYTECODE=1

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
MALLET_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
MALLET_CLI="$MALLET_ROOT/tools/mallet.py"
MALLET_MCP="$MALLET_ROOT/tools/mallet_mcp.py"

TMP_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/mallet-greenfield-mcp-demo.XXXXXX")"
trap 'rm -rf "$TMP_ROOT"' EXIT

REPO_DIR="$TMP_ROOT/repo"
STATE_DIR="$TMP_ROOT/mallet-state"

echo "==> Scaffolding minimal Python service repo in $REPO_DIR"
mkdir -p "$REPO_DIR/src"
cat <<'PYEOF' > "$REPO_DIR/src/worker.py"
"""Minimal background job runner."""

from __future__ import annotations


def run_job(payload: dict) -> dict:
    return {"status": "ok", "keys": sorted(payload.keys())}
PYEOF

git -C "$REPO_DIR" init -q
git -C "$REPO_DIR" config user.name "Mallet Demo"
git -C "$REPO_DIR" config user.email "demo@mallet.local"
git -C "$REPO_DIR" add .
git -C "$REPO_DIR" commit -q -m "Initial commit: minimal job runner"

echo "==> 1. mallet init (zero-pollution --state-dir)"
python3 "$MALLET_CLI" init --repo "$REPO_DIR" --state-dir "$STATE_DIR"

echo "==> 2. mallet greenfield scan (discover absent orthogonal archetypes)"
GF_SCAN_JSON="$(python3 "$MALLET_CLI" greenfield scan \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR" \
  --format json)"

python3 - "$GF_SCAN_JSON" <<'PYEOF'
import json, sys
data = json.loads(sys.argv[1])
absent = data.get("absent_archetypes", [])
assert len(absent) >= 3, f"Expected >= 3 absent archetypes, got {absent}"
print(f"OK: greenfield scan discovered {len(absent)} absent archetype(s): {absent}")
PYEOF

echo "==> 3. mallet greenfield propose + promote (create breakthrough/repo campaign)"
python3 "$MALLET_CLI" greenfield propose \
  --opportunity-id gf-replay-harness \
  --title "Add deterministic job replay and adversarial fault simulator" \
  --archetype adversarial-simulation \
  --why-absent "Existing bug/security lenses audit static lines but never simulate network partitions or replay production payloads." \
  --orthogonal-to "bug-audit and reliability file-level scans" \
  --value-hypothesis "Catch >= 80% of retry/idempotency regressions before production deploy." \
  --validation-spike "1-PR deterministic replay runner executing 50 synthetic faulted jobs under 2s." \
  --kill-criteria "Reject if replay harness takes > 30s or fails to reproduce injected duplicate-delivery faults." \
  --lenses reliability fuzz-pbt \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR"

PROMOTE_JSON="$(python3 "$MALLET_CLI" greenfield promote \
  --opportunity-id gf-replay-harness \
  --campaign-id camp-gf-replay-harness \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR" \
  --format json)"

python3 - "$PROMOTE_JSON" <<'PYEOF'
import json, sys
data = json.loads(sys.argv[1])
campaign = data.get("campaign", {})
assert campaign.get("campaign_id") == "camp-gf-replay-harness", f"Unexpected campaign: {data}"
assert campaign.get("impact_tier") == "breakthrough", f"Expected breakthrough impact_tier: {campaign}"
assert campaign.get("blast_radius") == "repo", f"Expected repo blast_radius: {campaign}"
print(
    f"OK: promoted gf-replay-harness -> campaign={campaign['campaign_id']} "
    f"({campaign['impact_tier']}/{campaign['blast_radius']})."
)
PYEOF

echo "==> 4. mallet greenfield propose + reject (log dead end in .mallet/research/)"
python3 "$MALLET_CLI" greenfield propose \
  --opportunity-id gf-gui-wizard \
  --title "Add desktop GUI configuration wizard" \
  --archetype interactive-surface \
  --why-absent "Headless worker repo has no interactive UI surface." \
  --orthogonal-to "CLI and API lenses" \
  --value-hypothesis "Cut initial onboarding setup time by 50% for non-CLI operators." \
  --validation-spike "1-PR Tkinter prototype writing config.json." \
  --kill-criteria "Reject if operators deploy strictly via headless CI/containers." \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR"

REJECT_JSON="$(python3 "$MALLET_CLI" greenfield reject \
  --opportunity-id gf-gui-wizard \
  --reason "All target deployments run in headless Linux containers; desktop GUI adds zero operator value." \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR" \
  --format json)"

python3 - "$REJECT_JSON" "$STATE_DIR" <<'PYEOF'
import json, sys
from pathlib import Path
data = json.loads(sys.argv[1])
state_dir = Path(sys.argv[2])
assert data.get("proposal", {}).get("status") == "rejected_dead_end", f"Unexpected reject payload: {data}"
assert data.get("research_entry_id") == "greenfield/gf-gui-wizard", f"Expected research_entry_id: {data}"
research_files = list((state_dir / "research").rglob("*.json"))
assert len(research_files) >= 1, f"Expected research dead-end entry in {state_dir / 'research'}"
print(f"OK: rejected gf-gui-wizard and logged dead end ({len(research_files)} research file(s)).")
PYEOF

echo "==> 5. mallet meta measure (second-order compounding telemetry)"
META_JSON="$(python3 "$MALLET_CLI" meta measure \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR" \
  --format json)"

python3 - "$META_JSON" <<'PYEOF'
import json, sys
data = json.loads(sys.argv[1])
traj = data.get("acceleration", {}).get("trajectory")
assert traj is not None, f"Missing acceleration.trajectory in meta measure output: {data}"
assert isinstance(data.get("recent"), dict), f"Missing recent window in meta measure output: {data}"
print(f"OK: mallet meta measure -> trajectory={traj}, recent_commits={data['recent'].get('commit_count', 0)}")
PYEOF

echo "==> 6. Live JSON-RPC 2.0 stdio handshake against python3 tools/mallet_mcp.py"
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
            "clientInfo": {"name": "greenfield-mcp-demo", "version": "1.0"},
        },
    },
    {"jsonrpc": "2.0", "method": "notifications/initialized"},
    {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
    {
        "jsonrpc": "2.0",
        "id": 3,
        "method": "tools/call",
        "params": {
            "name": "mallet_greenfield_scan",
            "arguments": {"repo": repo_dir, "state_dir": state_dir},
        },
    },
    {
        "jsonrpc": "2.0",
        "id": 4,
        "method": "tools/call",
        "params": {
            "name": "mallet_status",
            "arguments": {"repo": repo_dir, "state_dir": state_dir},
        },
    },
    {
        "jsonrpc": "2.0",
        "id": 5,
        "method": "tools/call",
        "params": {
            "name": "mallet_meta_measure",
            "arguments": {"repo": repo_dir, "state_dir": state_dir},
        },
    },
]

stdin_payload = "\n".join(json.dumps(req) for req in requests) + "\n"
proc = subprocess.run(
    [sys.executable, mcp_script],
    input=stdin_payload,
    capture_output=True,
    text=True,
    check=True,
)

responses = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
by_id = {resp["id"]: resp for resp in responses if "id" in resp}
assert set(by_id.keys()) == {1, 2, 3, 4, 5}, f"Expected responses 1..5, got {sorted(by_id.keys())}"

# 1. initialize
init_res = by_id[1]["result"]
assert init_res["serverInfo"]["name"] == "mallet", f"Unexpected serverInfo: {init_res}"
print(f"OK: MCP initialize -> {init_res['serverInfo']['name']} (protocol={init_res['protocolVersion']})")

# 2. tools/list
tool_names = [t["name"] for t in by_id[2]["result"]["tools"]]
assert len(tool_names) == 25, f"Expected 25 MCP tools, got {len(tool_names)}: {tool_names}"
assert "mallet_greenfield_scan" in tool_names, f"Missing mallet_greenfield_scan in {tool_names}"
assert "mallet_status" in tool_names, f"Missing mallet_status in {tool_names}"
assert "mallet_record_audit" in tool_names, f"Missing mallet_record_audit in {tool_names}"
assert "mallet_greenfield_propose" in tool_names, f"Missing mallet_greenfield_propose in {tool_names}"
assert "mallet_meta_measure" in tool_names, f"Missing mallet_meta_measure in {tool_names}"
assert "mallet_meta_compare" in tool_names, f"Missing mallet_meta_compare in {tool_names}"
assert "mallet_graph_impact" in tool_names, f"Missing mallet_graph_impact in {tool_names}"
assert "mallet_graph_context" in tool_names, f"Missing mallet_graph_context in {tool_names}"
assert "mallet_playbook_verify" in tool_names, f"Missing mallet_playbook_verify in {tool_names}"
assert "mallet_verify_changed" in tool_names, f"Missing mallet_verify_changed in {tool_names}"
assert "mallet_evolve_frontier" in tool_names, f"Missing mallet_evolve_frontier in {tool_names}"
assert "mallet_meta_allocate" in tool_names, f"Missing mallet_meta_allocate in {tool_names}"
assert "mallet_resources_match" in tool_names, f"Missing mallet_resources_match in {tool_names}"
assert "mallet_kickoff" in tool_names, f"Missing mallet_kickoff in {tool_names}"
assert "mallet_pulse" in tool_names, f"Missing mallet_pulse in {tool_names}"
assert "mallet_roster_manage" in tool_names, f"Missing mallet_roster_manage in {tool_names}"
assert "mallet_goal_manage" in tool_names, f"Missing mallet_goal_manage in {tool_names}"
print(f"OK: MCP tools/list -> {len(tool_names)} tools available")

# 3. tools/call mallet_greenfield_scan
gf_res = by_id[3]["result"]
assert not gf_res.get("isError"), f"mallet_greenfield_scan returned error: {gf_res}"
gf_data = json.loads(gf_res["content"][0]["text"])
assert "absent_archetypes" in gf_data, f"Missing absent_archetypes in {gf_data}"
print(f"OK: MCP tools/call mallet_greenfield_scan -> {len(gf_data['absent_archetypes'])} absent archetype(s)")

# 4. tools/call mallet_status
st_res = by_id[4]["result"]
assert not st_res.get("isError"), f"mallet_status returned error: {st_res}"
st_data = json.loads(st_res["content"][0]["text"])
assert st_data["research"]["dead_ends_active"] >= 1, f"Expected >=1 active dead_end in status: {st_data}"
print(
    f"OK: MCP tools/call mallet_status -> campaigns={st_data.get('campaigns', {}).get('total', 0)}, "
    f"active_dead_ends={st_data['research']['dead_ends_active']}"
)

# 5. tools/call mallet_meta_measure
meta_res = by_id[5]["result"]
assert not meta_res.get("isError"), f"mallet_meta_measure returned error: {meta_res}"
meta_data = json.loads(meta_res["content"][0]["text"])
mcp_traj = meta_data.get("acceleration", {}).get("trajectory")
assert mcp_traj is not None, f"Missing acceleration.trajectory in MCP meta measure output: {meta_data}"
print(f"OK: MCP tools/call mallet_meta_measure -> trajectory={mcp_traj}")
PYEOF

echo "==> Verifying zero-pollution: target repo working tree must be clean"
DIRTY="$(git -C "$REPO_DIR" status --porcelain)"
if [ -n "$DIRTY" ]; then
  echo "ERROR: target repo was dirtied:" >&2
  echo "$DIRTY" >&2
  exit 1
fi
echo "OK: target repo git status is completely clean."
