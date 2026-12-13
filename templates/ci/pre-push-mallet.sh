#!/usr/bin/env bash
# Drop-in git pre-push hook for out-of-band Mallet invariant verification.
# Install: cp <mallet>/templates/ci/pre-push-mallet.sh .git/hooks/pre-push && chmod +x .git/hooks/pre-push
set -euo pipefail

REPO_ROOT="$(git rev-parse --show-toplevel)"
STATE_DIR="${MALLET_STATE_DIR:-$REPO_ROOT/.mallet}"

if [ -n "${MALLET_BIN:-}" ] && [ -f "$MALLET_BIN" ]; then
  MALLET_CMD=(python3 "$MALLET_BIN")
elif command -v mallet >/dev/null 2>&1; then
  MALLET_CMD=(mallet)
else
  echo "[mallet pre-push] mallet CLI not found in PATH (set MALLET_BIN=/path/to/tools/mallet.py or pip install -e <mallet>)." >&2
  exit 1
fi

# 1. Fail-closed verification of active / required verifier locks
if [ -n "${MALLET_REQUIRED_LOCKS:-}" ]; then
  REQ_ARGS=()
  IFS=',' read -r -a _raw_locks <<< "$MALLET_REQUIRED_LOCKS"
  for _raw_id in "${_raw_locks[@]}"; do
    _trimmed="${_raw_id#"${_raw_id%%[![:space:]]*}"}"
    _trimmed="${_trimmed%"${_trimmed##*[![:space:]]}"}"
    if [ -n "$_trimmed" ]; then
      REQ_ARGS+=(--require-lock "$_trimmed")
    fi
  done
  if [ "${#REQ_ARGS[@]}" -gt 0 ]; then
    echo "[mallet pre-push] Enforcing required verifier locks: $MALLET_REQUIRED_LOCKS"
    "${MALLET_CMD[@]}" verify-lock check-all --strict "${REQ_ARGS[@]}" --repo "$REPO_ROOT" --state-dir "$STATE_DIR"
  fi
elif [ -d "$STATE_DIR/locks" ]; then
  shopt -s nullglob
  for lockfile in "$STATE_DIR/locks"/*.lock.json; do
    echo "[mallet pre-push] Checking verifier lock: $lockfile"
    "${MALLET_CMD[@]}" verify-lock check "$lockfile" --repo "$REPO_ROOT" --state-dir "$STATE_DIR"
  done
  shopt -u nullglob
fi

# 2. Commit-trailer privacy guard: block Mallet-Audited-Manifest trailers leaking local home paths
if git rev-parse --verify HEAD >/dev/null 2>&1; then
  if git rev-parse --abbrev-ref --symbolic-full-name '@{u}' >/dev/null 2>&1; then
    LOG_RANGE="@{u}..HEAD"
  elif git rev-parse --verify HEAD~5 >/dev/null 2>&1; then
    LOG_RANGE="HEAD~5..HEAD"
  else
    LOG_RANGE="HEAD"
  fi

  LEAKED_TRAILERS="$(
    git log --format=%B "$LOG_RANGE" \
      | grep -Ei '^[[:space:]]*Mallet-Audited-Manifest:[[:space:]]*.*(/Users/|/home/|[A-Za-z]:[/\\]Users[/\\])' \
      || true
  )"
  if [ -n "$LEAKED_TRAILERS" ]; then
    echo "[mallet pre-push] ERROR: Outgoing commit trailer leaks a local home path:" >&2
    printf '%s\n' "$LEAKED_TRAILERS" >&2
    echo "[mallet pre-push] Rewrite Mallet-Audited-Manifest trailers to use portable state:// URIs (e.g. state://audits/<file>.json)." >&2
    exit 1
  fi
fi

# 3. Warn (non-blocking) if dead_ends[] became stale after watched files changed
if [ -d "$STATE_DIR/research" ]; then
  if ! "${MALLET_CMD[@]}" research check-stale --max-age-days 90 --repo "$REPO_ROOT" --state-dir "$STATE_DIR" >/dev/null; then
    echo "[mallet pre-push] Warning: stale dead_ends[] detected. Run 'mallet research check-stale' to review." >&2
  fi
fi

# 4. Print concise status summary
"${MALLET_CMD[@]}" status --repo "$REPO_ROOT" --state-dir "$STATE_DIR"
