#!/usr/bin/env bash
# Drop-in parallel multi-worker dispatcher for Mallet.
# Runs `mallet scan --format json` and `mallet issue list --format json`, partitions disjoint
# `--path` subtrees across N parallel workers, claims matching claimable issues (JSON & Markdown,
# P0 > P1 > P2) with `mallet issue claim --worker worker-$i` leases, runs `mallet next --format json`
# per partition, and dispatches workers with Zero-Pollution `--state-dir`.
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
WORKERS="${WORKERS:-3}"
LEASE_MINUTES="${LEASE_MINUTES:-60}"
MAX_ITERATIONS="${MAX_ITERATIONS:-5}"
STATE_DIR="${MALLET_STATE_DIR:-}"
FORGE_JSON="${FORGE_JSON:-}"
PRS_JSON="${PRS_JSON:-}"
WORKER_CMD="${WORKER_CMD:-$MALLET_ROOT/integrations/claude-code/run-mallet-ralph.sh}"
LOG_DIR="${LOG_DIR:-}"
MALLET_BIN="${MALLET_BIN:-}"
DRY_RUN=0
EXPLICIT_PATHS=()
OWNERS=()

usage() {
  cat <<EOF
Usage: $(basename "$0") [options]

Parallel multi-worker dispatcher for Mallet:
  1. Runs 'mallet scan --format json' to discover actionable files.
  2. Partitions disjoint '--path' subtrees across N workers (worker-1 .. worker-N).
  3. Claims matching local issue JSONs via 'mallet issue claim --worker worker-\$i'.
  4. Runs 'mallet next --format json' per worker and launches N parallel workers.

Options:
  --repo PATH            Target repository path (default: cwd or \$TARGET_REPO)
  --lens LENS            Mallet audit lens (default: bug-audit or \$LENS)
  --lenses LENSES        Comma-separated lens rotation queue (first lens partitions scan; forwarded to workers)
  --min-lens-version N   Minimum lens_version required (forwarded to mallet scan, next, and workers)
  --ambition TIER        Ambition tier: conservative | standard | high | moonshot (default: \$MALLET_AMBITION)
  --strategy STRATEGY    Strategy profile: balanced | speed | hardening | modernize | cost (default: \$MALLET_STRATEGY)
  --owner HANDLE         CODEOWNERS handle to scope files (repeatable; fallback: \$MALLET_OWNER)
  --mode MODE            Routing mode: hybrid | pr | issue-only (default: hybrid)
  --workers N            Number of parallel workers (default: 3)
  --path PREFIX          Explicit disjoint subtree prefix (repeatable; auto-partitioned if omitted)
  --state-dir PATH       External mallet state dir for Zero-Pollution mode (default: \$MALLET_STATE_DIR)
  --lease-minutes N      Issue claim lease TTL in minutes (default: 60)
  --max-iterations N     Max iterations forwarded to each worker runner (default: 5)
  --forge-json PATH      JSON snapshot of live forge issues (forwarded to mallet next)
  --prs-json PATH        JSON snapshot of live open PRs (forwarded to mallet issue claim & next)
  --worker-cmd PATH      Worker runner script/command (default: integrations/claude-code/run-mallet-ralph.sh)
  --log-dir PATH         Directory for per-worker logs (default: temporary directory)
  --mallet-bin PATH      Explicit path to tools/mallet.py
  --dry-run              Compute partitions, show claim & next plans, do not mutate state or launch live agents
  -h, --help             Show this help message
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --repo)           TARGET_REPO="$2"; shift 2 ;;
    --lens)           LENS="$2"; shift 2 ;;
    --lenses)           LENSES="$2"; shift 2 ;;
    --min-lens-version) MIN_LENS_VERSION="$2"; shift 2 ;;
    --ambition)         AMBITION="$2"; shift 2 ;;
    --strategy)         STRATEGY="$2"; shift 2 ;;
    --owner)            OWNERS+=("$2"); shift 2 ;;
    --mode)             MODE="$2"; shift 2 ;;
    --workers)        WORKERS="$2"; shift 2 ;;
    --path)           EXPLICIT_PATHS+=("$2"); shift 2 ;;
    --state-dir)      STATE_DIR="$2"; shift 2 ;;
    --lease-minutes)  LEASE_MINUTES="$2"; shift 2 ;;
    --max-iterations) MAX_ITERATIONS="$2"; shift 2 ;;
    --forge-json)     FORGE_JSON="$2"; shift 2 ;;
    --prs-json)       PRS_JSON="$2"; shift 2 ;;
    --worker-cmd)     WORKER_CMD="$2"; shift 2 ;;
    --log-dir)        LOG_DIR="$2"; shift 2 ;;
    --mallet-bin)     MALLET_BIN="$2"; shift 2 ;;
    --dry-run)        DRY_RUN=1; shift ;;
    -h|--help)        usage; exit 0 ;;
    *)
      echo "[mallet-swarm] Unknown argument: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

case "$MODE" in
  hybrid|pr|issue-only) ;;
  *)
    echo "[mallet-swarm] Invalid --mode '$MODE' (expected: hybrid | pr | issue-only)." >&2
    exit 2
    ;;
esac

if [ -n "$AMBITION" ]; then
  case "$AMBITION" in
    conservative|standard|high|moonshot) ;;
    *)
      echo "[mallet-swarm] Invalid --ambition '$AMBITION' (expected: conservative | standard | high | moonshot)." >&2
      exit 2
      ;;
  esac
fi

if [ -n "$STRATEGY" ]; then
  case "$STRATEGY" in
    balanced|speed|hardening|modernize|cost) ;;
    *)
      echo "[mallet-swarm] Invalid --strategy '$STRATEGY' (expected: balanced | speed | hardening | modernize | cost)." >&2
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

if ! [[ "$WORKERS" =~ ^[0-9]+$ ]] || [ "$WORKERS" -lt 1 ]; then
  echo "[mallet-swarm] --workers must be a positive integer (got: $WORKERS)." >&2
  exit 2
fi

if ! [[ "$LEASE_MINUTES" =~ ^[0-9]+$ ]] || [ "$LEASE_MINUTES" -lt 1 ]; then
  echo "[mallet-swarm] --lease-minutes must be a positive integer (got: $LEASE_MINUTES)." >&2
  exit 2
fi

# Resolve mallet CLI
if [ -n "$MALLET_BIN" ] && [ -f "$MALLET_BIN" ]; then
  MALLET_CMD=(python3 "$MALLET_BIN")
elif command -v mallet >/dev/null 2>&1; then
  MALLET_CMD=(mallet)
elif [ -f "$MALLET_ROOT/tools/mallet.py" ]; then
  MALLET_CMD=(python3 "$MALLET_ROOT/tools/mallet.py")
else
  echo "[mallet-swarm] mallet CLI not found (install mallet, or pass --mallet-bin /path/to/tools/mallet.py)." >&2
  exit 1
fi

TARGET_REPO="$(cd "$TARGET_REPO" && pwd)"

STATE_ARGS=()
STATE_ROOT="$TARGET_REPO/.mallet"
if [ -n "$STATE_DIR" ]; then
  STATE_ARGS=(--state-dir "$STATE_DIR")
  STATE_ROOT="$STATE_DIR"
fi

TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/mallet-swarm.XXXXXX")"
cleanup() {
  rm -rf "$TMP_DIR"
}
trap cleanup EXIT

if [ -n "$LOG_DIR" ]; then
  mkdir -p "$LOG_DIR"
  RUN_LOG_DIR="$LOG_DIR"
else
  RUN_LOG_DIR="$TMP_DIR/logs"
  mkdir -p "$RUN_LOG_DIR"
fi

SCAN_JSON_FILE="$TMP_DIR/scan.json"
ISSUES_JSON_FILE="$TMP_DIR/issues.json"
PLAN_JSON_FILE="$TMP_DIR/plan.json"

# Preflight environment & repository readiness check
echo "=== [mallet-swarm] Preflight: mallet doctor (repo=$TARGET_REPO) ==="
"${MALLET_CMD[@]}" doctor --repo "$TARGET_REPO" ${STATE_ARGS[@]+"${STATE_ARGS[@]}"}

SCAN_LENS="${LENS:-bug-audit}"
if [ -n "$LENSES" ]; then
  SCAN_LENS="$(python3 -c 'import sys; parts=[p.strip() for p in sys.argv[1].split(",") if p.strip()]; print(parts[0] if parts else "bug-audit")' "$LENSES")"
elif [ -z "$LENS" ] && [ -n "$STRATEGY" ]; then
  PROBE_JSON="$("${MALLET_CMD[@]}" next --mode "$MODE" --strategy "$STRATEGY" --repo "$TARGET_REPO" ${STATE_ARGS[@]+"${STATE_ARGS[@]}"} --format json 2>/dev/null || true)"
  if [ -n "$PROBE_JSON" ]; then
    SCAN_LENS="$(python3 -c 'import json,sys
try:
    d = json.loads(sys.stdin.read())
    prio = (d.get("ambition_policy") or {}).get("prioritize_lenses") or []
    lens = d.get("lens") or ""
    if prio:
        print(prio[0])
    elif lens and lens != "autocritique":
        print(lens)
    else:
        print("bug-audit")
except Exception:
    print("bug-audit")
' <<< "$PROBE_JSON")"
  fi
fi
ACTIVE_LENS_LABEL="${LENSES:-${LENS:-${STRATEGY:+strategy:$STRATEGY}}}"
ACTIVE_LENS_LABEL="${ACTIVE_LENS_LABEL:-bug-audit}"

echo "=== [mallet-swarm] Scanning repo=$TARGET_REPO (lens=$ACTIVE_LENS_LABEL, scan_lens=$SCAN_LENS, workers=$WORKERS, mode=$MODE) ==="

SCAN_EXTRA_ARGS=()
if [ -n "$MIN_LENS_VERSION" ]; then
  SCAN_EXTRA_ARGS+=(--min-lens-version "$MIN_LENS_VERSION")
fi

"${MALLET_CMD[@]}" scan \
  --lens "$SCAN_LENS" \
  --repo "$TARGET_REPO" \
  ${STATE_ARGS[@]+"${STATE_ARGS[@]}"} \
  ${SCAN_EXTRA_ARGS[@]+"${SCAN_EXTRA_ARGS[@]}"} \
  --format json > "$SCAN_JSON_FILE"

ISSUE_LIST_ARGS=(issue list --repo "$TARGET_REPO")
if [ "${#STATE_ARGS[@]}" -gt 0 ]; then
  ISSUE_LIST_ARGS+=("${STATE_ARGS[@]}")
fi
if [ -n "$FORGE_JSON" ]; then
  ISSUE_LIST_ARGS+=(--forge-json "$FORGE_JSON")
fi
if [ -n "$PRS_JSON" ]; then
  ISSUE_LIST_ARGS+=(--prs-json "$PRS_JSON")
fi
ISSUE_LIST_ARGS+=(--format json)

"${MALLET_CMD[@]}" "${ISSUE_LIST_ARGS[@]}" > "$ISSUES_JSON_FILE"

# Partition disjoint --path subtrees and match prioritized claimable issues to workers
EXPLICIT_PATHS_FILE="$TMP_DIR/explicit_paths.txt"
: > "$EXPLICIT_PATHS_FILE"
if [ "${#EXPLICIT_PATHS[@]}" -gt 0 ]; then
  for p in "${EXPLICIT_PATHS[@]}"; do
    printf '%s\n' "$p" >> "$EXPLICIT_PATHS_FILE"
  done
fi

python3 - "$SCAN_JSON_FILE" "$EXPLICIT_PATHS_FILE" "$ISSUES_JSON_FILE" "$WORKERS" "$PLAN_JSON_FILE" <<'PYEOF'
import json
import sys
from collections import defaultdict
from pathlib import Path

scan_path, explicit_file, issues_json_path, workers_str, plan_out = sys.argv[1:6]
num_workers = int(workers_str)

scan = json.loads(Path(scan_path).read_text(encoding="utf-8"))
issue_queue = json.loads(Path(issues_json_path).read_text(encoding="utf-8"))
files = scan.get("files") or []
explicit_paths = [
    line.strip()
    for line in Path(explicit_file).read_text(encoding="utf-8").splitlines()
    if line.strip()
]

# Build weighted subtree units (disjoint prefixes)
subtree_counts: dict[str, int] = defaultdict(int)
if explicit_paths:
    for prefix in explicit_paths:
        norm = prefix.rstrip("/")
        count = sum(1 for f in files if f["path"] == norm or f["path"].startswith(norm + "/"))
        subtree_counts[prefix] = max(count, 1)
else:
    for item in files:
        rel = item["path"]
        top = rel.split("/", 1)[0] + "/" if "/" in rel else rel
        subtree_counts[top] += 1

# Greedy largest-first bin-packing into disjoint worker buckets
sorted_subtrees = sorted(subtree_counts.items(), key=lambda kv: (-kv[1], kv[0]))
active_workers = min(num_workers, len(sorted_subtrees)) if sorted_subtrees else 0
buckets: list[dict] = [
    {"worker": f"worker-{i + 1}", "paths": [], "file_count": 0, "issues": []}
    for i in range(active_workers)
]

for prefix, count in sorted_subtrees:
    target_bucket = min(buckets, key=lambda b: (b["file_count"], len(b["paths"]), b["worker"]))
    target_bucket["paths"].append(prefix)
    target_bucket["file_count"] += count

# Assign prioritized claimable issues (JSON, Markdown, or forge) from `mallet issue list`
# Preserves P0 > P1 > P2 ordering and excludes active leases, PR-linked, closed, and open-PR collisions.
claimable_issues = issue_queue.get("claimable") or []
if buckets:
    for item in claimable_issues:
        scope_files = item.get("scope_files") or []
        entry = {
            "source": item.get("source", "local"),
            "path": item.get("path", ""),
            "abs_path": item.get("abs_path") or "",
            "queue_state": item.get("queue_state", "unclaimed"),
            "priority": item.get("priority", ""),
        }
        matched = False
        for bucket in buckets:
            for sf in scope_files:
                if any(sf == p.rstrip("/") or sf.startswith(p.rstrip("/") + "/") for p in bucket["paths"]):
                    bucket["issues"].append(entry)
                    matched = True
                    break
            if matched:
                break
        if not matched:
            least = min(buckets, key=lambda b: (len(b["issues"]), b["file_count"], b["worker"]))
            least["issues"].append(entry)

plan = {
    "total_actionable": len(files),
    "claimable_issues": len(claimable_issues),
    "requested_workers": num_workers,
    "active_workers": active_workers,
    "buckets": buckets,
}
Path(plan_out).write_text(json.dumps(plan, indent=2) + "\n", encoding="utf-8")
PYEOF

ACTIVE_WORKERS="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["active_workers"])' "$PLAN_JSON_FILE")"
TOTAL_ACTIONABLE="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["total_actionable"])' "$PLAN_JSON_FILE")"
CLAIMABLE_ISSUES="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["claimable_issues"])' "$PLAN_JSON_FILE")"

echo "[mallet-swarm] Actionable files: $TOTAL_ACTIONABLE | Claimable issues: $CLAIMABLE_ISSUES | Active disjoint partitions: $ACTIVE_WORKERS / $WORKERS"

if [ "$ACTIVE_WORKERS" -eq 0 ]; then
  echo "[mallet-swarm] No actionable files found for lens '$LENS'. Exiting cleanly."
  exit 0
fi

WORKER_PIDS=()
WORKER_NAMES=()
WORKER_LOGS=()

for ((idx = 0; idx < ACTIVE_WORKERS; idx++)); do
  WORKER_NAME="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["buckets"][int(sys.argv[2])]["worker"])' "$PLAN_JSON_FILE" "$idx")"
  FILE_COUNT="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["buckets"][int(sys.argv[2])]["file_count"])' "$PLAN_JSON_FILE" "$idx")"

  # Read disjoint --path entries for this worker (bash 3.2 safe)
  PATH_ARGS=()
  PATH_LIST_STR=""
  while IFS= read -r p; do
    [ -n "$p" ] || continue
    PATH_ARGS+=(--path "$p")
    PATH_LIST_STR="${PATH_LIST_STR:+$PATH_LIST_STR, }$p"
  done < <(python3 -c 'import json,sys
for p in json.load(open(sys.argv[1]))["buckets"][int(sys.argv[2])]["paths"]:
    print(p)
' "$PLAN_JSON_FILE" "$idx")

  echo "--- [mallet-swarm] $WORKER_NAME (files=$FILE_COUNT, paths=[$PATH_LIST_STR]) ---"

  # Handle prioritized claimable issue leases for this worker (from `mallet issue list`)
  while IFS=$'\t' read -r issue_source issue_abs issue_ref issue_state issue_prio; do
    [ -n "$issue_ref" ] || continue
    if [ -z "$issue_abs" ]; then
      echo "[mallet-swarm] ($WORKER_NAME) Matched claimable forge issue (${issue_prio:-UNRATED}, $issue_state): $issue_ref"
      continue
    fi
    CLAIM_ARGS=(issue claim "$issue_abs" --worker "$WORKER_NAME" --lease-minutes "$LEASE_MINUTES" --repo "$TARGET_REPO")
    if [ "${#STATE_ARGS[@]}" -gt 0 ]; then
      CLAIM_ARGS+=("${STATE_ARGS[@]}")
    fi
    if [ "$issue_state" = "lease_expired" ]; then
      CLAIM_ARGS+=(--force-expired)
    fi
    if [ -n "$PRS_JSON" ]; then
      CLAIM_ARGS+=(--prs-json "$PRS_JSON")
    fi

    if [ "$DRY_RUN" -eq 1 ]; then
      echo "[mallet-swarm] ($WORKER_NAME dry-run) Would claim issue (${issue_prio:-UNRATED}, $issue_state):"
      echo "  ${MALLET_CMD[*]} ${CLAIM_ARGS[*]}"
    else
      echo "[mallet-swarm] ($WORKER_NAME) Claiming issue lease (${issue_prio:-UNRATED}, $issue_state): $issue_abs"
      if ! "${MALLET_CMD[@]}" "${CLAIM_ARGS[@]}"; then
        echo "[mallet-swarm] ($WORKER_NAME) Skipping issue (lease held or open-PR collision): $issue_abs" >&2
      fi
    fi
  done < <(python3 -c 'import json,sys
for it in json.load(open(sys.argv[1]))["buckets"][int(sys.argv[2])]["issues"]:
    print("\t".join([
        it.get("source", "local"),
        it.get("abs_path", ""),
        it.get("path", ""),
        it.get("queue_state", "unclaimed"),
        it.get("priority", ""),
    ]))
' "$PLAN_JSON_FILE" "$idx")

  # Query scoped `mallet next --format json` for this worker's disjoint partition
  NEXT_ARGS=(next --mode "$MODE" --repo "$TARGET_REPO")
  if [ -n "$LENSES" ]; then
    NEXT_ARGS+=(--lenses "$LENSES")
  elif [ -n "$LENS" ]; then
    NEXT_ARGS+=(--lens "$LENS")
  elif [ -z "$STRATEGY" ]; then
    NEXT_ARGS+=(--lens "bug-audit")
  fi
  if [ -n "$MIN_LENS_VERSION" ]; then
    NEXT_ARGS+=(--min-lens-version "$MIN_LENS_VERSION")
  fi
  if [ -n "$AMBITION" ]; then
    NEXT_ARGS+=(--ambition "$AMBITION")
  fi
  if [ -n "$STRATEGY" ]; then
    NEXT_ARGS+=(--strategy "$STRATEGY")
  fi
  if [ "${#STATE_ARGS[@]}" -gt 0 ]; then
    NEXT_ARGS+=("${STATE_ARGS[@]}")
  fi
  NEXT_ARGS+=(${PATH_ARGS[@]+"${PATH_ARGS[@]}"})
  if [ "${#OWNERS[@]}" -gt 0 ]; then
    for o in "${OWNERS[@]}"; do
      NEXT_ARGS+=(--owner "$o")
    done
  fi
  if [ -n "$FORGE_JSON" ]; then
    NEXT_ARGS+=(--forge-json "$FORGE_JSON")
  fi
  if [ -n "$PRS_JSON" ]; then
    NEXT_ARGS+=(--prs-json "$PRS_JSON")
  fi
  NEXT_ARGS+=(--format json)

  WORKER_NEXT_JSON="$TMP_DIR/next-$WORKER_NAME.json"
  "${MALLET_CMD[@]}" "${NEXT_ARGS[@]}" > "$WORKER_NEXT_JSON"

  W_ACTION="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("action", "stop"))' "$WORKER_NEXT_JSON")"
  W_LENS="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("lens", ""))' "$WORKER_NEXT_JSON")"
  W_REASON="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("reason", ""))' "$WORKER_NEXT_JSON")"
  echo "[mallet-swarm] ($WORKER_NAME) mallet next -> action=$W_ACTION, lens=$W_LENS ($W_REASON)"

  if [ "$W_ACTION" = "stop" ] || [ "$W_ACTION" = "done" ] || [ "$W_ACTION" = "issue_cap_reached" ]; then
    echo "[mallet-swarm] ($WORKER_NAME) Nothing to dispatch (action=$W_ACTION)."
    continue
  fi

  # Build worker launch arguments (compatible with run-mallet-ralph.sh and custom wrappers)
  LAUNCH_ARGS=(
    --repo "$TARGET_REPO"
    --mode "$MODE"
    --max-iterations "$MAX_ITERATIONS"
    --worker-id "$WORKER_NAME"
  )
  if [ -n "$LENSES" ]; then
    LAUNCH_ARGS+=(--lenses "$LENSES")
  elif [ -n "$LENS" ]; then
    LAUNCH_ARGS+=(--lens "$LENS")
  elif [ -z "$STRATEGY" ]; then
    LAUNCH_ARGS+=(--lens "bug-audit")
  fi
  if [ -n "$MIN_LENS_VERSION" ]; then
    LAUNCH_ARGS+=(--min-lens-version "$MIN_LENS_VERSION")
  fi
  if [ -n "$AMBITION" ]; then
    LAUNCH_ARGS+=(--ambition "$AMBITION")
  fi
  if [ -n "$STRATEGY" ]; then
    LAUNCH_ARGS+=(--strategy "$STRATEGY")
  fi
  if [ -n "$STATE_DIR" ]; then
    LAUNCH_ARGS+=(--state-dir "$STATE_DIR")
  fi
  if [ -n "$FORGE_JSON" ]; then
    LAUNCH_ARGS+=(--forge-json "$FORGE_JSON")
  fi
  if [ -n "$PRS_JSON" ]; then
    LAUNCH_ARGS+=(--prs-json "$PRS_JSON")
  fi
  if [ -n "$MALLET_BIN" ]; then
    LAUNCH_ARGS+=(--mallet-bin "$MALLET_BIN")
  fi
  LAUNCH_ARGS+=(${PATH_ARGS[@]+"${PATH_ARGS[@]}"})
  if [ "${#OWNERS[@]}" -gt 0 ]; then
    for o in "${OWNERS[@]}"; do
      LAUNCH_ARGS+=(--owner "$o")
    done
  fi

  if [ "$DRY_RUN" -eq 1 ]; then
    echo "[mallet-swarm] ($WORKER_NAME dry-run) Would launch parallel worker:"
    echo "  $WORKER_CMD ${LAUNCH_ARGS[*]}"
    continue
  fi

  if [ ! -x "$WORKER_CMD" ] && ! command -v "$WORKER_CMD" >/dev/null 2>&1; then
    echo "[mallet-swarm] Worker command is not executable: $WORKER_CMD" >&2
    exit 1
  fi

  W_LOG="$RUN_LOG_DIR/$WORKER_NAME.log"
  echo "[mallet-swarm] Launching $WORKER_NAME in background (log: $W_LOG)..."
  (
    "$WORKER_CMD" "${LAUNCH_ARGS[@]}"
  ) > "$W_LOG" 2>&1 &
  WORKER_PIDS+=("$!")
  WORKER_NAMES+=("$WORKER_NAME")
  WORKER_LOGS+=("$W_LOG")
done

if [ "$DRY_RUN" -eq 1 ]; then
  echo "[mallet-swarm] Dry-run complete (no leases mutated, no workers launched)."
  exit 0
fi

# Wait for all parallel workers and report exit codes
FAILURES=0
for ((i = 0; i < ${#WORKER_PIDS[@]}; i++)); do
  pid="${WORKER_PIDS[$i]}"
  name="${WORKER_NAMES[$i]}"
  log="${WORKER_LOGS[$i]}"
  if wait "$pid"; then
    echo "[mallet-swarm] $name finished cleanly (exit 0). Log: $log"
  else
    rc=$?
    echo "[mallet-swarm] $name FAILED (exit $rc). Tail of $log:" >&2
    tail -n 20 "$log" >&2 || true
    FAILURES=$((FAILURES + 1))
  fi
done

if [ "$FAILURES" -gt 0 ]; then
  echo "[mallet-swarm] Completed with $FAILURES failed worker(s)." >&2
  exit 1
fi

echo "[mallet-swarm] All ${#WORKER_PIDS[@]} worker(s) completed successfully."
