#!/usr/bin/env bash
# Zero-dependency binary/bundle size & peak RSS benchmark template for `mallet-size-mem-grind`.
# Emits JSON compatible with `mallet verify-lock compare` and prints the median value.
#
# Usage:
#   # Measure total byte size of a file or directory (e.g. dist/ bundle or compiled binary):
#   ./size-mem-bench.sh --mode size --target path/to/artifact [--runs 5] [--out samples.json]
#
#   # Measure gzipped byte size of a file:
#   ./size-mem-bench.sh --mode gzip --target path/to/bundle.js [--runs 5] [--out samples.json]
#
#   # Measure peak RSS (KiB) of a command across N runs:
#   ./size-mem-bench.sh --mode rss --cmd "python3 -c 'x = [0] * 1000000'" [--runs 5] [--out samples.json]
set -euo pipefail

MODE=""
TARGET=""
CMD=""
RUNS=5
OUT_PATH=""

while [ "$#" -gt 0 ]; do
  case "$1" in
    --mode)
      MODE="${2:?missing value for --mode}"
      shift 2
      ;;
    --target)
      TARGET="${2:?missing value for --target}"
      shift 2
      ;;
    --cmd)
      CMD="${2:?missing value for --cmd}"
      shift 2
      ;;
    --runs)
      RUNS="${2:?missing value for --runs}"
      shift 2
      ;;
    --out)
      OUT_PATH="${2:?missing value for --out}"
      shift 2
      ;;
    -h|--help)
      sed -n '2,14p' "$0"
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 2
      ;;
  esac
done

if [ -z "$MODE" ]; then
  echo "ERROR: --mode (size|gzip|rss) is required." >&2
  exit 2
fi

python3 - "$MODE" "$TARGET" "$CMD" "$RUNS" "$OUT_PATH" <<'PYEOF'
import gzip
import json
import os
import resource
import statistics
import subprocess
import sys
from pathlib import Path

mode, target_str, cmd_str, runs_str, out_str = sys.argv[1:6]
runs = int(runs_str)
if runs < 1:
    print("ERROR: --runs must be >= 1", file=sys.stderr)
    sys.exit(2)


def dir_size_bytes(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    total = 0
    for root, _, files in os.walk(path):
        for name in files:
            p = Path(root) / name
            if p.is_file() and not p.is_symlink():
                total += p.stat().st_size
    return total


samples: list[float] = []

if mode == "size":
    if not target_str:
        print("ERROR: --target is required for --mode size", file=sys.stderr)
        sys.exit(2)
    target = Path(target_str)
    if not target.exists():
        print(f"ERROR: target not found: {target}", file=sys.stderr)
        sys.exit(1)
    metric = "artifact_bytes"
    for _ in range(runs):
        samples.append(float(dir_size_bytes(target)))

elif mode == "gzip":
    if not target_str:
        print("ERROR: --target is required for --mode gzip", file=sys.stderr)
        sys.exit(2)
    target = Path(target_str)
    if not target.is_file():
        print(f"ERROR: --mode gzip requires an existing file, got: {target}", file=sys.stderr)
        sys.exit(1)
    metric = "gzip_bytes"
    raw = target.read_bytes()
    for _ in range(runs):
        samples.append(float(len(gzip.compress(raw, compresslevel=9, mtime=0))))

elif mode == "rss":
    if not cmd_str:
        print("ERROR: --cmd is required for --mode rss", file=sys.stderr)
        sys.exit(2)
    metric = "peak_rss_kib"
    is_darwin = sys.platform == "darwin"
    for _ in range(runs):
        # Measure each child in an isolated Python subprocess so ru_maxrss reflects only this run.
        probe = (
            "import resource, subprocess, sys; "
            "r = subprocess.run(sys.argv[1], shell=True); "
            "rss = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss; "
            "print(rss); "
            "sys.exit(r.returncode)"
        )
        proc = subprocess.run(
            [sys.executable, "-c", probe, cmd_str],
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            print(f"ERROR: benchmark command failed (rc={proc.returncode}): {proc.stderr}", file=sys.stderr)
            sys.exit(proc.returncode)
        raw_rss = float(proc.stdout.strip().splitlines()[-1])
        # macOS ru_maxrss is in bytes; Linux ru_maxrss is in KiB.
        rss_kib = round(raw_rss / 1024.0, 2) if is_darwin else round(raw_rss, 2)
        samples.append(rss_kib)
else:
    print(f"ERROR: unsupported --mode {mode!r}; choose size, gzip, or rss", file=sys.stderr)
    sys.exit(2)

median_val = round(statistics.median(samples), 4)
payload = {
    "metric": metric,
    "direction": "minimize",
    "samples": samples,
    "median": median_val,
}

if out_str:
    out_path = Path(out_str)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

print(json.dumps(payload, indent=2))
PYEOF
