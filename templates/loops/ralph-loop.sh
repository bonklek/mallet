#!/usr/bin/env bash
# Drop-in Ralph outer-loop runner for Mallet.
# Runs bounded, fresh-context iterations driven deterministically by `mallet next`.
#
# Usage:
#   AGENT_CMD='my-agent --prompt-file' \
#   TARGET_REPO=/path/to/repo \
#   LENS=bug-audit \
#   MALLET_LENSES=bug-audit,security,reliability \
#   MALLET_AMBITION=high \
#   MALLET_STRATEGY=speed \
#   MALLET_OWNER=@org/team \
#   MAX_ITERATIONS=10 \
#   MAX_CONSECUTIVE_FAILURES=3 \
#   ./templates/loops/ralph-loop.sh
set -euo pipefail

TARGET_REPO="${TARGET_REPO:-$(pwd)}"
LENS="${LENS:-${MALLET_LENS:-}}"
MODE="${MODE:-hybrid}"
MAX_ITERATIONS="${MAX_ITERATIONS:-10}"
MAX_CONSECUTIVE_FAILURES="${MAX_CONSECUTIVE_FAILURES:-3}"
STATE_DIR="${MALLET_STATE_DIR:-}"
PATH_PREFIX="${MALLET_PATH_PREFIX:-}"
FORGE_JSON="${MALLET_FORGE_JSON:-}"
PRS_JSON="${MALLET_PRS_JSON:-}"
LENSES="${MALLET_LENSES:-}"
AMBITION="${MALLET_AMBITION:-}"
STRATEGY="${MALLET_STRATEGY:-}"
OWNER="${MALLET_OWNER:-}"
AGENT_CMD="${AGENT_CMD:-}"

if command -v mallet >/dev/null 2>&1; then
  MALLET_CMD=(mallet)
elif [ -n "${MALLET_BIN:-}" ] && [ -f "$MALLET_BIN" ]; then
  MALLET_CMD=(python3 "$MALLET_BIN")
else
  echo "[ralph-loop] mallet CLI not found (pip install -e <mallet> or set MALLET_BIN=/path/to/tools/mallet.py)." >&2
  exit 1
fi

STATE_ARGS=()
STATE_ROOT="$TARGET_REPO/.mallet"
if [ -n "$STATE_DIR" ]; then
  STATE_ARGS=(--state-dir "$STATE_DIR")
  STATE_ROOT="$STATE_DIR"
fi

# Startup environment & repository readiness check
echo "[ralph-loop] Running startup mallet doctor..."
"${MALLET_CMD[@]}" doctor --repo "$TARGET_REPO" ${STATE_ARGS[@]+"${STATE_ARGS[@]}"}

EXTRA_NEXT_ARGS=()
if [ -n "$LENSES" ]; then
  EXTRA_NEXT_ARGS+=(--lenses "$LENSES")
elif [ -n "$LENS" ]; then
  EXTRA_NEXT_ARGS+=(--lens "$LENS")
elif [ -z "$STRATEGY" ]; then
  EXTRA_NEXT_ARGS+=(--lens "bug-audit")
fi
if [ -n "$AMBITION" ]; then
  EXTRA_NEXT_ARGS+=(--ambition "$AMBITION")
fi
if [ -n "$STRATEGY" ]; then
  EXTRA_NEXT_ARGS+=(--strategy "$STRATEGY")
fi
if [ -n "$OWNER" ]; then
  IFS=',' read -r -a _OWNERS <<< "$OWNER"
  for _o in "${_OWNERS[@]}"; do
    _o="${_o#"${_o%%[![:space:]]*}"}"
    _o="${_o%"${_o##*[![:space:]]}"}"
    if [ -n "$_o" ]; then
      EXTRA_NEXT_ARGS+=(--owner "$_o")
    fi
  done
fi
if [ -n "$PATH_PREFIX" ]; then
  EXTRA_NEXT_ARGS+=(--path "$PATH_PREFIX")
fi
if [ -n "$FORGE_JSON" ]; then
  EXTRA_NEXT_ARGS+=(--forge-json "$FORGE_JSON")
fi
if [ -n "$PRS_JSON" ]; then
  EXTRA_NEXT_ARGS+=(--prs-json "$PRS_JSON")
fi

consecutive_failures=0
current_mode="$MODE"

ACTIVE_LENS_LABEL="${LENSES:-${LENS:-${STRATEGY:+strategy:$STRATEGY}}}"
ACTIVE_LENS_LABEL="${ACTIVE_LENS_LABEL:-bug-audit}"

for ((iter = 1; iter <= MAX_ITERATIONS; iter++)); do
  echo "=== [ralph-loop] Iteration $iter / $MAX_ITERATIONS (lens=$ACTIVE_LENS_LABEL, mode=$current_mode, ambition=${AMBITION:-default}, strategy=${STRATEGY:-default}, owner=${OWNER:-all}) ==="

  NEXT_JSON="$("${MALLET_CMD[@]}" next --mode "$current_mode" --repo "$TARGET_REPO" ${STATE_ARGS[@]+"${STATE_ARGS[@]}"} ${EXTRA_NEXT_ARGS[@]+"${EXTRA_NEXT_ARGS[@]}"} --format json)"
  ACTION="$(python3 -c 'import json,sys; print(json.loads(sys.stdin.read()).get("action", "stop"))' <<< "$NEXT_JSON")"
  SELECTED_LENS="$(python3 -c 'import json,sys; print(json.loads(sys.stdin.read()).get("lens", ""))' <<< "$NEXT_JSON")"
  echo "[ralph-loop] mallet next -> action=$ACTION, lens=$SELECTED_LENS"

  if [ "$ACTION" = "stop" ] || [ "$ACTION" = "done" ]; then
    echo "[ralph-loop] Queue exhausted or stop condition reached. Exiting cleanly."
    break
  fi

  if [ "$ACTION" = "issue_cap_reached" ]; then
    if [ "$current_mode" != "pr" ]; then
      echo "[ralph-loop] Issue cap reached; switching loop to pr mode to drain open issues."
      current_mode="pr"
      continue
    fi
    echo "[ralph-loop] Issue cap reached in pr mode with no claimable issues. Stopping cleanly."
    break
  fi

  PROMPT_FILE="$(mktemp "${TMPDIR:-/tmp}/mallet-ralph-prompt.XXXXXX.json")"
  printf '%s\n' "$NEXT_JSON" > "$PROMPT_FILE"

  if [ -n "$AGENT_CMD" ]; then
    echo "[ralph-loop] Dispatching fresh-context agent with $PROMPT_FILE"
    set +e
    # shellcheck disable=SC2086
    $AGENT_CMD "$PROMPT_FILE"
    agent_rc=$?
    set -e
    rm -f "$PROMPT_FILE"

    if [ "$agent_rc" -ne 0 ]; then
      consecutive_failures=$((consecutive_failures + 1))
      echo "[ralph-loop] Agent exited with code $agent_rc (consecutive failures: $consecutive_failures/$MAX_CONSECUTIVE_FAILURES)" >&2
      if [ "$consecutive_failures" -ge "$MAX_CONSECUTIVE_FAILURES" ]; then
        echo "[ralph-loop] Max consecutive failures reached. Aborting loop." >&2
        exit "$agent_rc"
      fi
      continue
    fi
    consecutive_failures=0
  else
    echo "[ralph-loop] AGENT_CMD not set (dry-run). Next-action payload saved to $PROMPT_FILE:"
    cat "$PROMPT_FILE"
    rm -f "$PROMPT_FILE"
    break
  fi

  # Fail-closed verifier lock check if any active locks exist
  if [ -d "$STATE_ROOT/locks" ]; then
    shopt -s nullglob
    for lockfile in "$STATE_ROOT/locks"/*.lock.json; do
      echo "[ralph-loop] Verifying lock: $lockfile"
      "${MALLET_CMD[@]}" verify-lock check "$lockfile" --repo "$TARGET_REPO" ${STATE_ARGS[@]+"${STATE_ARGS[@]}"}
    done
    shopt -u nullglob
  fi

  # Print concise cross-lens health snapshot
  "${MALLET_CMD[@]}" status --repo "$TARGET_REPO" ${STATE_ARGS[@]+"${STATE_ARGS[@]}"}
done
