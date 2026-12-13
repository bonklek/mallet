#!/usr/bin/env bash
# Drop-in Codex / Astra persistent-mode bounded-deadline adapter for Mallet.
# Seeds a sustained reasoning run from `mallet status --format json` + `mallet next --format json`,
# enforces a hard wall-clock deadline, and runs fail-closed `mallet verify-lock check` afterward.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MALLET_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"

TARGET_REPO="${TARGET_REPO:-$(pwd)}"
LENS="${LENS:-${MALLET_LENS:-}}"
LENSES="${LENSES:-}"
MIN_LENS_VERSION="${MIN_LENS_VERSION:-}"
AMBITION="${MALLET_AMBITION:-}"
STRATEGY="${MALLET_STRATEGY:-}"
OWNER_ENV="${MALLET_OWNER:-}"
MODE="${MODE:-hybrid}"
DEADLINE_SECONDS="${DEADLINE_SECONDS:-1800}"
MAX_PIVOTS="${MAX_PIVOTS:-3}"
MAX_CONSECUTIVE_FAILURES="${MAX_CONSECUTIVE_FAILURES:-2}"
STATE_DIR="${MALLET_STATE_DIR:-}"
FORGE_JSON="${FORGE_JSON:-}"
PRS_JSON="${PRS_JSON:-}"
WORKER_ID="${WORKER_ID:-astra-codex}"
PROMPT_TEMPLATE="${PROMPT_TEMPLATE:-$MALLET_ROOT/integrations/prompts/iteration-prompt.md}"
CODEX_BIN="${CODEX_BIN:-codex}"
CODEX_FLAGS="${CODEX_FLAGS:-}"
MALLET_BIN="${MALLET_BIN:-}"
DRY_RUN=0
PATHS=()
OWNERS=()

usage() {
  cat <<EOF
Usage: $(basename "$0") [options]

Drop-in Codex / Astra persistent-mode bounded-deadline adapter seeded from
'mallet status --format json' and 'mallet next --format json'.

Options:
  --repo PATH              Target repository path (default: cwd or \$TARGET_REPO)
  --lens LENS                    Mallet audit lens (default: bug-audit or \$LENS)
  --lenses LENSES                Comma-separated lens rotation queue (forwarded to mallet next --lenses)
  --min-lens-version N           Minimum lens_version required (forwarded to mallet next)
  --ambition TIER                Ambition tier: conservative | standard | high | moonshot (default: \$MALLET_AMBITION)
  --strategy STRATEGY            Strategy profile: balanced | speed | hardening | modernize | cost (default: \$MALLET_STRATEGY)
  --owner HANDLE                 CODEOWNERS handle to scope files (repeatable; fallback: \$MALLET_OWNER)
  --mode MODE                    Routing mode: hybrid | pr | issue-only (default: hybrid)
  --path PREFIX                  Restrict scope to a subtree prefix or glob (repeatable)
  --state-dir PATH               External mallet state dir for Zero-Pollution mode (default: \$MALLET_STATE_DIR)
  --forge-json PATH              JSON snapshot of live forge issues (forwarded to status & next)
  --prs-json PATH                JSON snapshot of live open PRs (forwarded to mallet next)
  --deadline-seconds N           Hard wall-clock budget in seconds (default: 1800)
  --max-pivots N                 Maximum hypothesis pivots before clean stop (default: 3)
  --max-consecutive-failures N   Abort after N consecutive transient Codex failures (default: 2)
  --worker-id ID           Worker label injected into prompt (default: astra-codex)
  --prompt-template PATH   Base prompt template (default: integrations/prompts/iteration-prompt.md)
  --codex-bin PATH         Codex CLI binary (default: codex)
  --codex-flags STRING     Extra flags passed to 'codex exec' (e.g. "--full-auto")
  --mallet-bin PATH        Explicit path to tools/mallet.py
  --dry-run                Seed status+next, render Astra prompt, check locks without invoking codex
  -h, --help               Show this help message
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --repo)             TARGET_REPO="$2"; shift 2 ;;
    --lens)                     LENS="$2"; shift 2 ;;
    --lenses)                   LENSES="$2"; shift 2 ;;
    --min-lens-version)         MIN_LENS_VERSION="$2"; shift 2 ;;
    --ambition)                 AMBITION="$2"; shift 2 ;;
    --strategy)                 STRATEGY="$2"; shift 2 ;;
    --owner)                    OWNERS+=("$2"); shift 2 ;;
    --mode)                     MODE="$2"; shift 2 ;;
    --path)                     PATHS+=("$2"); shift 2 ;;
    --state-dir)                STATE_DIR="$2"; shift 2 ;;
    --forge-json)               FORGE_JSON="$2"; shift 2 ;;
    --prs-json)                 PRS_JSON="$2"; shift 2 ;;
    --deadline-seconds)         DEADLINE_SECONDS="$2"; shift 2 ;;
    --max-pivots)               MAX_PIVOTS="$2"; shift 2 ;;
    --max-consecutive-failures) MAX_CONSECUTIVE_FAILURES="$2"; shift 2 ;;
    --worker-id)        WORKER_ID="$2"; shift 2 ;;
    --prompt-template)  PROMPT_TEMPLATE="$2"; shift 2 ;;
    --codex-bin)        CODEX_BIN="$2"; shift 2 ;;
    --codex-flags)      CODEX_FLAGS="$2"; shift 2 ;;
    --mallet-bin)       MALLET_BIN="$2"; shift 2 ;;
    --dry-run)          DRY_RUN=1; shift ;;
    -h|--help)          usage; exit 0 ;;
    *)
      echo "[mallet-astra] Unknown argument: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

case "$MODE" in
  hybrid|pr|issue-only) ;;
  *)
    echo "[mallet-astra] Invalid --mode '$MODE' (expected: hybrid | pr | issue-only)." >&2
    exit 2
    ;;
esac

if [ -n "$AMBITION" ]; then
  case "$AMBITION" in
    conservative|standard|high|moonshot) ;;
    *)
      echo "[mallet-astra] Invalid --ambition '$AMBITION' (expected: conservative | standard | high | moonshot)." >&2
      exit 2
      ;;
  esac
fi

if [ -n "$STRATEGY" ]; then
  case "$STRATEGY" in
    balanced|speed|hardening|modernize|cost) ;;
    *)
      echo "[mallet-astra] Invalid --strategy '$STRATEGY' (expected: balanced | speed | hardening | modernize | cost)." >&2
      exit 2
      ;;
  esac
fi

if [ "${#OWNERS[@]}" -eq 0 ] && [ -n "$OWNER_ENV" ]; then
  IFS=',' read -r -a _ENV_OWNERS <<< "$OWNER_ENV"
  for _o in "${_ENV_OWNERS[@]}"; do
    _o="${_o#"${_o%%[![:space:]]*}"}"
    _o="${_o%"${_o##*[![:space:]]}"}"
    if [ -n "$_o" ]; then
      OWNERS+=("$_o")
    fi
  done
fi

if ! [[ "$DEADLINE_SECONDS" =~ ^[0-9]+$ ]] || [ "$DEADLINE_SECONDS" -lt 1 ]; then
  echo "[mallet-astra] --deadline-seconds must be a positive integer (got: $DEADLINE_SECONDS)." >&2
  exit 2
fi

if ! [[ "$MAX_PIVOTS" =~ ^[0-9]+$ ]] || [ "$MAX_PIVOTS" -lt 1 ]; then
  echo "[mallet-astra] --max-pivots must be a positive integer (got: $MAX_PIVOTS)." >&2
  exit 2
fi

if ! [[ "$MAX_CONSECUTIVE_FAILURES" =~ ^[0-9]+$ ]] || [ "$MAX_CONSECUTIVE_FAILURES" -lt 1 ]; then
  echo "[mallet-astra] --max-consecutive-failures must be a positive integer (got: $MAX_CONSECUTIVE_FAILURES)." >&2
  exit 2
fi

if [ ! -f "$PROMPT_TEMPLATE" ]; then
  echo "[mallet-astra] Prompt template not found: $PROMPT_TEMPLATE" >&2
  exit 1
fi

# Resolve mallet CLI
if [ -n "$MALLET_BIN" ] && [ -f "$MALLET_BIN" ]; then
  MALLET_CMD=(python3 "$MALLET_BIN")
elif command -v mallet >/dev/null 2>&1; then
  MALLET_CMD=(mallet)
elif [ -f "$MALLET_ROOT/tools/mallet.py" ]; then
  MALLET_CMD=(python3 "$MALLET_ROOT/tools/mallet.py")
else
  echo "[mallet-astra] mallet CLI not found (install mallet, or pass --mallet-bin /path/to/tools/mallet.py)." >&2
  exit 1
fi

if [ "$DRY_RUN" -eq 0 ] && ! command -v "$CODEX_BIN" >/dev/null 2>&1; then
  echo "[mallet-astra] Codex CLI not found: '$CODEX_BIN' (install Codex CLI or pass --dry-run)." >&2
  exit 1
fi

TARGET_REPO="$(cd "$TARGET_REPO" && pwd)"

STATE_ARGS=()
STATE_ARGS_STR=""
STATE_ROOT="$TARGET_REPO/.mallet"
if [ -n "$STATE_DIR" ]; then
  STATE_ARGS=(--state-dir "$STATE_DIR")
  STATE_ARGS_STR="--state-dir $STATE_DIR"
  STATE_ROOT="$STATE_DIR"
fi

STATUS_EXTRA_ARGS=()
NEXT_EXTRA_ARGS=()
if [ -n "$LENSES" ]; then
  NEXT_EXTRA_ARGS+=(--lenses "$LENSES")
elif [ -n "$LENS" ]; then
  NEXT_EXTRA_ARGS+=(--lens "$LENS")
elif [ -z "$STRATEGY" ]; then
  NEXT_EXTRA_ARGS+=(--lens "bug-audit")
fi
if [ -n "$MIN_LENS_VERSION" ]; then
  NEXT_EXTRA_ARGS+=(--min-lens-version "$MIN_LENS_VERSION")
fi
if [ -n "$AMBITION" ]; then
  NEXT_EXTRA_ARGS+=(--ambition "$AMBITION")
fi
if [ -n "$STRATEGY" ]; then
  NEXT_EXTRA_ARGS+=(--strategy "$STRATEGY")
fi
if [ -n "$FORGE_JSON" ]; then
  STATUS_EXTRA_ARGS+=(--forge-json "$FORGE_JSON")
  NEXT_EXTRA_ARGS+=(--forge-json "$FORGE_JSON")
fi
if [ -n "$PRS_JSON" ]; then
  NEXT_EXTRA_ARGS+=(--prs-json "$PRS_JSON")
fi
if [ "${#PATHS[@]}" -gt 0 ]; then
  for p in "${PATHS[@]}"; do
    NEXT_EXTRA_ARGS+=(--path "$p")
  done
fi
if [ "${#OWNERS[@]}" -gt 0 ]; then
  for o in "${OWNERS[@]}"; do
    NEXT_EXTRA_ARGS+=(--owner "$o")
  done
fi

verify_all_locks() {
  if [ -d "$STATE_ROOT/locks" ]; then
    local found=0
    local lockfile
    for lockfile in "$STATE_ROOT/locks"/*.lock.json; do
      [ -e "$lockfile" ] || continue
      found=1
      echo "[mallet-astra] Verifying lock: $lockfile"
      "${MALLET_CMD[@]}" verify-lock check "$lockfile" --repo "$TARGET_REPO" ${STATE_ARGS[@]+"${STATE_ARGS[@]}"}
    done
    if [ "$found" -eq 0 ]; then
      echo "[mallet-astra] No lockfiles under $STATE_ROOT/locks (skipping verify-lock check)."
    fi
  else
    echo "[mallet-astra] No locks directory at $STATE_ROOT/locks (skipping verify-lock check)."
  fi
}

TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/mallet-astra.XXXXXX")"
cleanup() {
  rm -rf "$TMP_DIR"
}
trap cleanup EXIT

STATUS_JSON_FILE="$TMP_DIR/status.json"
NEXT_JSON_FILE="$TMP_DIR/next.json"
PROMPT_FILE="$TMP_DIR/astra-prompt.md"

# Preflight environment & repository readiness check
echo "=== [mallet-astra] Preflight: mallet doctor (repo=$TARGET_REPO) ==="
"${MALLET_CMD[@]}" doctor --repo "$TARGET_REPO" ${STATE_ARGS[@]+"${STATE_ARGS[@]}"}

ACTIVE_LENS_LABEL="${LENSES:-${LENS:-${STRATEGY:+strategy:$STRATEGY}}}"
ACTIVE_LENS_LABEL="${ACTIVE_LENS_LABEL:-bug-audit}"
echo "=== [mallet-astra] Seeding persistent-mode run (lens=$ACTIVE_LENS_LABEL, mode=$MODE, deadline=${DEADLINE_SECONDS}s, max_pivots=$MAX_PIVOTS) ==="

"${MALLET_CMD[@]}" status \
  --repo "$TARGET_REPO" \
  ${STATE_ARGS[@]+"${STATE_ARGS[@]}"} \
  ${STATUS_EXTRA_ARGS[@]+"${STATUS_EXTRA_ARGS[@]}"} \
  --format json > "$STATUS_JSON_FILE"

"${MALLET_CMD[@]}" next \
  --mode "$MODE" \
  --repo "$TARGET_REPO" \
  ${STATE_ARGS[@]+"${STATE_ARGS[@]}"} \
  ${NEXT_EXTRA_ARGS[@]+"${NEXT_EXTRA_ARGS[@]}"} \
  --format json > "$NEXT_JSON_FILE"

ACTION="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("action", "stop"))' "$NEXT_JSON_FILE")"
SELECTED_LENS="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("lens", ""))' "$NEXT_JSON_FILE")"
REASON="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("reason", ""))' "$NEXT_JSON_FILE")"
echo "[mallet-astra] mallet next -> action=$ACTION, lens=$SELECTED_LENS ($REASON)"

if [ "$ACTION" = "stop" ] || [ "$ACTION" = "done" ]; then
  echo "[mallet-astra] Stop condition reached. Exiting cleanly."
  exit 0
fi

if [ "$ACTION" = "issue_cap_reached" ]; then
  echo "[mallet-astra] Open issue cap reached in mode=$MODE. Halting work-generation cleanly."
  exit 0
fi

python3 - "$PROMPT_TEMPLATE" "$NEXT_JSON_FILE" "$STATUS_JSON_FILE" "$PROMPT_FILE" \
  "$MALLET_ROOT" "$TARGET_REPO" "$STATE_ROOT" "$STATE_ARGS_STR" \
  "$DEADLINE_SECONDS" "$MAX_PIVOTS" "$WORKER_ID" <<'PYEOF'
import json
import sys
from pathlib import Path

(
    template_path,
    next_json_path,
    status_json_path,
    out_path,
    mallet_root,
    target_repo,
    state_root,
    state_args_str,
    deadline_seconds,
    max_pivots,
    worker_id,
) = sys.argv[1:12]

raw_next = Path(next_json_path).read_text(encoding="utf-8")
raw_status = Path(status_json_path).read_text(encoding="utf-8")
payload = json.loads(raw_next)
targets = payload.get("targets") or []
targets_md = "\n".join(f"- `{t}`" for t in targets) if targets else "- (none)"

replacements = {
    "{{MALLET_ROOT}}": mallet_root,
    "{{TARGET_REPO}}": target_repo,
    "{{STATE_DIR}}": state_root,
    "{{STATE_ARGS}}": state_args_str,
    "{{LENS}}": str(payload.get("lens", "")),
    "{{MODE}}": str(payload.get("mode", "")),
    "{{ACTION}}": str(payload.get("action", "stop")),
    "{{REASON}}": str(payload.get("reason", "")),
    "{{TARGETS}}": targets_md,
    "{{RECOMMENDED_COMMAND}}": str(payload.get("recommended_command", "")),
    "{{NEXT_JSON}}": raw_next.strip(),
    "{{ITERATION}}": "1",
    "{{MAX_ITERATIONS}}": str(max_pivots),
    "{{WORKER_ID}}": worker_id,
}

base_text = Path(template_path).read_text(encoding="utf-8")
for key, val in replacements.items():
    base_text = base_text.replace(key, val)

astra_addendum = f"""
---

## Astra Persistent-Mode Bounded-Deadline Protocol

You are running in **Astra Persistent Mode** (see `{mallet_root}/docs/learnings/astra-persistent-mode.md`).

- **Wall-Clock Budget**: `{deadline_seconds}s` (hard cutoff enforced by harness)
- **Pivot Budget**: Up to `{max_pivots}` structured hypothesis pivots
- **Falsify-First Probes**: Before large rewrites, run a fast minimal probe (repro, microbenchmark, or small-case check) to test your core assumption.
- **Checkpoint-Before-Pivot**: Whenever a hypothesis fails or you pivot, flush `evidence[]` and `dead_ends[]` into `{state_root}/research/` via `mallet research add` before switching approaches.
- **3-Tier Plateau Escalation**:
  1. Tier 1: Local hypothesis refinement within budget.
  2. Tier 2: Invoke `mallet-prior-art` and test an isolated island hypothesis.
  3. Tier 3: Revert cleanly, log `dead_ends[]` with commit SHA + failure reason, and stop cleanly before deadline exhaustion.

### Repository Status Snapshot (`mallet status --format json`)

```json
{raw_status.strip()}
```
"""

Path(out_path).write_text(base_text.rstrip() + "\n" + astra_addendum.lstrip(), encoding="utf-8")
PYEOF

if [ "$DRY_RUN" -eq 1 ]; then
  echo "[mallet-astra] --dry-run enabled; skipping live Codex invocation."
  OWNERS_DISPLAY="all"
  if [ "${#OWNERS[@]}" -gt 0 ]; then
    OWNERS_DISPLAY="$(IFS=','; echo "${OWNERS[*]}")"
  fi
  echo "[mallet-astra] Control Plane v2 settings: ambition=${AMBITION:-default}, strategy=${STRATEGY:-default}, owners=$OWNERS_DISPLAY"
  echo "[mallet-astra] Would execute (with ${DEADLINE_SECONDS}s hard timeout):"
  echo "  (cd \"$TARGET_REPO\" && $CODEX_BIN exec $CODEX_FLAGS - < \"$PROMPT_FILE\")"
  echo "[mallet-astra] Rendered Astra prompt preview (first 35 lines):"
  head -n 35 "$PROMPT_FILE"
  verify_all_locks
  echo "[mallet-astra] Dry-run complete."
  exit 0
fi

echo "[mallet-astra] Launching bounded-deadline Codex session (timeout=${DEADLINE_SECONDS}s, max_consecutive_failures=$MAX_CONSECUTIVE_FAILURES)..."
RUN_EXIT=0
CONSECUTIVE_FAILURES=0
START_EPOCH="$(date +%s)"

while true; do
  NOW_EPOCH="$(date +%s)"
  REMAINING=$((DEADLINE_SECONDS - (NOW_EPOCH - START_EPOCH)))
  if [ "$REMAINING" -le 0 ]; then
    echo "[mallet-astra] Wall-clock deadline (${DEADLINE_SECONDS}s) exhausted." >&2
    RUN_EXIT=124
    break
  fi

  set +e
  python3 - "$TARGET_REPO" "$CODEX_BIN" "$CODEX_FLAGS" "$PROMPT_FILE" "$REMAINING" <<'PYEOF'
import shlex
import subprocess
import sys

repo, codex_bin, codex_flags, prompt_file, deadline_str = sys.argv[1:6]
deadline = int(deadline_str)
cmd = [codex_bin, "exec"] + shlex.split(codex_flags) + ["-"]

with open(prompt_file, "rb") as fh:
    try:
        proc = subprocess.run(cmd, cwd=repo, stdin=fh, timeout=deadline)
        sys.exit(proc.returncode)
    except subprocess.TimeoutExpired:
        print(f"[mallet-astra] Wall-clock deadline ({deadline}s) reached; terminated Codex session.", file=sys.stderr)
        sys.exit(124)
PYEOF
  RUN_EXIT=$?
  set -e

  if [ "$RUN_EXIT" -eq 0 ]; then
    break
  elif [ "$RUN_EXIT" -eq 124 ]; then
    echo "[mallet-astra] Session hit wall-clock deadline (${DEADLINE_SECONDS}s)." >&2
    break
  else
    CONSECUTIVE_FAILURES=$((CONSECUTIVE_FAILURES + 1))
    echo "[mallet-astra] Codex session exited with code $RUN_EXIT (consecutive failures: $CONSECUTIVE_FAILURES / $MAX_CONSECUTIVE_FAILURES)." >&2
    verify_all_locks
    if [ "$CONSECUTIVE_FAILURES" -ge "$MAX_CONSECUTIVE_FAILURES" ]; then
      echo "[mallet-astra] Reached MAX_CONSECUTIVE_FAILURES=$MAX_CONSECUTIVE_FAILURES. Aborting." >&2
      break
    fi
  fi
done

# Always run fail-closed verifier lock check after session ends
verify_all_locks

# Print post-run cross-lens status
"${MALLET_CMD[@]}" status --repo "$TARGET_REPO" ${STATE_ARGS[@]+"${STATE_ARGS[@]}"} ${STATUS_EXTRA_ARGS[@]+"${STATUS_EXTRA_ARGS[@]}"}

exit "$RUN_EXIT"
