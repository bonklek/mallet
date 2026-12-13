"""Second-order meta-compounding telemetry, Wright's Law learning curves, and acceleration engine (`mallet meta`)."""

from __future__ import annotations

import json
import math
import os
import re
import statistics
from collections import Counter
from pathlib import Path
from typing import Any

from . import MALLET_VERSION
from .campaign import list_campaigns
from .git_audit import (
    load_config,
    resolve_repo_root,
    resolve_state_dir,
    run_git,
    state_lock,
    utc_now_iso,
)
from .greenfield import list_greenfield_proposals
from .research_parser import load_all_entries

VALID_TRAJECTORIES: tuple[str, ...] = (
    "superlinear_compounding",
    "linear_steady",
    "diminishing_returns",
    "insufficient_history",
)

VALID_S_CURVE_PHASES: tuple[str, ...] = (
    "foothill",
    "superlinear_ascent",
    "linear_cruise",
    "plateau_saturation",
    "regressing",
    "insufficient_history",
)

VALID_LEVERAGE_CATEGORIES: tuple[str, ...] = (
    "knowledge-compression",
    "feedback-loop-latency",
    "procedural-skill-library",
    "evaluator-hardening",
)

_COMMIT_MARKER = "---MALLET-META-COMMIT---"
_FILES_MARKER = "---MALLET-META-FILES---"
_MALLET_TRAILER_RE = re.compile(r"(?im)^Mallet-[A-Za-z0-9-]+:\s*\S+")
_MALLET_ARTIFACT_RE = re.compile(r"(?:^|/)\.mallet/(?:audits|campaigns)/[^/]+\.json$")
_REWORK_SUBJECT_RE = re.compile(r"^(fix|revert)(\([^)]*\))?[:!\s]|^revert\b", re.IGNORECASE)
_REVERT_SUBJECT_RE = re.compile(r"^revert(\([^)]*\))?[:!\s]|^revert\b", re.IGNORECASE)


def _telemetry_path(resolved_state: Path) -> Path:
    return resolved_state / "meta" / "telemetry.jsonl"


def _validate_params(window_commits: int, rework_window_hours: int | float) -> tuple[int, float]:
    if isinstance(window_commits, bool) or not isinstance(window_commits, int) or window_commits < 2:
        raise ValueError(f"window_commits must be an integer >= 2, got {window_commits!r}")
    if (
        isinstance(rework_window_hours, bool)
        or not isinstance(rework_window_hours, (int, float))
        or not math.isfinite(rework_window_hours)
        or rework_window_hours < 1
    ):
        raise ValueError(f"rework_window_hours must be a finite number >= 1, got {rework_window_hours!r}")
    return window_commits, float(rework_window_hours)


def _validate_git_ref(ref: str, name: str) -> str:
    if not isinstance(ref, str) or not ref.strip():
        raise ValueError(f"{name} must be a non-empty git ref.")
    clean = ref.strip()
    if clean.startswith("-") or "\x00" in clean or "\n" in clean or "\r" in clean:
        raise ValueError(f"Invalid {name} {ref!r}: leading '-' and control characters are forbidden.")
    return clean


def _load_git_commits(repo: Path, max_commits: int, ref: str | None = None) -> list[dict[str, Any]]:
    """Single-pass git log returning up to max_commits newest-first (optionally anchored at ref)."""
    fmt = f"{_COMMIT_MARKER}%n%H%n%ct%n%s%n%b%n{_FILES_MARKER}"
    args = ["log"]
    if ref is not None:
        args.append(ref)
    args.extend([f"-n{max_commits}", "--name-only", f"--pretty=format:{fmt}"])
    proc = run_git(repo, args, check=False)
    if proc.returncode != 0 or not proc.stdout.strip():
        return []

    commits: list[dict[str, Any]] = []
    for raw_block in proc.stdout.split(_COMMIT_MARKER):
        block = raw_block.lstrip("\r\n")
        if not block.strip() or _FILES_MARKER not in block:
            continue
        meta_part, files_part = block.split(_FILES_MARKER, 1)
        meta_lines = meta_part.splitlines()
        if len(meta_lines) < 3:
            continue
        sha = meta_lines[0].strip()
        try:
            ts = int(meta_lines[1].strip())
        except ValueError:
            continue
        subject = meta_lines[2].strip()
        body = "\n".join(meta_lines[3:]).strip()
        files = list(dict.fromkeys(line.strip() for line in files_part.splitlines() if line.strip()))
        commits.append(
            {
                "sha": sha,
                "timestamp": ts,
                "subject": subject,
                "body": body,
                "files": files,
            }
        )
    return commits


def _tag_rework_commits(commits_newest_first: list[dict[str, Any]], rework_window_sec: float) -> set[str]:
    """Identify commit SHAs that fix/revert a file touched within the previous rework_window_sec."""
    rework_shas: set[str] = set()
    last_touched: dict[str, int] = {}

    for commit in reversed(commits_newest_first):
        ts = commit["timestamp"]
        subject = commit["subject"]
        files = commit["files"]
        is_fix_or_revert = bool(_REWORK_SUBJECT_RE.match(subject))

        if is_fix_or_revert and files:
            for rel in files:
                prev_ts = last_touched.get(rel)
                if prev_ts is not None and 0 <= (ts - prev_ts) <= rework_window_sec:
                    rework_shas.add(commit["sha"])
                    break

        for rel in files:
            last_touched[rel] = ts

    return rework_shas


def _summarize_window(commits: list[dict[str, Any]], rework_shas: set[str]) -> dict[str, Any]:
    count = len(commits)
    verified_wins = 0
    rework_commits = 0
    file_churn: Counter[str] = Counter()

    for commit in commits:
        sha = commit["sha"]
        subject = commit["subject"]
        body = commit["body"]
        is_revert = bool(_REVERT_SUBJECT_RE.match(subject))
        has_mallet_trailer = bool(_MALLET_TRAILER_RE.search(body))
        has_mallet_artifact = any(_MALLET_ARTIFACT_RE.search(rel) for rel in commit["files"])

        if (has_mallet_trailer or has_mallet_artifact) and not is_revert:
            verified_wins += 1
        if sha in rework_shas:
            rework_commits += 1
        for rel in commit["files"]:
            file_churn[rel] += 1

    rework_rate_pct = round((rework_commits / count) * 100.0, 2) if count > 0 else 0.0
    repeat_churn_files = [
        {"path": rel, "commits": hits}
        for rel, hits in sorted(file_churn.items(), key=lambda kv: (-kv[1], kv[0]))
        if hits >= 3
    ]

    return {
        "commit_count": count,
        "verified_wins": verified_wins,
        "rework_commits": rework_commits,
        "rework_rate_pct": rework_rate_pct,
        "repeat_churn_files": repeat_churn_files,
    }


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
        "verified_win": verified_win,
        "first_pass": first_pass,
        "wall_clock_sec": clean_wall,
        "verify_sec": clean_verify,
        "attempts": attempts,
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


def _summarize_telemetry(events: list[dict[str, Any]]) -> dict[str, Any]:
    count = len(events)
    if count == 0:
        return {
            "event_count": 0,
            "fpar_pct": None,
            "median_wall_clock_sec": None,
            "median_verify_sec": None,
            "substrate_leverage_ratio": None,
        }

    first_pass_wins = sum(1 for e in events if e.get("verified_win") is True and e.get("first_pass") is True)
    wall_clocks = [
        float(e["wall_clock_sec"])
        for e in events
        if isinstance(e.get("wall_clock_sec"), (int, float))
        and not isinstance(e.get("wall_clock_sec"), bool)
        and e["wall_clock_sec"] >= 0
    ]
    verify_secs = [
        float(e["verify_sec"])
        for e in events
        if isinstance(e.get("verify_sec"), (int, float))
        and not isinstance(e.get("verify_sec"), bool)
        and e["verify_sec"] >= 0
    ]
    hit_events = sum(
        1 for e in events if isinstance(e.get("substrate_hits"), list) and len(e["substrate_hits"]) > 0
    )

    return {
        "event_count": count,
        "fpar_pct": round((first_pass_wins / count) * 100.0, 2),
        "median_wall_clock_sec": round(statistics.median(wall_clocks), 3) if wall_clocks else None,
        "median_verify_sec": round(statistics.median(verify_secs), 3) if verify_secs else None,
        "substrate_leverage_ratio": round(hit_events / count, 4),
    }


def _fit_wrights_law(
    events: list[dict[str, Any]],
    commits_newest_first: list[dict[str, Any]],
    rework_shas: set[str],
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
        # Fallback: rolling-window rework + churn effort proxy from oldest-to-newest git commits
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
        }

    xs = [math.log(i) for i in range(1, k + 1)]
    ys = [math.log(c) for c in costs]
    x_mean = sum(xs) / k
    y_mean = sum(ys) / k
    sxx = sum((x - x_mean) ** 2 for x in xs)
    sxy = sum((x - x_mean) * (y - y_mean) for x, y in zip(xs, ys))
    syy = sum((y - y_mean) ** 2 for y in ys)

    if sxx <= 1e-12:
        return {
            "slope_b": 0.0,
            "r_squared": 0.0,
            "sample_points": k,
            "effort_metric": effort_metric,
            "interpretation": "flat_plateau",
        }

    raw_slope = sxy / sxx
    slope_b = round(-raw_slope, 4)
    if syy <= 1e-12:
        r_squared = 1.0 if abs(raw_slope) <= 1e-12 else 0.0
    else:
        r_squared = round(max(0.0, min(1.0, (sxy * sxy) / (sxx * syy))), 4)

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


def _collect_knowledge_substrate(root: Path, resolved_state: Path) -> dict[str, Any]:
    entries = load_all_entries(root, state_dir=resolved_state)
    research_entries = len(entries)
    active_dead_ends = 0
    for _path, entry in entries:
        for item in entry.get("dead_ends", []):
            if isinstance(item, dict) and str(item.get("status", "active")).strip().lower() == "active":
                active_dead_ends += 1

    locks_dir = resolved_state / "locks"
    verifier_locks = len(list(locks_dir.glob("*.lock.json"))) if locks_dir.is_dir() else 0

    cfg = load_config(root, state_dir=resolved_state)
    raw_contracts = cfg.get("contract_dependencies")
    if isinstance(raw_contracts, (list, dict)):
        contract_dependencies = len(raw_contracts)
    else:
        contract_dependencies = 0

    completed_campaigns = len(list_campaigns(repo=root, state_dir=resolved_state, status_filter="completed"))
    greenfield_proposals = list_greenfield_proposals(repo=root, state_dir=resolved_state)["count"]

    total_knowledge = (
        research_entries
        + active_dead_ends
        + verifier_locks
        + contract_dependencies
        + greenfield_proposals
    )
    density = round(total_knowledge / completed_campaigns, 2) if completed_campaigns > 0 else float(total_knowledge)

    return {
        "research_entries": research_entries,
        "active_dead_ends": active_dead_ends,
        "verifier_locks": verifier_locks,
        "contract_dependencies": contract_dependencies,
        "completed_campaigns": completed_campaigns,
        "greenfield_proposals": greenfield_proposals,
        "knowledge_density_per_campaign": density,
    }


def _compute_acceleration(recent: dict[str, Any], prior: dict[str, Any]) -> dict[str, Any]:
    if recent["commit_count"] < 2 or prior["commit_count"] < 2:
        return {
            "throughput_delta_pct": None,
            "rework_delta_pct": None,
            "trajectory": "insufficient_history",
        }

    recent_rate = recent["verified_wins"] / recent["commit_count"]
    prior_rate = prior["verified_wins"] / prior["commit_count"]
    if prior_rate > 0:
        throughput_delta_pct = round(((recent_rate - prior_rate) / prior_rate) * 100.0, 2)
    elif recent_rate > 0:
        throughput_delta_pct = 100.0
    else:
        throughput_delta_pct = 0.0

    rework_delta_pct = round(recent["rework_rate_pct"] - prior["rework_rate_pct"], 2)

    if (
        rework_delta_pct >= 10.0
        or recent["rework_rate_pct"] >= 30.0
        or (throughput_delta_pct <= -15.0 and rework_delta_pct > 0.0)
    ):
        trajectory = "diminishing_returns"
    elif throughput_delta_pct >= 15.0 and rework_delta_pct <= 5.0 and recent["verified_wins"] > 0:
        trajectory = "superlinear_compounding"
    else:
        trajectory = "linear_steady"

    return {
        "throughput_delta_pct": throughput_delta_pct,
        "rework_delta_pct": rework_delta_pct,
        "trajectory": trajectory,
    }


def _rank_meta_leverage_opportunities(
    recent: dict[str, Any],
    substrate: dict[str, Any],
    acceleration: dict[str, Any],
) -> list[dict[str, Any]]:
    candidates: list[tuple[int, dict[str, Any]]] = []
    rework_rate = recent["rework_rate_pct"]
    rework_delta = acceleration.get("rework_delta_pct") or 0.0
    repeat_files = recent["repeat_churn_files"]

    if substrate["verifier_locks"] == 0 or rework_rate >= 15.0 or rework_delta > 5.0:
        score = 95 if (rework_rate >= 25.0 or rework_delta >= 10.0) else 80
        candidates.append(
            (
                score,
                {
                    "category": "evaluator-hardening",
                    "evidence": (
                        f"verifier_locks={substrate['verifier_locks']}, "
                        f"recent_rework_rate_pct={rework_rate}, rework_delta_pct={rework_delta}"
                    ),
                    "expected_multiplier": "2-4x",
                    "recommended_action": (
                        "Lock immutable verifier contracts (`mallet verify-lock create`) and add targeted "
                        "regression tests covering high-rework files."
                    ),
                },
            )
        )

    if (
        substrate["research_entries"] == 0
        or substrate["contract_dependencies"] == 0
        or len(repeat_files) > 0
    ):
        top_repeat = ", ".join(item["path"] for item in repeat_files[:3]) or "none"
        score = 88 if repeat_files else 72
        candidates.append(
            (
                score,
                {
                    "category": "knowledge-compression",
                    "evidence": (
                        f"research_entries={substrate['research_entries']}, "
                        f"contract_dependencies={substrate['contract_dependencies']}, "
                        f"repeat_churn_files={top_repeat}"
                    ),
                    "expected_multiplier": "2-3x",
                    "recommended_action": (
                        "Compress repeated exploration and implicit coupling into `.mallet/research/` "
                        "dead ends and explicit `contract_dependencies` rules."
                    ),
                },
            )
        )

    if len(repeat_files) > 0 or acceleration["trajectory"] != "superlinear_compounding":
        score = 76 if acceleration["trajectory"] == "diminishing_returns" else 65
        candidates.append(
            (
                score,
                {
                    "category": "feedback-loop-latency",
                    "evidence": (
                        f"trajectory={acceleration['trajectory']}, "
                        f"recent_commits={recent['commit_count']}, repeat_churn_count={len(repeat_files)}"
                    ),
                    "expected_multiplier": "2-5x",
                    "recommended_action": (
                        "Profile and cut test/CI critical-path wall-clock latency (`mallet next --lens ci-perf`) "
                        "so every hypothesis validates in seconds."
                    ),
                },
            )
        )

    if substrate["completed_campaigns"] >= 1 or substrate["greenfield_proposals"] == 0 or not candidates:
        score = 68 if substrate["completed_campaigns"] >= 2 else 55
        candidates.append(
            (
                score,
                {
                    "category": "procedural-skill-library",
                    "evidence": (
                        f"completed_campaigns={substrate['completed_campaigns']}, "
                        f"greenfield_proposals={substrate['greenfield_proposals']}, "
                        f"knowledge_density={substrate['knowledge_density_per_campaign']}"
                    ),
                    "expected_multiplier": "2-3x",
                    "recommended_action": (
                        "Distill recurring winning playbooks into reusable skills/oracles and run "
                        "`mallet greenfield scan --repo .` for orthogonal leverage."
                    ),
                },
            )
        )

    candidates.sort(key=lambda pair: (-pair[0], pair[1]["category"]))
    return [item for _score, item in candidates[:4]]


def compare_compounding(
    repo: Path | None = None,
    *,
    before_ref: str,
    after_ref: str = "HEAD",
    window_commits: int = 20,
    rework_window_hours: int | float = 48.0,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    """Counterfactual before/after git-window comparison anchored at before_ref vs after_ref."""
    clean_before = _validate_git_ref(before_ref, "before_ref")
    clean_after = _validate_git_ref(after_ref, "after_ref")
    win_n, rework_hrs = _validate_params(window_commits, rework_window_hours)

    root = resolve_repo_root(repo, require_git=True)
    resolved_state = resolve_state_dir(root, state_dir)

    for ref_val, label in ((clean_before, "before_ref"), (clean_after, "after_ref")):
        chk = run_git(root, ["rev-parse", "--verify", f"{ref_val}^{{commit}}"], check=False)
        if chk.returncode != 0:
            raise ValueError(f"Unknown git commit ref for {label}: {ref_val!r}")

    rework_sec = rework_hrs * 3600.0
    before_commits = _load_git_commits(root, max_commits=win_n, ref=clean_before)
    after_commits = _load_git_commits(root, max_commits=win_n, ref=clean_after)

    before_summary = _summarize_window(before_commits, _tag_rework_commits(before_commits, rework_sec))
    after_summary = _summarize_window(after_commits, _tag_rework_commits(after_commits, rework_sec))

    wins_delta = after_summary["verified_wins"] - before_summary["verified_wins"]
    if before_summary["commit_count"] == 0 or after_summary["commit_count"] == 0:
        throughput_delta_pct: float | None = None
        rework_delta_pct = round(after_summary["rework_rate_pct"] - before_summary["rework_rate_pct"], 2)
        verdict = "insufficient_history"
    else:
        b_rate = before_summary["verified_wins"] / before_summary["commit_count"]
        a_rate = after_summary["verified_wins"] / after_summary["commit_count"]
        if b_rate > 0:
            throughput_delta_pct = round(((a_rate - b_rate) / b_rate) * 100.0, 2)
        elif a_rate > 0:
            throughput_delta_pct = 100.0
        else:
            throughput_delta_pct = 0.0
        rework_delta_pct = round(after_summary["rework_rate_pct"] - before_summary["rework_rate_pct"], 2)

        if rework_delta_pct >= 10.0 or throughput_delta_pct <= -15.0:
            verdict = "regressed"
        elif (throughput_delta_pct >= 10.0 and rework_delta_pct <= 5.0) or (
            rework_delta_pct <= -10.0 and throughput_delta_pct >= 0.0
        ):
            verdict = "improved"
        else:
            verdict = "neutral"

    return {
        "repo": str(root),
        "state_dir": str(resolved_state),
        "window_commits": win_n,
        "rework_window_hours": rework_hrs,
        "before_ref": clean_before,
        "after_ref": clean_after,
        "before": before_summary,
        "after": after_summary,
        "deltas": {
            "verified_wins_delta": wins_delta,
            "throughput_delta_pct": throughput_delta_pct,
            "rework_delta_pct": rework_delta_pct,
            "verdict": verdict,
        },
    }


def measure_compounding(
    repo: Path | None = None,
    state_dir: Path | None = None,
    window_commits: int = 20,
    rework_window_hours: int | float = 48,
) -> dict[str, Any]:
    """Measure second-order velocity acceleration, telemetry, Wright's Law slope, S-curve phase, and leverage."""
    win_n, rework_hrs = _validate_params(window_commits, rework_window_hours)
    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)

    commits = _load_git_commits(root, max_commits=2 * win_n)
    rework_shas = _tag_rework_commits(commits, rework_window_sec=rework_hrs * 3600.0)

    recent_commits = commits[:win_n]
    prior_commits = commits[win_n : 2 * win_n]

    recent_summary = _summarize_window(recent_commits, rework_shas)
    prior_summary = _summarize_window(prior_commits, rework_shas)
    substrate = _collect_knowledge_substrate(root, resolved_state)
    acceleration = _compute_acceleration(recent_summary, prior_summary)
    opportunities = _rank_meta_leverage_opportunities(recent_summary, substrate, acceleration)

    events = load_telemetry_events(root, state_dir=resolved_state)
    telemetry_summary = _summarize_telemetry(events)
    wrights_law = _fit_wrights_law(events, commits, rework_shas)
    s_curve = _classify_s_curve(recent_summary, prior_summary, acceleration, wrights_law)

    return {
        "repo": str(root),
        "state_dir": str(resolved_state),
        "window_commits": win_n,
        "rework_window_hours": rework_hrs,
        "recent": recent_summary,
        "prior": prior_summary,
        "knowledge_substrate": substrate,
        "acceleration": acceleration,
        "telemetry": telemetry_summary,
        "wrights_law": wrights_law,
        "s_curve": s_curve,
        "meta_leverage_opportunities": opportunities,
    }
