#!/usr/bin/env bash
# Thin-orchestrator swarm launcher for Mallet (skills/mallet-goal-loop/SKILL.md).
# Runs a compact single-pulse orientation (`mallet pulse`) and delegates disjoint
# parallel worker dispatch to `integrations/swarm/dispatch-workers.sh`.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MALLET_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
DISPATCH_SCRIPT="$SCRIPT_DIR/dispatch-workers.sh"

TARGET_REPO="${TARGET_REPO:-$(pwd)}"
STATE_DIR="${MALLET_STATE_DIR:-}"
AMBITION="${MALLET_AMBITION:-}"
STRATEGY="${MALLET_STRATEGY:-}"
WORKERS="${WORKERS:-3}"
MALLET_BIN="${MALLET_BIN:-}"
DRY_RUN=0
FORWARD_ARGS=()

usage() {
  cat <<EOF
Usage: $(basename "$0") [options]

Thin-orchestrator swarm launcher anchored on skills/mallet-goal-loop/SKILL.md:
  1. Runs a compact single-pulse orientation ('mallet pulse').
  2. Delegates disjoint parallel worker dispatch to 'dispatch-workers.sh'.

Options:
  --repo PATH            Target repository path (default: cwd or \$TARGET_REPO)
  --state-dir PATH       External mallet state dir for Zero-Pollution mode (default: \$MALLET_STATE_DIR)
  --ambition TIER        Ambition tier: conservative | standard | high | moonshot (default: \$MALLET_AMBITION)
  --strategy STRATEGY    Strategy profile: balanced | speed | hardening | modernize | cost (default: \$MALLET_STRATEGY)
  --workers N            Maximum concurrent active workers (default: 3)
  --mallet-bin PATH      Explicit path to tools/mallet.py
  --dry-run              Run mallet pulse and dispatch-workers.sh in dry-run mode without mutating state
  -h, --help             Show this help message

Any additional flags (e.g. --lens, --lenses, --mode, --path, --owner, --forge-json, --prs-json,
--lease-minutes, --max-iterations, --worker-cmd, --log-dir) are forwarded to dispatch-workers.sh.
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --repo)
      TARGET_REPO="$2"
      FORWARD_ARGS+=(--repo "$2")
      shift 2
      ;;
    --state-dir)
      STATE_DIR="$2"
      FORWARD_ARGS+=(--state-dir "$2")
      shift 2
      ;;
    --ambition)
      AMBITION="$2"
      FORWARD_ARGS+=(--ambition "$2")
      shift 2
      ;;
    --strategy)
      STRATEGY="$2"
      FORWARD_ARGS+=(--strategy "$2")
      shift 2
      ;;
    --workers)
      WORKERS="$2"
      FORWARD_ARGS+=(--workers "$2")
      shift 2
      ;;
    --mallet-bin)
      MALLET_BIN="$2"
      FORWARD_ARGS+=(--mallet-bin "$2")
      shift 2
      ;;
    --dry-run)
      DRY_RUN=1
      FORWARD_ARGS+=(--dry-run)
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      FORWARD_ARGS+=("$1")
      shift
      ;;
  esac
done

# Resolve mallet CLI
if [ -n "$MALLET_BIN" ] && [ -f "$MALLET_BIN" ]; then
  MALLET_CMD=(python3 "$MALLET_BIN")
elif command -v mallet >/dev/null 2>&1; then
  MALLET_CMD=(mallet)
elif [ -f "$MALLET_ROOT/tools/mallet.py" ]; then
  MALLET_CMD=(python3 "$MALLET_ROOT/tools/mallet.py")
else
  echo "[mallet-swarm-loop] mallet CLI not found (install mallet, or pass --mallet-bin /path/to/tools/mallet.py)." >&2
  exit 1
fi

TARGET_REPO="$(cd "$TARGET_REPO" && pwd)"

PULSE_ARGS=(pulse --repo "$TARGET_REPO" --max-active-workers "$WORKERS")
if [ -n "$STATE_DIR" ]; then
  PULSE_ARGS+=(--state-dir "$STATE_DIR")
fi
if [ -n "$AMBITION" ]; then
  PULSE_ARGS+=(--ambition "$AMBITION")
fi
if [ -n "$STRATEGY" ]; then
  PULSE_ARGS+=(--strategy "$STRATEGY")
fi

echo "=== [mallet-swarm-loop] Thin-Orchestrator Goal Loop (protocol: skills/mallet-goal-loop/SKILL.md) ==="
echo "[mallet-swarm-loop] Running single-pulse orientation: mallet pulse + mallet goal step"
"${MALLET_CMD[@]}" "${PULSE_ARGS[@]}"

STEP_ARGS=(goal step --repo "$TARGET_REPO" --max-workers "$WORKERS")
if [ -n "$STATE_DIR" ]; then
  STEP_ARGS+=(--state-dir "$STATE_DIR")
fi
"${MALLET_CMD[@]}" "${STEP_ARGS[@]}"

if [ "$DRY_RUN" -eq 1 ]; then
  echo "[mallet-swarm-loop] --dry-run enabled; delegating dry-run plan to dispatch-workers.sh"
fi

exec "$DISPATCH_SCRIPT" ${FORWARD_ARGS[@]+"${FORWARD_ARGS[@]}"}
