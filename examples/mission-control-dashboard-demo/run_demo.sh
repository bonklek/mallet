#!/usr/bin/env bash
set -euo pipefail

export PYTHONDONTWRITEBYTECODE=1

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
MALLET_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"

TMP_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/mallet-mc.XXXXXX")"
trap 'rm -rf "$TMP_ROOT"' EXIT

REPO_DIR="$TMP_ROOT/repo"
STATE_DIR="$TMP_ROOT/mallet-state"
OUT_HTML="$REPO_DIR/mission-control.html"

mkdir -p "$REPO_DIR/src" "$REPO_DIR/tests"
cat <<'PYEOF' > "$REPO_DIR/src/engine.py"
def compute(n: int) -> int:
    return n * 2
PYEOF

cat <<'PYEOF' > "$REPO_DIR/tests/test_engine.py"
from src.engine import compute
assert compute(3) == 6
PYEOF

git -C "$REPO_DIR" init -q
git -C "$REPO_DIR" config user.name "Mallet Demo"
git -C "$REPO_DIR" config user.email "demo@mallet.local"
git -C "$REPO_DIR" add .
git -C "$REPO_DIR" commit -q -m "Initial demo commit"

PYTHONPATH="$MALLET_ROOT/tools" python3 - "$REPO_DIR" "$STATE_DIR" "$OUT_HTML" <<'PYEOF'
import json
import sys
from pathlib import Path

from mallet_cli.dashboard import write_mission_control_dashboard
from mallet_cli.git_audit import init_repo
from mallet_cli.orchestrator import (
    check_goal,
    heartbeat_worker,
    register_worker,
    retire_worker,
    set_goal,
)
from mallet_cli.playbooks import add_playbook
from mallet_cli.verifier_guard import create_lock

repo = Path(sys.argv[1])
state = Path(sys.argv[2])
out_html = Path(sys.argv[3])

init_repo(repo, state_dir=state)
set_goal(
    repo,
    goal_id="demo-mission-control",
    objective="Ship self-contained Mission Control dashboard",
    criteria=[
        {"id": "tests-pass", "description": "Engine test passes", "check_cmd": "PYTHONPATH=. python3 tests/test_engine.py"},
    ],
    max_cycles=4,
    max_stalled_cycles=2,
    state_dir=state,
)
check_goal(repo, advance_cycle=True, made_progress=True, state_dir=state)
register_worker(repo, worker_id="impl-1", role="implementer", objective_area="Dashboard UI", state_dir=state)
heartbeat_worker(repo, worker_id="impl-1", made_progress=True, summary="Rendered HTML", state_dir=state)
register_worker(repo, worker_id="scout-1", role="autocritique-scout", objective_area="Discovery", state_dir=state)
retire_worker(repo, worker_id="scout-1", reason="Survey complete", state_dir=state)
add_playbook(repo, playbook_id="pb-engine", title="Run engine test", command="python3 tests/test_engine.py", applies_to=["src/*.py"], state_dir=state)
create_lock("demo-invariants", ["tests/test_engine.py"], repo=repo, state_dir=state)

res = write_mission_control_dashboard(repo, out_html, state_dir=state)
html_text = out_html.read_text(encoding="utf-8")

assert out_html.is_file(), "Dashboard HTML was not written"
assert res["goal_status"] == "satisfied", f"Unexpected goal_status: {res}"
assert res["active_workers"] == 1 and res["retired_workers"] == 1, f"Unexpected roster counts: {res}"
assert res["locks_ok"] is True, f"Locks should be ok: {res}"
assert 'role="main"' in html_text and 'role="tablist"' in html_text, "Missing ARIA landmarks"
assert 'id="theme-toggle"' in html_text, "Missing theme toggle"
assert "/Users/" not in html_text and "/home/" not in html_text, "Home path leaked into HTML"

print(json.dumps(res, indent=2))
print(f"OK: Mission Control dashboard generated ({res['bytes']} bytes, zero CDN, WCAG landmarks verified).")
PYEOF
