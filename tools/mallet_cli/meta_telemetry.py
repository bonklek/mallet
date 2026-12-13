"""Append-only meta-compounding telemetry ledger, Wright's Law OLS regression, and S-curve classifier."""

from __future__ import annotations

import json
import math
import os
import statistics
from pathlib import Path
from typing import Any

from . import MALLET_VERSION
from .git_audit import (
    resolve_repo_root,
    resolve_state_dir,
    state_lock,
    utc_now_iso,
)

VALID_S_CURVE_PHASES: tuple[str, ...] = (
    "foothill",
    "superlinear_ascent",
    "linear_cruise",
    "plateau_saturation",
    "regressing",
    "insufficient_history",
)

VALID_TELEMETRY_OUTCOMES: tuple[str, ...] = (
    "verified_win",
    "abstained_negative",
    "measurement_only",
    "failed",
)


def _telemetry_path(resolved_state: Path) -> Path:
    return resolved_state / "meta" / "telemetry.jsonl"


def record_telemetry_event(
    repo: Path | None = None,
    *,
    campaign_id: str,
    lens: str,
    verified_win: bool = True,
    first_pass: bool = True,
    wall_clock_sec: float | int | None = None,
    verify_sec: float | int | None = None,
    attempts: int = 1,
    rework_within_48h: bool = False,
    tokens_used: int | None = None,
    substrate_hits: list[str] | None = None,
    milestone_index: int | None = None,
    notes: str = "",
    outcome: str | None = None,
    review_revisions: int = 0,
    ci_attempts: int = 1,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    """Append one validated telemetry event to <state_dir>/meta/telemetry.jsonl and return it."""
    if not isinstance(campaign_id, str) or not campaign_id.strip():
        raise ValueError("campaign_id must be a non-empty string.")
    if not isinstance(lens, str) or not lens.strip():
        raise ValueError("lens must be a non-empty string.")
    for flag_name, flag_val in (
        ("verified_win", verified_win),
        ("first_pass", first_pass),
        ("rework_within_48h", rework_within_48h),
    ):
        if not isinstance(flag_val, bool):
            raise ValueError(f"{flag_name} must be a boolean, got {flag_val!r}")

    def _opt_nonneg_float(val: Any, name: str) -> float | None:
        if val is None:
            return None
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val) or val < 0:
            raise ValueError(f"{name} must be a finite number >= 0 or None, got {val!r}")
        return round(float(val), 4)

    def _opt_nonneg_int(val: Any, name: str) -> int | None:
        if val is None:
            return None
        if isinstance(val, bool) or not isinstance(val, int) or val < 0:
            raise ValueError(f"{name} must be an integer >= 0 or None, got {val!r}")
        return val

    clean_wall = _opt_nonneg_float(wall_clock_sec, "wall_clock_sec")
    clean_verify = _opt_nonneg_float(verify_sec, "verify_sec")
    if isinstance(attempts, bool) or not isinstance(attempts, int) or attempts < 1:
        raise ValueError(f"attempts must be an integer >= 1, got {attempts!r}")
    if isinstance(review_revisions, bool) or not isinstance(review_revisions, int) or review_revisions < 0:
        raise ValueError(f"review_revisions must be an integer >= 0, got {review_revisions!r}")
    if isinstance(ci_attempts, bool) or not isinstance(ci_attempts, int) or ci_attempts < 1:
        raise ValueError(f"ci_attempts must be an integer >= 1, got {ci_attempts!r}")
    if outcome is None:
        resolved_outcome = "verified_win" if verified_win else "failed"
        resolved_verified_win = verified_win
    else:
        if not isinstance(outcome, str) or outcome.strip() not in VALID_TELEMETRY_OUTCOMES:
            raise ValueError(
                f"outcome must be one of {VALID_TELEMETRY_OUTCOMES}, got {outcome!r}"
            )
        resolved_outcome = outcome.strip()
        resolved_verified_win = resolved_outcome == "verified_win"
    clean_tokens = _opt_nonneg_int(tokens_used, "tokens_used")
    clean_ms_idx = _opt_nonneg_int(milestone_index, "milestone_index")

    if substrate_hits is not None and not isinstance(substrate_hits, list):
        raise ValueError("substrate_hits must be a list of strings or None.")
    clean_hits = list(
        dict.fromkeys(h.strip() for h in (substrate_hits or []) if isinstance(h, str) and h.strip())
    )
    if not isinstance(notes, str):
        raise ValueError("notes must be a string.")

    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    path = _telemetry_path(resolved_state)

    entry: dict[str, Any] = {
        "version": MALLET_VERSION,
        "recorded_at": utc_now_iso(),
        "campaign_id": campaign_id.strip(),
        "lens": lens.strip(),
        "verified_win": resolved_verified_win,
        "outcome": resolved_outcome,
        "first_pass": first_pass,
        "wall_clock_sec": clean_wall,
        "verify_sec": clean_verify,
        "attempts": attempts,
        "review_revisions": review_revisions,
        "ci_attempts": ci_attempts,
        "rework_within_48h": rework_within_48h,
        "tokens_used": clean_tokens,
        "substrate_hits": clean_hits,
        "milestone_index": clean_ms_idx,
        "notes": notes.strip(),
    }

    with state_lock(resolved_state, "meta-telemetry"):
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, separators=(",", ":")) + "\n")
            fh.flush()
            os.fsync(fh.fileno())

    return entry


def load_telemetry_events(
    repo: Path | None = None,
    *,
    state_dir: Path | None = None,
) -> list[dict[str, Any]]:
    """Load append-only telemetry events from <state_dir>/meta/telemetry.jsonl, skipping malformed lines."""
    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    path = _telemetry_path(resolved_state)
    if not path.is_file():
        return []
    events: list[dict[str, Any]] = []
    try:
        raw_text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    for line in raw_text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        try:
            parsed = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            events.append(parsed)
    return events


def _ols_wrights_slope(costs: list[float]) -> tuple[float | None, float | None]:
    """Compute Wright's Law OLS log-log (slope_b, r_squared) for positive effort costs."""
    k = len(costs)
    if k < 3:
        return None, None
    xs = [math.log(i) for i in range(1, k + 1)]
    ys = [math.log(c) for c in costs]
    x_mean = sum(xs) / k
    y_mean = sum(ys) / k
    sxx = sum((x - x_mean) ** 2 for x in xs)
    sxy = sum((x - x_mean) * (y - y_mean) for x, y in zip(xs, ys))
    syy = sum((y - y_mean) ** 2 for y in ys)
    if sxx <= 1e-12:
        return 0.0, 0.0
    raw_slope = sxy / sxx
    slope_b = round(-raw_slope, 4)
    if syy <= 1e-12:
        r_squared = 1.0 if abs(raw_slope) <= 1e-12 else 0.0
    else:
        r_squared = round(max(0.0, min(1.0, (sxy * sxy) / (sxx * syy))), 4)
    return slope_b, r_squared


def _summarize_telemetry(
    events: list[dict[str, Any]],
    recent_window_size: int = 5,
) -> dict[str, Any]:
    count = len(events)
    empty_outcomes = {k: 0 for k in VALID_TELEMETRY_OUTCOMES}
    if count == 0:
        return {
            "event_count": 0,
            "fpar_pct": None,
            "median_wall_clock_sec": None,
            "median_verify_sec": None,
            "substrate_leverage_ratio": None,
            "recent_slope_b": None,
            "recent_window_size": 0,
            "outcome_counts": empty_outcomes,
            "median_review_revisions": None,
            "median_ci_attempts": None,
        }

    outcome_counts = dict(empty_outcomes)
    for e in events:
        raw_out = e.get("outcome")
        if isinstance(raw_out, str) and raw_out in outcome_counts:
            outcome_counts[raw_out] += 1
        elif e.get("verified_win") is True:
            outcome_counts["verified_win"] += 1
        else:
            outcome_counts["failed"] += 1

    review_revs = [
        int(e["review_revisions"])
        for e in events
        if isinstance(e.get("review_revisions"), int)
        and not isinstance(e.get("review_revisions"), bool)
        and e["review_revisions"] >= 0
    ]
    ci_atts = [
        int(e["ci_attempts"])
        for e in events
        if isinstance(e.get("ci_attempts"), int)
        and not isinstance(e.get("ci_attempts"), bool)
        and e["ci_attempts"] >= 1
    ]

    first_pass_wins = sum(1 for e in events if e.get("verified_win") is True and e.get("first_pass") is True)
    wall_clocks = [
        float(e["wall_clock_sec"])
        for e in events
        if isinstance(e.get("wall_clock_sec"), (int, float))
        and not isinstance(e.get("wall_clock_sec"), bool)
        and math.isfinite(e["wall_clock_sec"])
        and e["wall_clock_sec"] >= 0
    ]
    verify_secs = [
        float(e["verify_sec"])
        for e in events
        if isinstance(e.get("verify_sec"), (int, float))
        and not isinstance(e.get("verify_sec"), bool)
        and math.isfinite(e["verify_sec"])
        and e["verify_sec"] >= 0
    ]
    hit_events = sum(
        1 for e in events if isinstance(e.get("substrate_hits"), list) and len(e["substrate_hits"]) > 0
    )

    win_costs = [
        float(e["wall_clock_sec"])
        for e in events
        if e.get("verified_win", True) is True
        and isinstance(e.get("wall_clock_sec"), (int, float))
        and not isinstance(e.get("wall_clock_sec"), bool)
        and math.isfinite(e["wall_clock_sec"])
        and e["wall_clock_sec"] > 0
    ]
    win_n = max(3, int(recent_window_size))
    recent_costs = win_costs[-win_n:] if len(win_costs) >= 3 else win_costs
    recent_slope_b, _ = _ols_wrights_slope(recent_costs)

    return {
        "event_count": count,
        "fpar_pct": round((first_pass_wins / count) * 100.0, 2),
        "median_wall_clock_sec": round(statistics.median(wall_clocks), 3) if wall_clocks else None,
        "median_verify_sec": round(statistics.median(verify_secs), 3) if verify_secs else None,
        "substrate_leverage_ratio": round(hit_events / count, 4),
        "recent_slope_b": recent_slope_b,
        "recent_window_size": len(recent_costs),
        "outcome_counts": outcome_counts,
        "median_review_revisions": round(float(statistics.median(review_revs)), 3) if review_revs else None,
        "median_ci_attempts": round(float(statistics.median(ci_atts)), 3) if ci_atts else None,
    }


summarize_telemetry = _summarize_telemetry


def _fit_wrights_law(
    events: list[dict[str, Any]],
    commits_newest_first: list[dict[str, Any]],
    rework_shas: set[str],
    recent_window_size: int = 5,
) -> dict[str, Any]:
    """Pure-stdlib OLS log-log regression for Wright's Law C_n = C_1 * n^(-b)."""
    telem_costs = [
        float(e["wall_clock_sec"])
        for e in events
        if isinstance(e.get("wall_clock_sec"), (int, float))
        and not isinstance(e.get("wall_clock_sec"), bool)
        and math.isfinite(e["wall_clock_sec"])
        and e["wall_clock_sec"] > 0
    ]
    if len(telem_costs) >= 3:
        costs = telem_costs
        effort_metric = "telemetry_wall_clock_sec"
    else:
        chronological = list(reversed(commits_newest_first))
        n_commits = len(chronological)
        costs = []
        effort_metric = "git_window_rework_effort_proxy"
        if n_commits >= 6:
            num_buckets = min(8, n_commits // 2)
            bucket_size = max(2, n_commits // num_buckets)
            for start in range(0, n_commits, bucket_size):
                chunk = chronological[start : start + bucket_size]
                if len(chunk) < 2:
                    continue
                rework_cnt = sum(1 for c in chunk if c["sha"] in rework_shas)
                avg_files = sum(max(1, len(c["files"])) for c in chunk) / len(chunk)
                effort = 1.0 + (rework_cnt / len(chunk)) * 4.0 + (avg_files * 0.1)
                costs.append(effort)

    k = len(costs)
    if k < 3:
        return {
            "slope_b": None,
            "r_squared": None,
            "sample_points": k,
            "effort_metric": effort_metric,
            "interpretation": "insufficient_data",
            "recent_slope_b": None,
            "recent_window_size": k,
        }

    slope_b, r_squared = _ols_wrights_slope(costs)
    assert slope_b is not None and r_squared is not None
    win_n = max(3, int(recent_window_size))
    recent_costs = costs[-win_n:]
    recent_slope_b, _ = _ols_wrights_slope(recent_costs)
    if recent_slope_b is None:
        recent_slope_b = slope_b

    if slope_b >= 0.15:
        interpretation = "superlinear_learning"
    elif slope_b >= 0.03:
        interpretation = "steady_learning"
    elif slope_b <= -0.05:
        interpretation = "regressing_effort"
    else:
        interpretation = "flat_plateau"

    return {
        "slope_b": slope_b,
        "r_squared": r_squared,
        "sample_points": k,
        "effort_metric": effort_metric,
        "interpretation": interpretation,
        "recent_slope_b": recent_slope_b,
        "recent_window_size": len(recent_costs),
    }


def _classify_s_curve(
    recent: dict[str, Any],
    prior: dict[str, Any],
    acceleration: dict[str, Any],
    wrights_law: dict[str, Any],
) -> dict[str, Any]:
    traj = acceleration["trajectory"]
    slope_b = wrights_law.get("slope_b")
    sample_points = wrights_law.get("sample_points", 0)
    r2 = wrights_law.get("r_squared") or 0.0

    if traj == "insufficient_history" and sample_points < 3:
        return {
            "phase": "insufficient_history",
            "confidence": "low",
            "rationale": "Fewer than 2 commits per window and fewer than 3 telemetry/effort points available.",
        }

    if traj == "diminishing_returns" or (slope_b is not None and slope_b <= -0.05):
        both = traj == "diminishing_returns" and slope_b is not None and slope_b <= -0.05
        return {
            "phase": "regressing",
            "confidence": "high" if both else "medium",
            "rationale": (
                f"Rising rework or effort detected (trajectory={traj}, slope_b={slope_b}, "
                f"recent_rework_rate_pct={recent['rework_rate_pct']})."
            ),
        }

    if traj == "superlinear_compounding" or (slope_b is not None and slope_b >= 0.15):
        strong = (traj == "superlinear_compounding" and slope_b is not None and slope_b >= 0.15) or (
            slope_b is not None and slope_b >= 0.15 and r2 >= 0.6
        )
        return {
            "phase": "superlinear_ascent",
            "confidence": "high" if strong else "medium",
            "rationale": (
                f"Compounding acceleration confirmed (trajectory={traj}, slope_b={slope_b}, "
                f"throughput_delta_pct={acceleration.get('throughput_delta_pct')})."
            ),
        }

    if recent["verified_wins"] == 0 and prior["verified_wins"] == 0:
        return {
            "phase": "foothill",
            "confidence": "low",
            "rationale": "Early foothill phase with zero verified Mallet wins recorded across recent windows.",
        }

    tp_delta = acceleration.get("throughput_delta_pct") or 0.0
    if (
        traj == "linear_steady"
        and abs(tp_delta) <= 5.0
        and (slope_b is None or abs(slope_b) < 0.03)
        and recent["commit_count"] >= 4
    ):
        return {
            "phase": "plateau_saturation",
            "confidence": "medium",
            "rationale": (
                f"Flat throughput and learning slope (throughput_delta_pct={tp_delta}, slope_b={slope_b}); "
                "consider a greenfield or substrate regime jump."
            ),
        }

    return {
        "phase": "linear_cruise",
        "confidence": "medium",
        "rationale": (
            f"Steady linear delivery (trajectory={traj}, slope_b={slope_b}, "
            f"recent_verified_wins={recent['verified_wins']})."
        ),
    }
