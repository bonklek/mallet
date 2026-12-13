"""Zero-dependency interleaved ABBA / randomized benchmark runner (`mallet verify-lock bench`)."""

from __future__ import annotations

import json
import math
import random
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from .git_audit import atomic_write_json, resolve_repo_root
from .hw_fingerprint import collect_hw_fingerprint
from .verifier_guard import compare_benchmarks

VALID_ORDERS = ("abba", "random")
VALID_DIRECTIONS = ("minimize", "maximize")


def _build_trial_pairs(
    runs: int, order: str, seed: int | None = None
) -> list[tuple[str, str]]:
    """Build paired trial execution order: ABBA counterbalancing or randomized within-pair order."""
    if order == "abba":
        return [
            ("baseline", "candidate") if i % 2 == 0 else ("candidate", "baseline")
            for i in range(runs)
        ]
    rng = random.Random(seed)
    return [
        ("baseline", "candidate") if rng.random() < 0.5 else ("candidate", "baseline")
        for _ in range(runs)
    ]


def _parse_numeric_stdout(stdout: str, cmd: str) -> float:
    lines = [line.strip() for line in stdout.splitlines() if line.strip()]
    if not lines:
        raise ValueError(f"Expected numeric stdout from benchmark command, got empty output: {cmd}")
    raw = lines[-1]
    try:
        val = float(raw)
    except ValueError as exc:
        raise ValueError(
            f"Expected numeric stdout from benchmark command {cmd!r}, got {raw!r}"
        ) from exc
    if not math.isfinite(val):
        raise ValueError(f"Non-finite numeric stdout {val!r} from benchmark command {cmd!r}")
    return val


def _measure_once(
    cmd: str,
    cwd: Path,
    timeout: int,
    parse_stdout: bool = False,
) -> float:
    t0 = time.perf_counter()
    proc = subprocess.run(
        cmd,
        shell=True,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    if proc.returncode != 0:
        stderr_snippet = (proc.stderr or "").strip()
        raise RuntimeError(
            f"Benchmark command failed (exit {proc.returncode}): {cmd}"
            + (f" — {stderr_snippet}" if stderr_snippet else "")
        )
    if parse_stdout:
        return round(_parse_numeric_stdout(proc.stdout or "", cmd), 6)
    return round(elapsed_ms, 6)


def _validate_int_bound(name: str, value: Any, *, min_value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < min_value:
        raise ValueError(f"{name} must be an integer >= {min_value}, got {value!r}")
    return value


def run_interleaved_bench(
    baseline_cmd: str,
    candidate_cmd: str,
    runs: int = 7,
    order: str = "abba",
    baseline_out: Path | None = None,
    candidate_out: Path | None = None,
    min_effect_pct: float = 2.0,
    direction: str = "minimize",
    repo: Path | None = None,
    timeout: int = 120,
    parse_stdout: bool = False,
    warmup: int = 0,
    seed: int | None = None,
) -> dict[str, Any]:
    """Execute baseline and candidate commands in paired interleaved order and evaluate via paired MAD."""
    if (
        not isinstance(baseline_cmd, str)
        or not baseline_cmd.strip()
        or not isinstance(candidate_cmd, str)
        or not candidate_cmd.strip()
    ):
        raise ValueError("Both baseline_cmd and candidate_cmd must be non-empty strings.")
    _validate_int_bound("runs", runs, min_value=1)
    if order not in VALID_ORDERS:
        raise ValueError(f"order must be one of {VALID_ORDERS}, got {order!r}")
    if direction not in VALID_DIRECTIONS:
        raise ValueError(f"direction must be one of {VALID_DIRECTIONS}, got {direction!r}")
    _validate_int_bound("timeout", timeout, min_value=1)
    if (
        isinstance(min_effect_pct, bool)
        or not isinstance(min_effect_pct, (int, float))
        or not math.isfinite(float(min_effect_pct))
        or float(min_effect_pct) < 0
    ):
        raise ValueError("min_effect_pct must be a finite number >= 0.")
    _validate_int_bound("warmup", warmup, min_value=0)

    cwd = resolve_repo_root(repo, require_git=False)

    b_out_abs: Path | None = None
    c_out_abs: Path | None = None
    if baseline_out is not None:
        b_out_abs = (
            baseline_out if baseline_out.is_absolute() else (cwd / baseline_out)
        ).resolve()
    if candidate_out is not None:
        c_out_abs = (
            candidate_out if candidate_out.is_absolute() else (cwd / candidate_out)
        ).resolve()
    if b_out_abs is not None and c_out_abs is not None and b_out_abs == c_out_abs:
        raise ValueError("baseline_out and candidate_out must be distinct paths.")

    # Optional interleaved warmup trials (discarded from statistical samples)
    for _ in range(warmup):
        _measure_once(baseline_cmd, cwd=cwd, timeout=timeout, parse_stdout=parse_stdout)
        _measure_once(candidate_cmd, cwd=cwd, timeout=timeout, parse_stdout=parse_stdout)

    trial_pairs = _build_trial_pairs(runs, order=order, seed=seed)
    baseline_samples: list[float] = []
    candidate_samples: list[float] = []
    execution_order: list[str] = []

    for first, second in trial_pairs:
        trial_values: dict[str, float] = {}
        for role in (first, second):
            cmd = baseline_cmd if role == "baseline" else candidate_cmd
            execution_order.append(role)
            trial_values[role] = _measure_once(
                cmd, cwd=cwd, timeout=timeout, parse_stdout=parse_stdout
            )
        baseline_samples.append(trial_values["baseline"])
        candidate_samples.append(trial_values["candidate"])

    metric_label = "stdout_value" if parse_stdout else "wall_time_ms"
    hw_fingerprint = collect_hw_fingerprint()
    baseline_payload: dict[str, Any] = {
        "interleaved": True,
        "order": order,
        "direction": direction,
        "metric": metric_label,
        "command": baseline_cmd,
        "hw_fingerprint": hw_fingerprint,
        "samples": baseline_samples,
    }
    candidate_payload: dict[str, Any] = {
        "interleaved": True,
        "order": order,
        "direction": direction,
        "metric": metric_label,
        "command": candidate_cmd,
        "hw_fingerprint": hw_fingerprint,
        "samples": candidate_samples,
    }

    # Fail closed if any non-finite value slipped into serialized payloads
    json.dumps(baseline_payload, allow_nan=False)
    json.dumps(candidate_payload, allow_nan=False)

    if b_out_abs is not None:
        atomic_write_json(b_out_abs, baseline_payload)
    if c_out_abs is not None:
        atomic_write_json(c_out_abs, candidate_payload)

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_path = Path(tmp_dir)
        b_cmp_path = b_out_abs if b_out_abs is not None else (tmp_path / "baseline.json")
        c_cmp_path = c_out_abs if c_out_abs is not None else (tmp_path / "candidate.json")
        if b_out_abs is None:
            atomic_write_json(b_cmp_path, baseline_payload)
        if c_out_abs is None:
            atomic_write_json(c_cmp_path, candidate_payload)

        comparison = compare_benchmarks(
            baseline_path=b_cmp_path,
            candidate_path=c_cmp_path,
            min_runs=5,
            min_effect_pct=min_effect_pct,
            direction=direction,
        )

    return {
        "ok": bool(comparison["ok"]),
        "verdict": comparison["verdict"],
        "reason": comparison["reason"],
        "order": order,
        "runs": runs,
        "direction": direction,
        "metric": metric_label,
        "execution_order": execution_order,
        "baseline_samples": baseline_samples,
        "candidate_samples": candidate_samples,
        "baseline_out": str(b_out_abs) if b_out_abs is not None else None,
        "candidate_out": str(c_out_abs) if c_out_abs is not None else None,
        "hw_fingerprint": hw_fingerprint,
        "comparison": comparison,
    }
