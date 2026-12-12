#!/usr/bin/env bash
# Drop-in git pre-push hook for out-of-band Mallet invariant verification.
# Install: cp <mallet>/templates/ci/pre-push-mallet.sh .git/hooks/pre-push && chmod +x .git/hooks/pre-push
set -euo pipefail

REPO_ROOT="$(git rev-parse --show-toplevel)"
STATE_DIR="${MALLET_STATE_DIR:-$REPO_ROOT/.mallet}"

if command -v mallet >/dev/null 2>&1; then
  MALLET_CMD=(mallet)
elif [ -n "${MALLET_BIN:-}" ] && [ -f "$MALLET_BIN" ]; then
  MALLET_CMD=(python3 "$MALLET_BIN")
else
  echo "[mallet pre-push] mallet CLI not found in PATH (set MALLET_BIN=/path/to/tools/mallet.py or pip install -e <mallet>)." >&2
  exit 1
fi

# 1. Fail-closed verification of all active verifier locks
if [ -d "$STATE_DIR/locks" ]; then
  shopt -s nullglob
  for lockfile in "$STATE_DIR/locks"/*.lock.json; do
    echo "[mallet pre-push] Checking verifier lock: $lockfile"
    "${MALLET_CMD[@]}" verify-lock check "$lockfile" --repo "$REPO_ROOT" --state-dir "$STATE_DIR"
  done
  shopt -u nullglob
fi

# 2. Warn (non-blocking) if dead_ends[] became stale after watched files changed
if [ -d "$STATE_DIR/research" ]; then
  if ! "${MALLET_CMD[@]}" research check-stale --max-age-days 90 --repo "$REPO_ROOT" --state-dir "$STATE_DIR" >/dev/null; then
    echo "[mallet pre-push] Warning: stale dead_ends[] detected. Run 'mallet research check-stale' to review." >&2
  fi
fi

# 3. Print concise status summary
"${MALLET_CMD[@]}" status --repo "$REPO_ROOT" --state-dir "$STATE_DIR"
