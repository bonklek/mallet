#!/usr/bin/env bash
# Drop-in Ralph outer-loop runner for Mallet.
# Runs bounded, fresh-context iterations driven deterministically by `mallet next`.
#
# Usage:
#   AGENT_CMD='my-agent --prompt-file' \
#   TARGET_REPO=/path/to/repo \
#   LENS=bug-audit \
#   MAX_ITERATIONS=10 \
#   ./templates/loops/ralph-loop.sh
set -euo pipefail

TARGET_REPO="${TARGET_REPO:-$(pwd)}"
LENS="${LENS:-bug-audit}"
MODE="${MODE:-hybrid}"
MAX_ITERATIONS="${MAX_ITERATIONS:-10}"
STATE_DIR="${MALLET_STATE_DIR:-}"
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

for ((iter = 1; iter <= MAX_ITERATIONS; iter++)); do
  echo "=== [ralph-loop] Iteration $iter / $MAX_ITERATIONS (lens=$LENS, mode=$MODE) ==="

  NEXT_JSON="$("${MALLET_CMD[@]}" next --lens "$LENS" --mode "$MODE" --repo "$TARGET_REPO" "${STATE_ARGS[@]}" --format json)"
  ACTION="$(python3 -c 'import json,sys; print(json.loads(sys.stdin.read()).get("action", "stop"))' <<< "$NEXT_JSON")"
  echo "[ralph-loop] mallet next -> action=$ACTION"

  if [ "$ACTION" = "stop" ] || [ "$ACTION" = "done" ]; then
    echo "[ralph-loop] Queue exhausted or stop condition reached. Exiting cleanly."
    break
  fi

  PROMPT_FILE="$(mktemp "${TMPDIR:-/tmp}/mallet-ralph-prompt.XXXXXX.json")"
  printf '%s\n' "$NEXT_JSON" > "$PROMPT_FILE"

  if [ -n "$AGENT_CMD" ]; then
    echo "[ralph-loop] Dispatching fresh-context agent with $PROMPT_FILE"
    # shellcheck disable=SC2086
    $AGENT_CMD "$PROMPT_FILE"
  else
    echo "[ralph-loop] AGENT_CMD not set (dry-run). Next-action payload saved to $PROMPT_FILE:"
    cat "$PROMPT_FILE"
    rm -f "$PROMPT_FILE"
    break
  fi
  rm -f "$PROMPT_FILE"

  # Fail-closed verifier lock check if any active locks exist
  if [ -d "$STATE_ROOT/locks" ]; then
    shopt -s nullglob
    for lockfile in "$STATE_ROOT/locks"/*.lock.json; do
      echo "[ralph-loop] Verifying lock: $lockfile"
      "${MALLET_CMD[@]}" verify-lock check "$lockfile" --repo "$TARGET_REPO" "${STATE_ARGS[@]}"
    done
    shopt -u nullglob
  fi

  # Print concise cross-lens health snapshot
  "${MALLET_CMD[@]}" status --repo "$TARGET_REPO" "${STATE_ARGS[@]}"
done
