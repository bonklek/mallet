#!/usr/bin/env bash
# Drop-in Ralph outer-loop adapter for Claude Code (`claude -p`) driven by Mallet.
# Runs preflight `mallet doctor` and bounded, fresh-context iterations:
#   mallet next --format json -> render prompt -> claude -p -> verify-lock check -> mallet status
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
MAX_ITERATIONS="${MAX_ITERATIONS:-10}"
MAX_CONSECUTIVE_FAILURES="${MAX_CONSECUTIVE_FAILURES:-3}"
STATE_DIR="${MALLET_STATE_DIR:-}"
FORGE_JSON="${FORGE_JSON:-}"
PRS_JSON="${PRS_JSON:-}"
WORKER_ID="${WORKER_ID:-ralph-claude}"
PROMPT_TEMPLATE="${PROMPT_TEMPLATE:-$MALLET_ROOT/integrations/prompts/iteration-prompt.md}"
CLAUDE_BIN="${CLAUDE_BIN:-claude}"
CLAUDE_FLAGS="${CLAUDE_FLAGS:-}"
MALLET_BIN="${MALLET_BIN:-}"
DRY_RUN=0
PATHS=()
OWNERS=()

usage() {
  cat <<EOF
Usage: $(basename "$0") [options]

Drop-in Ralph outer-loop adapter invoking 'mallet next --format json' -> 'claude -p'
in fresh-context iterations with Zero-Pollution --state-dir and fail-closed verify-lock checks.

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
  --forge-json PATH              JSON snapshot of live forge issues (forwarded to mallet next)
  --prs-json PATH                JSON snapshot of live open PRs (forwarded to mallet next)
  --max-iterations N             Maximum fresh-context iterations (default: 10)
  --max-consecutive-failures N   Abort after N consecutive agent failures (default: 3)
  --worker-id ID           Worker label injected into prompt (default: ralph-claude)
  --prompt-template PATH   Prompt template file (default: integrations/prompts/iteration-prompt.md)
  --claude-bin PATH        Claude Code CLI binary (default: claude)
  --claude-flags STRING    Extra flags passed to 'claude -p' (e.g. "--model sonnet")
  --mallet-bin PATH        Explicit path to tools/mallet.py
  --dry-run                Run mallet next + render prompt + check locks without invoking claude
  -h, --help               Show this help message
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --repo)            TARGET_REPO="$2"; shift 2 ;;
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
    --max-iterations)           MAX_ITERATIONS="$2"; shift 2 ;;
    --max-consecutive-failures) MAX_CONSECUTIVE_FAILURES="$2"; shift 2 ;;
    --worker-id)       WORKER_ID="$2"; shift 2 ;;
    --prompt-template) PROMPT_TEMPLATE="$2"; shift 2 ;;
    --claude-bin)      CLAUDE_BIN="$2"; shift 2 ;;
    --claude-flags)    CLAUDE_FLAGS="$2"; shift 2 ;;
    --mallet-bin)      MALLET_BIN="$2"; shift 2 ;;
    --dry-run)         DRY_RUN=1; shift ;;
    -h|--help)         usage; exit 0 ;;
    *)
      echo "[mallet-ralph] Unknown argument: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

case "$MODE" in
  hybrid|pr|issue-only) ;;
  *)
    echo "[mallet-ralph] Invalid --mode '$MODE' (expected: hybrid | pr | issue-only)." >&2
    exit 2
    ;;
esac

if [ -n "$AMBITION" ]; then
  case "$AMBITION" in
    conservative|standard|high|moonshot) ;;
    *)
      echo "[mallet-ralph] Invalid --ambition '$AMBITION' (expected: conservative | standard | high | moonshot)." >&2
      exit 2
      ;;
  esac
fi

if [ -n "$STRATEGY" ]; then
  case "$STRATEGY" in
    balanced|speed|hardening|modernize|cost) ;;
    *)
      echo "[mallet-ralph] Invalid --strategy '$STRATEGY' (expected: balanced | speed | hardening | modernize | cost)." >&2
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

if ! [[ "$MAX_ITERATIONS" =~ ^[0-9]+$ ]] || [ "$MAX_ITERATIONS" -lt 1 ]; then
  echo "[mallet-ralph] --max-iterations must be a positive integer (got: $MAX_ITERATIONS)." >&2
  exit 2
fi

if ! [[ "$MAX_CONSECUTIVE_FAILURES" =~ ^[0-9]+$ ]] || [ "$MAX_CONSECUTIVE_FAILURES" -lt 1 ]; then
  echo "[mallet-ralph] --max-consecutive-failures must be a positive integer (got: $MAX_CONSECUTIVE_FAILURES)." >&2
  exit 2
fi

if [ ! -f "$PROMPT_TEMPLATE" ]; then
  echo "[mallet-ralph] Prompt template not found: $PROMPT_TEMPLATE" >&2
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
  echo "[mallet-ralph] mallet CLI not found (install mallet, or pass --mallet-bin /path/to/tools/mallet.py)." >&2
  exit 1
fi

if [ "$DRY_RUN" -eq 0 ] && ! command -v "$CLAUDE_BIN" >/dev/null 2>&1; then
  echo "[mallet-ralph] Claude CLI not found: '$CLAUDE_BIN' (install Claude Code or pass --dry-run)." >&2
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
if [ -n "$FORGE_JSON" ]; then
  NEXT_EXTRA_ARGS+=(--forge-json "$FORGE_JSON")
fi
if [ -n "$PRS_JSON" ]; then
  NEXT_EXTRA_ARGS+=(--prs-json "$PRS_JSON")
fi

render_prompt() {
  local next_json_file="$1"
  local iter_num="$2"
  local out_file="$3"

  python3 - "$PROMPT_TEMPLATE" "$next_json_file" "$out_file" \
    "$MALLET_ROOT" "$TARGET_REPO" "$STATE_ROOT" "$STATE_ARGS_STR" \
    "$iter_num" "$MAX_ITERATIONS" "$WORKER_ID" <<'PYEOF'
import json
import sys
from pathlib import Path

(
    template_path,
    next_json_path,
    out_path,
    mallet_root,
    target_repo,
    state_root,
    state_args_str,
    iter_num,
    max_iters,
    worker_id,
) = sys.argv[1:11]

raw_json = Path(next_json_path).read_text(encoding="utf-8")
payload = json.loads(raw_json)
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
    "{{NEXT_JSON}}": raw_json.strip(),
    "{{ITERATION}}": str(iter_num),
    "{{MAX_ITERATIONS}}": str(max_iters),
    "{{WORKER_ID}}": worker_id,
}

text = Path(template_path).read_text(encoding="utf-8")
for key, val in replacements.items():
    text = text.replace(key, val)

Path(out_path).write_text(text, encoding="utf-8")
PYEOF
}

verify_all_locks() {
  if [ -d "$STATE_ROOT/locks" ]; then
    local found=0
    local lockfile
    for lockfile in "$STATE_ROOT/locks"/*.lock.json; do
      [ -e "$lockfile" ] || continue
      found=1
      echo "[mallet-ralph] Verifying lock: $lockfile"
      "${MALLET_CMD[@]}" verify-lock check "$lockfile" --repo "$TARGET_REPO" ${STATE_ARGS[@]+"${STATE_ARGS[@]}"}
    done
    if [ "$found" -eq 0 ]; then
      echo "[mallet-ralph] No lockfiles under $STATE_ROOT/locks (skipping verify-lock check)."
    fi
  else
    echo "[mallet-ralph] No locks directory at $STATE_ROOT/locks (skipping verify-lock check)."
  fi
}

TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/mallet-ralph.XXXXXX")"
cleanup() {
  rm -rf "$TMP_DIR"
}
trap cleanup EXIT

# Preflight environment & repository readiness check
echo "=== [mallet-ralph] Preflight: mallet doctor (repo=$TARGET_REPO) ==="
"${MALLET_CMD[@]}" doctor --repo "$TARGET_REPO" ${STATE_ARGS[@]+"${STATE_ARGS[@]}"}

ACTIVE_LENS_LABEL="${LENSES:-${LENS:-${STRATEGY:+strategy:$STRATEGY}}}"
ACTIVE_LENS_LABEL="${ACTIVE_LENS_LABEL:-bug-audit}"
CONSECUTIVE_FAILURES=0

for ((iter = 1; iter <= MAX_ITERATIONS; iter++)); do
  echo "=== [mallet-ralph] Iteration $iter / $MAX_ITERATIONS (lens=$ACTIVE_LENS_LABEL, mode=$MODE, worker=$WORKER_ID) ==="

  NEXT_JSON_FILE="$TMP_DIR/next-$iter.json"
  "${MALLET_CMD[@]}" next \
    --mode "$MODE" \
    --repo "$TARGET_REPO" \
    ${STATE_ARGS[@]+"${STATE_ARGS[@]}"} \
    ${NEXT_EXTRA_ARGS[@]+"${NEXT_EXTRA_ARGS[@]}"} \
    --format json > "$NEXT_JSON_FILE"

  ACTION="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("action", "stop"))' "$NEXT_JSON_FILE")"
  SELECTED_LENS="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("lens", ""))' "$NEXT_JSON_FILE")"
  REASON="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("reason", ""))' "$NEXT_JSON_FILE")"
  echo "[mallet-ralph] mallet next -> action=$ACTION, lens=$SELECTED_LENS ($REASON)"

  if [ "$ACTION" = "stop" ] || [ "$ACTION" = "done" ]; then
    echo "[mallet-ralph] Stop condition reached. Exiting cleanly."
    break
  fi

  if [ "$ACTION" = "issue_cap_reached" ]; then
    echo "[mallet-ralph] Open issue cap reached in mode=$MODE. Halting work-generation cleanly."
    break
  fi

  PROMPT_FILE="$TMP_DIR/prompt-$iter.md"
  render_prompt "$NEXT_JSON_FILE" "$iter" "$PROMPT_FILE"

  if [ "$DRY_RUN" -eq 1 ]; then
    echo "[mallet-ralph] --dry-run enabled; skipping live Claude Code invocation."
    OWNERS_DISPLAY="all"
    if [ "${#OWNERS[@]}" -gt 0 ]; then
      OWNERS_DISPLAY="$(IFS=','; echo "${OWNERS[*]}")"
    fi
    echo "[mallet-ralph] Control Plane v2 settings: ambition=${AMBITION:-default}, strategy=${STRATEGY:-default}, owners=$OWNERS_DISPLAY"
    echo "[mallet-ralph] Would execute:"
    echo "  (cd \"$TARGET_REPO\" && $CLAUDE_BIN -p $CLAUDE_FLAGS < \"$PROMPT_FILE\")"
    echo "[mallet-ralph] Rendered prompt preview (first 30 lines):"
    head -n 30 "$PROMPT_FILE"
    verify_all_locks
    "${MALLET_CMD[@]}" status --repo "$TARGET_REPO" ${STATE_ARGS[@]+"${STATE_ARGS[@]}"}
    echo "[mallet-ralph] Dry-run complete."
    break
  fi

  echo "[mallet-ralph] Dispatching fresh-context Claude Code iteration..."
  set +e
  # shellcheck disable=SC2086
  (cd "$TARGET_REPO" && "$CLAUDE_BIN" -p $CLAUDE_FLAGS < "$PROMPT_FILE")
  AGENT_EXIT=$?
  set -e

  if [ "$AGENT_EXIT" -ne 0 ]; then
    CONSECUTIVE_FAILURES=$((CONSECUTIVE_FAILURES + 1))
    echo "[mallet-ralph] Agent exited with code $AGENT_EXIT (consecutive failures: $CONSECUTIVE_FAILURES / $MAX_CONSECUTIVE_FAILURES)." >&2
    verify_all_locks
    if [ "$CONSECUTIVE_FAILURES" -ge "$MAX_CONSECUTIVE_FAILURES" ]; then
      echo "[mallet-ralph] Reached MAX_CONSECUTIVE_FAILURES=$MAX_CONSECUTIVE_FAILURES. Aborting." >&2
      exit "$AGENT_EXIT"
    fi
    continue
  fi
  CONSECUTIVE_FAILURES=0

  # Fail-closed verifier lock check after every iteration
  verify_all_locks

  # Cross-lens health snapshot
  "${MALLET_CMD[@]}" status --repo "$TARGET_REPO" ${STATE_ARGS[@]+"${STATE_ARGS[@]}"}
done
