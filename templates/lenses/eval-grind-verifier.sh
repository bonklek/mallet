#!/usr/bin/env bash
# Mallet Locked Eval-Grind Verifier Starter Template
#
# Lock this script AND your held-out eval dataset before hillclimbing prompts
# or agent harnesses:
#   mallet verify-lock create evals/verifier.sh evals/heldout.jsonl \
#     --run-id <run-id> --command "bash evals/verifier.sh" \
#     --metric-direction maximize --allow-mutable "prompts/**" \
#     --lock-env EVAL_MODEL EVAL_TEMPERATURE EVAL_SEED --repo .
#
# Emits a JSON summary with `samples` (compatible with `mallet verify-lock compare`)
# and `score` (compatible with `mallet experiment record --score`).
set -euo pipefail

EVAL_DATASET="${EVAL_DATASET:-evals/heldout.jsonl}"
EVAL_RUNNER_CMD="${EVAL_RUNNER_CMD:-}"
MIN_PASS_RATE="${MIN_PASS_RATE:-0.0}"
MAX_AVG_LATENCY_MS="${MAX_AVG_LATENCY_MS:-60000}"
RUNS="${RUNS:-5}"
SAMPLES_OUT="${SAMPLES_OUT:-}"

if [[ ! -f "${EVAL_DATASET}" ]]; then
  printf '{"ok": false, "error": "locked eval dataset not found: %s"}\n' "${EVAL_DATASET}" >&2
  exit 1
fi

if [[ -z "${EVAL_RUNNER_CMD}" ]]; then
  printf '{"ok": false, "error": "set EVAL_RUNNER_CMD to your deterministic eval runner command"}\n' >&2
  exit 1
fi

python3 - "${EVAL_DATASET}" "${EVAL_RUNNER_CMD}" "${RUNS}" "${MIN_PASS_RATE}" "${MAX_AVG_LATENCY_MS}" "${SAMPLES_OUT}" <<'PY'
import json
import statistics
import subprocess
import sys
import time
from pathlib import Path

dataset_path, runner_cmd, runs_s, min_rate_s, max_lat_s, samples_out = sys.argv[1:7]
runs = int(runs_s)
min_rate = float(min_rate_s)
max_lat = float(max_lat_s)

samples = []
latencies = []

for trial in range(1, runs + 1):
    t0 = time.perf_counter()
    proc = subprocess.run(
        runner_cmd,
        shell=True,
        capture_output=True,
        text=True,
        check=False,
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    if proc.returncode != 0:
        print(
            json.dumps(
                {
                    "ok": False,
                    "trial": trial,
                    "error": f"eval runner exited {proc.returncode}",
                    "stderr_tail": proc.stderr.strip()[-400:],
                },
                indent=2,
            )
        )
        sys.exit(1)
    try:
        payload = json.loads(proc.stdout)
        score = float(payload["score"])
    except Exception as exc:
        print(
            json.dumps(
                {
                    "ok": False,
                    "trial": trial,
                    "error": f"eval runner must output JSON with numeric 'score': {exc}",
                },
                indent=2,
            )
        )
        sys.exit(1)
    samples.append(score)
    latencies.append(round(elapsed_ms, 2))

median_score = statistics.median(samples)
avg_latency_ms = statistics.mean(latencies)
ok = (median_score >= min_rate) and (avg_latency_ms <= max_lat)

result = {
    "ok": ok,
    "dataset": dataset_path,
    "runs": runs,
    "score": median_score,
    "samples": samples,
    "avg_latency_ms": round(avg_latency_ms, 2),
    "guardrails": {
        "min_pass_rate": min_rate,
        "max_avg_latency_ms": max_lat,
    },
}

if samples_out:
    Path(samples_out).write_text(json.dumps({"samples": samples}, indent=2) + "\n", encoding="utf-8")

print(json.dumps(result, indent=2, sort_keys=True))
sys.exit(0 if ok else 1)
PY
