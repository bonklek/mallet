"""Second-order meta-compounding telemetry, Wright's Law learning curves, and acceleration engine (`mallet meta`)."""

from __future__ import annotations

import math
import re
from collections import Counter
from pathlib import Path
from typing import Any

from .campaign import list_campaigns
from .git_audit import (
    load_config,
    resolve_repo_root,
    resolve_state_dir,
    run_git,
)
from .greenfield import list_greenfield_proposals
from .meta_telemetry import (
    VALID_S_CURVE_PHASES,
    VALID_TELEMETRY_OUTCOMES,
    _classify_s_curve,
    _fit_wrights_law,
    _summarize_telemetry,
    _telemetry_path,
    load_telemetry_events,
    record_telemetry_event,
    summarize_telemetry,
)
from .research_parser import load_all_entries

VALID_TRAJECTORIES: tuple[str, ...] = (
    "superlinear_compounding",
    "linear_steady",
    "diminishing_returns",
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
