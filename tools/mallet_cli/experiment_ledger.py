"""Persistent Ralph-mode experiment and island-branch ledger (`mallet experiment`)."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from . import MALLET_VERSION
from .ambition_policy import resolve_ambition_policy
from .git_audit import (
    _display_path,
    atomic_write_json,
    ensure_contained_path,
    load_config,
    resolve_repo_root,
    resolve_state_dir,
    run_git,
    state_lock,
    utc_now_iso,
    validate_run_id,
)

VALID_DIRECTIONS = ("maximize", "minimize")
VALID_ITERATION_STATUSES = ("keep", "revert", "crash")
VALID_EXPERIMENT_STATUSES = ("active", "completed", "archived")
VALID_CLOSE_STATUSES = ("completed", "archived")
_ESCALATION_ORDER = (
    "continue",
    "tier1_prior_art",
    "tier2_island_branch",
    "tier3_stop_and_log",
)


def _experiments_dir(repo: Path, state_dir: Path | None = None) -> Path:
    return resolve_state_dir(repo, state_dir) / "experiments"


def _ledger_path(repo: Path, run_id: str, state_dir: Path | None = None) -> Path:
    clean_id = validate_run_id(run_id)
    exp_dir = _experiments_dir(repo, state_dir=state_dir)
    return ensure_contained_path(exp_dir, exp_dir / f"{clean_id}.json")


def _validate_finite_score(value: Any, label: str = "score") -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(float(value))
    ):
        raise ValueError(f"{label} must be a finite number, got {value!r}")
    return float(value)


def _validate_positive_int(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{label} must be an integer >= 1, got {value!r}")
    return value


def _validate_failed_gates(value: Any) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, (list, tuple)):
        raise ValueError(f"failed_gates must be a list or tuple of non-empty strings, got {type(value).__name__}")
    seen: set[str] = set()
    cleaned: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ValueError(f"failed_gates entries must be non-empty strings, got {item!r}")
        gate = item.strip()
        if gate not in seen:
            seen.add(gate)
            cleaned.append(gate)
    return cleaned


def _write_ledger(path: Path, ledger: dict[str, Any]) -> None:
    # Enforce strict RFC 8259 JSON (reject NaN / Infinity before writing)
    json.dumps(ledger, allow_nan=False)
    atomic_write_json(path, ledger)


def _load_ledger(path: Path, run_id: str) -> dict[str, Any]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Corrupted experiment ledger for run_id '{run_id}': expected JSON object.")
    direction = raw.get("direction")
    if direction not in VALID_DIRECTIONS:
        raise ValueError(
            f"Corrupted experiment ledger for run_id '{run_id}': invalid direction {direction!r}."
        )
    if raw.get("best_score") is not None:
        _validate_finite_score(raw["best_score"], label="ledger best_score")
    islands = raw.get("islands")
    if isinstance(islands, dict):
        for isl_name, isl_data in islands.items():
            if isinstance(isl_data, dict) and isl_data.get("best_score") is not None:
                _validate_finite_score(
                    isl_data["best_score"],
                    label=f"island '{isl_name}' best_score",
                )
    return raw


def _is_strictly_better(score: float, best: float | None, direction: str) -> bool:
    if best is None:
        return True
    if direction == "maximize":
        return score > best
    return score < best


def _compute_escalation(consecutive: int, threshold: int) -> tuple[bool, str]:
    if consecutive < threshold:
        return False, "continue"
    if consecutive < 2 * threshold:
        return True, "tier1_prior_art"
    if consecutive < 3 * threshold:
        return True, "tier2_island_branch"
    return True, "tier3_stop_and_log"


def _aggregate_islands(
    islands: dict[str, dict[str, Any]], threshold: int
) -> tuple[bool, str, list[str]]:
    """Compute top-level plateau/escalation across all islands without clobbering per-island state."""
    stalled: list[str] = []
    escalations: list[str] = []
    for name in sorted(islands):
        data = islands[name]
        if "plateau_triggered" not in data or "recommended_escalation" not in data:
            p_trig, esc = _compute_escalation(int(data.get("consecutive_non_improving", 0)), threshold)
            data["plateau_triggered"] = p_trig
            data["recommended_escalation"] = esc
        else:
            p_trig = bool(data["plateau_triggered"])
            esc = str(data["recommended_escalation"])
        if p_trig:
            stalled.append(name)
        escalations.append(esc)

    if not islands:
        return False, "continue", []

    all_plateaued = len(stalled) == len(islands)
    if not all_plateaued:
        return False, "continue", stalled

    min_esc = min(
        escalations,
        key=lambda e: _ESCALATION_ORDER.index(e) if e in _ESCALATION_ORDER else 0,
    )
    return True, min_esc, stalled


def init_experiment(
    run_id: str,
    metric: str,
    direction: str,
    plateau_threshold: int | None = None,
    island: str = "main",
    repo: Path | None = None,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    if direction not in VALID_DIRECTIONS:
        raise ValueError(f"direction must be one of {VALID_DIRECTIONS}, got {direction!r}")
    if not isinstance(metric, str) or not metric.strip():
        raise ValueError("metric name must be non-empty.")

    clean_id = validate_run_id(run_id)
    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    if plateau_threshold is None:
        cfg = load_config(root, state_dir=resolved_state)
        policy = resolve_ambition_policy(cfg)
        raw_after = (cfg.get("ambition_policy") or {}).get("plateau_escalation_after")
        if (
            policy["tier"] in ("high", "moonshot")
            or (isinstance(raw_after, int) and not isinstance(raw_after, bool))
        ):
            plateau_threshold = int(policy["plateau_escalation_after"])
        else:
            plateau_threshold = 5
    plateau_threshold = _validate_positive_int(plateau_threshold, "plateau_threshold")
    path = _ledger_path(root, clean_id, state_dir=resolved_state)

    with state_lock(resolved_state, "experiments"):
        if path.is_file():
            raise ValueError(f"Experiment ledger already exists for run_id '{clean_id}': {path}")
        now = utc_now_iso()
        default_isl = (island.strip() if isinstance(island, str) else "") or "main"
        ledger: dict[str, Any] = {
            "version": MALLET_VERSION,
            "run_id": clean_id,
            "status": "active",
            "closed_at": None,
            "close_reason": None,
            "metric": metric.strip(),
            "direction": direction,
            "plateau_threshold": plateau_threshold,
            "default_island": default_isl,
            "best_score": None,
            "best_commit": None,
            "best_iteration": None,
            "consecutive_non_improving": 0,
            "plateau_triggered": False,
            "recommended_escalation": "continue",
            "stalled_islands": [],
            "islands": {
                default_isl: {
                    "best_score": None,
                    "best_commit": None,
                    "best_iteration": None,
                    "iterations_count": 0,
                    "consecutive_non_improving": 0,
                    "plateau_triggered": False,
                    "recommended_escalation": "continue",
                }
            },
            "iterations": [],
            "created_at": now,
            "updated_at": now,
        }
        _write_ledger(path, ledger)

    return {
        "ok": True,
        "run_id": clean_id,
        "path": _display_path(path, root),
        "ledger": ledger,
    }


def record_experiment(
    run_id: str,
    score: float,
    status: str,
    commit_sha: str | None = None,
    island: str | None = None,
    parent_iteration: int | None = None,
    hypothesis: str | None = None,
    notes: str | None = None,
    failed_gates: list[str] | tuple[str, ...] | None = None,
    repo: Path | None = None,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    if status not in VALID_ITERATION_STATUSES:
        raise ValueError(f"status must be one of {VALID_ITERATION_STATUSES}, got {status!r}")
    score = _validate_finite_score(score, label="score")
    if parent_iteration is not None:
        _validate_positive_int(parent_iteration, "parent_iteration")
    clean_failed_gates = _validate_failed_gates(failed_gates)
    if status == "keep" and clean_failed_gates:
        raise ValueError(
            "Cannot record status='keep' with non-empty failed_gates; "
            "use status='revert' or 'crash' so the verified incumbent is preserved."
        )

    clean_id = validate_run_id(run_id)
    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    path = _ledger_path(root, clean_id, state_dir=resolved_state)

    with state_lock(resolved_state, "experiments"):
        if not path.is_file():
            raise FileNotFoundError(
                f"Experiment ledger not found for run_id '{clean_id}'. Run `mallet experiment init` first."
            )
        ledger = _load_ledger(path, clean_id)
        exp_status = str(ledger.get("status", "active"))
        if exp_status != "active":
            raise ValueError(
                f"Experiment '{clean_id}' has status '{exp_status}' and cannot accept new iterations."
            )
        direction = ledger["direction"]
        threshold = _validate_positive_int(ledger.get("plateau_threshold", 5), "plateau_threshold")
        resolved_island = (
            (island.strip() if isinstance(island, str) else "")
            or str(ledger.get("default_island") or "").strip()
            or "main"
        )

        resolved_commit = commit_sha
        if resolved_commit is None:
            head_proc = run_git(root, ["rev-parse", "HEAD"], check=False)
            resolved_commit = head_proc.stdout.strip() if head_proc.returncode == 0 else None

        iteration_num = len(ledger.get("iterations", [])) + 1
        if parent_iteration is not None and parent_iteration >= iteration_num:
            raise ValueError(
                f"parent_iteration must be < current iteration ({iteration_num}), got {parent_iteration}"
            )
        now = utc_now_iso()

        # Global best tracking (only 'keep' iterations can establish a new best)
        improved_global = status == "keep" and _is_strictly_better(score, ledger.get("best_score"), direction)
        if improved_global:
            ledger["best_score"] = score
            ledger["best_commit"] = resolved_commit
            ledger["best_iteration"] = iteration_num
            ledger["consecutive_non_improving"] = 0
        else:
            ledger["consecutive_non_improving"] = int(ledger.get("consecutive_non_improving", 0)) + 1

        # Per-island tracking (drives active-island plateau & escalation so new islands aren't conflated with global best)
        islands = ledger.setdefault("islands", {})
        isl = islands.setdefault(
            resolved_island,
            {
                "best_score": None,
                "best_commit": None,
                "best_iteration": None,
                "iterations_count": 0,
                "consecutive_non_improving": 0,
                "plateau_triggered": False,
                "recommended_escalation": "continue",
            },
        )
        isl["iterations_count"] = int(isl.get("iterations_count", 0)) + 1
        improved_island = status == "keep" and _is_strictly_better(score, isl.get("best_score"), direction)
        if improved_island:
            isl["best_score"] = score
            isl["best_commit"] = resolved_commit
            isl["best_iteration"] = iteration_num
            isl["consecutive_non_improving"] = 0
        else:
            isl["consecutive_non_improving"] = int(isl.get("consecutive_non_improving", 0)) + 1

        isl_plateau, isl_escalation = _compute_escalation(isl["consecutive_non_improving"], threshold)
        isl["plateau_triggered"] = isl_plateau
        isl["recommended_escalation"] = isl_escalation

        top_plateau, top_escalation, stalled_islands = _aggregate_islands(islands, threshold)
        ledger["plateau_triggered"] = top_plateau
        ledger["recommended_escalation"] = top_escalation
        ledger["stalled_islands"] = stalled_islands

        record: dict[str, Any] = {
            "iteration": iteration_num,
            "recorded_at": now,
            "score": float(score),
            "status": status,
            "commit": resolved_commit,
            "island": resolved_island,
            "parent_iteration": parent_iteration,
            "hypothesis": hypothesis,
            "notes": notes,
            "improved": improved_global,
            "improved_island": improved_island,
        }
        if clean_failed_gates:
            record["failed_gates"] = clean_failed_gates
        ledger.setdefault("iterations", []).append(record)
        ledger["updated_at"] = now
        _write_ledger(path, ledger)

    return {
        "ok": True,
        "run_id": clean_id,
        "status": ledger.get("status", "active"),
        "path": _display_path(path, root),
        "iteration": record,
        **_ledger_metrics_snapshot(ledger),
    }


def _open_ledger(
    run_id: str,
    repo: Path | None,
    state_dir: Path | None,
) -> tuple[str, Path, Path, Path, dict[str, Any]]:
    clean_id = validate_run_id(run_id)
    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    path = _ledger_path(root, clean_id, state_dir=resolved_state)
    if not path.is_file():
        raise FileNotFoundError(f"Experiment ledger not found for run_id '{clean_id}': {path}")
    return clean_id, root, resolved_state, path, _load_ledger(path, clean_id)


def _ledger_metrics_snapshot(ledger: dict[str, Any]) -> dict[str, Any]:
    return {
        "best_score": ledger["best_score"],
        "best_commit": ledger["best_commit"],
        "best_iteration": ledger["best_iteration"],
        "consecutive_non_improving": ledger["consecutive_non_improving"],
        "plateau_triggered": ledger["plateau_triggered"],
        "recommended_escalation": ledger["recommended_escalation"],
        "stalled_islands": ledger.get("stalled_islands", []),
        "islands": ledger["islands"],
    }


def close_experiment(
    run_id: str,
    status: str = "completed",
    reason: str | None = None,
    repo: Path | None = None,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    if status not in VALID_CLOSE_STATUSES:
        raise ValueError(f"Close status must be one of {VALID_CLOSE_STATUSES}, got {status!r}")

    clean_id = validate_run_id(run_id)
    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    path = _ledger_path(root, clean_id, state_dir=resolved_state)

    with state_lock(resolved_state, "experiments"):
        if not path.is_file():
            raise FileNotFoundError(f"Experiment ledger not found for run_id '{clean_id}': {path}")
        ledger = _load_ledger(path, clean_id)
        now = utc_now_iso()
        ledger["status"] = status
        ledger["closed_at"] = now
        ledger["close_reason"] = reason
        ledger["updated_at"] = now
        _write_ledger(path, ledger)

    return {
        "ok": True,
        "run_id": clean_id,
        "path": _display_path(path, root),
        "status": status,
        "closed_at": now,
        "close_reason": reason,
        "ledger": ledger,
    }


def get_experiment_status(
    run_id: str,
    repo: Path | None = None,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    _clean_id, root, _resolved_state, path, ledger = _open_ledger(run_id, repo, state_dir)
    return {
        "ok": True,
        "run_id": ledger["run_id"],
        "status": ledger.get("status", "active"),
        "closed_at": ledger.get("closed_at"),
        "close_reason": ledger.get("close_reason"),
        "path": _display_path(path, root),
        "metric": ledger["metric"],
        "direction": ledger["direction"],
        "plateau_threshold": ledger["plateau_threshold"],
        "total_iterations": len(ledger.get("iterations", [])),
        **_ledger_metrics_snapshot(ledger),
        "updated_at": ledger["updated_at"],
    }


def list_experiments(
    repo: Path | None = None,
    state_dir: Path | None = None,
    status_filter: str | None = None,
) -> list[dict[str, Any]]:
    if status_filter is not None and status_filter not in VALID_EXPERIMENT_STATUSES:
        raise ValueError(
            f"status_filter must be one of {VALID_EXPERIMENT_STATUSES}, got {status_filter!r}"
        )
    root = resolve_repo_root(repo, require_git=False)
    exp_dir = _experiments_dir(root, state_dir=state_dir)
    if not exp_dir.is_dir():
        return []
    summaries: list[dict[str, Any]] = []
    for path in sorted(exp_dir.glob("*.json")):
        try:
            ledger = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        if not isinstance(ledger, dict) or not ledger.get("run_id"):
            continue
        exp_status = ledger.get("status", "active")
        if status_filter is not None and exp_status != status_filter:
            continue
        summaries.append(
            {
                "run_id": ledger["run_id"],
                "status": exp_status,
                "closed_at": ledger.get("closed_at"),
                "close_reason": ledger.get("close_reason"),
                "metric": ledger.get("metric"),
                "direction": ledger.get("direction"),
                "total_iterations": len(ledger.get("iterations", [])),
                "best_score": ledger.get("best_score"),
                "plateau_triggered": bool(ledger.get("plateau_triggered", False)),
                "recommended_escalation": ledger.get("recommended_escalation", "continue"),
                "stalled_islands": ledger.get("stalled_islands", []),
                "islands_count": len(ledger.get("islands", {})),
            }
        )
    return summaries


def _last_verified_incumbent(ledger: dict[str, Any]) -> dict[str, Any] | None:
    best_iter = ledger.get("best_iteration")
    if best_iter is None:
        return None
    for it in ledger.get("iterations", []):
        if it.get("iteration") == best_iter:
            return {
                "iteration": it.get("iteration"),
                "island": it.get("island"),
                "score": it.get("score"),
                "commit": it.get("commit"),
                "hypothesis": it.get("hypothesis"),
            }
    return {
        "iteration": best_iter,
        "island": None,
        "score": ledger.get("best_score"),
        "commit": ledger.get("best_commit"),
        "hypothesis": None,
    }


def _closest_rejected_candidate(
    iterations: list[dict[str, Any]], direction: str
) -> dict[str, Any] | None:
    rejected = [
        it for it in iterations
        if it.get("status") == "revert" or bool(it.get("failed_gates"))
    ]
    if not rejected:
        return None

    def _rank(it: dict[str, Any]) -> tuple[float, int, int]:
        raw_score = float(it.get("score", 0.0))
        oriented = -raw_score if direction == "maximize" else raw_score
        gates = it.get("failed_gates") or []
        return (oriented, len(gates), int(it.get("iteration", 0)))

    best_rej = min(rejected, key=_rank)
    return {
        "iteration": best_rej.get("iteration"),
        "island": best_rej.get("island"),
        "score": best_rej.get("score"),
        "commit": best_rej.get("commit"),
        "hypothesis": best_rej.get("hypothesis"),
        "status": best_rej.get("status"),
        "failed_gates": list(best_rej.get("failed_gates") or []),
    }


def summarize_experiment(
    run_id: str,
    repo: Path | None = None,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    """Produce a structured JSON + PR-ready Markdown leaderboard summary across all islands."""
    _clean_id, _root, _resolved_state, _path, ledger = _open_ledger(run_id, repo, state_dir)
    direction = str(ledger.get("direction", "maximize"))
    iterations = list(ledger.get("iterations", []))
    islands = ledger.get("islands", {})

    def _island_sort_key(item: tuple[str, dict[str, Any]]) -> tuple[int, float, str]:
        name, data = item
        score = data.get("best_score")
        if score is None:
            return (1, 0.0, name)
        val = -float(score) if direction == "maximize" else float(score)
        return (0, val, name)

    leaderboard: list[dict[str, Any]] = []
    for name, data in sorted(islands.items(), key=_island_sort_key):
        leaderboard.append(
            {
                "island": name,
                "iterations_count": int(data.get("iterations_count", 0)),
                "best_score": data.get("best_score"),
                "best_commit": data.get("best_commit"),
                "best_iteration": data.get("best_iteration"),
                "consecutive_non_improving": int(data.get("consecutive_non_improving", 0)),
                "plateau_triggered": bool(data.get("plateau_triggered", False)),
                "recommended_escalation": str(data.get("recommended_escalation", "continue")),
            }
        )

    winning_iterations = [
        {
            "iteration": it.get("iteration"),
            "island": it.get("island"),
            "score": it.get("score"),
            "commit": it.get("commit"),
            "hypothesis": it.get("hypothesis"),
            "improved": bool(it.get("improved", False)),
            "improved_island": bool(it.get("improved_island", it.get("improved", False))),
        }
        for it in iterations
        if it.get("status") == "keep" and (it.get("improved") or it.get("improved_island"))
    ]

    kept_count = sum(1 for it in iterations if it.get("status") == "keep")
    reverted_count = sum(1 for it in iterations if it.get("status") == "revert")
    crashed_count = sum(1 for it in iterations if it.get("status") == "crash")
    exp_status = str(ledger.get("status", "active"))
    best_score = ledger.get("best_score")
    best_commit = ledger.get("best_commit")
    best_commit_short = str(best_commit)[:8] if best_commit else "-"
    last_verified_incumbent = _last_verified_incumbent(ledger)
    closest_rejected_candidate = _closest_rejected_candidate(iterations, direction)

    md_lines = [
        f"### Mallet Experiment Summary: `{ledger['run_id']}`",
        "",
        (
            f"- **Status:** `{exp_status}` | **Metric:** `{ledger['metric']}` (`{direction}`)"
            f" | **Best:** `{best_score}` (`{best_commit_short}`)"
        ),
        (
            f"- **Iterations:** {len(iterations)} total "
            f"({kept_count} keep / {reverted_count} revert / {crashed_count} crash)"
            f" | **Escalation:** `{ledger.get('recommended_escalation', 'continue')}`"
        ),
        "",
        "#### Island Leaderboard",
        "",
        "| Island | Iterations | Best Score | Best Commit | Plateau | Escalation |",
        "| --- | ---: | ---: | --- | --- | --- |",
    ]
    for row in leaderboard:
        c_short = f"`{str(row['best_commit'])[:8]}`" if row["best_commit"] else "-"
        sc_str = f"{row['best_score']}" if row["best_score"] is not None else "-"
        plat_str = "yes" if row["plateau_triggered"] else "no"
        md_lines.append(
            f"| `{row['island']}` | {row['iterations_count']} | {sc_str} | {c_short} | {plat_str} | `{row['recommended_escalation']}` |"
        )

    if closest_rejected_candidate is not None:
        rej_short = (
            f"`{str(closest_rejected_candidate['commit'])[:8]}`"
            if closest_rejected_candidate.get("commit")
            else "-"
        )
        gates_list = closest_rejected_candidate.get("failed_gates") or []
        gates_str = ", ".join(f"`{g}`" for g in gates_list) if gates_list else "none recorded"
        md_lines.append("")
        md_lines.append(
            f"- **Closest rejected candidate:** Iter #{closest_rejected_candidate['iteration']}"
            f" (`{closest_rejected_candidate['island']}`, {rej_short})"
            f" score `{closest_rejected_candidate['score']}` — failed gates: {gates_str}"
        )

    if winning_iterations:
        md_lines.extend(["", "#### Winning Progression", ""])
        for w in winning_iterations:
            c_short = f"`{str(w['commit'])[:8]}`" if w["commit"] else "-"
            hyp = w["hypothesis"] or "(no hypothesis)"
            scope_tag = "global+island" if w["improved"] else "island"
            md_lines.append(
                f"- Iter #{w['iteration']} (`{w['island']}`, {scope_tag}): **{w['score']}** ({c_short}) — {hyp}"
            )

    markdown = "\n".join(md_lines) + "\n"

    return {
        "ok": True,
        "run_id": ledger["run_id"],
        "status": exp_status,
        "metric": ledger["metric"],
        "direction": direction,
        "total_iterations": len(iterations),
        "kept_iterations": kept_count,
        "reverted_iterations": reverted_count,
        "crashed_iterations": crashed_count,
        "best_score": best_score,
        "best_commit": best_commit,
        "best_iteration": ledger.get("best_iteration"),
        "last_verified_incumbent": last_verified_incumbent,
        "closest_rejected_candidate": closest_rejected_candidate,
        "plateau_triggered": bool(ledger.get("plateau_triggered", False)),
        "recommended_escalation": str(ledger.get("recommended_escalation", "continue")),
        "stalled_islands": ledger.get("stalled_islands", []),
        "islands_leaderboard": leaderboard,
        "winning_iterations": winning_iterations,
        "markdown": markdown,
    }


def _best_hypothesis_for_island(
    iterations: list[dict[str, Any]], island_name: str, best_iter: int | None
) -> str | None:
    if best_iter is not None:
        for it in iterations:
            if it.get("iteration") == best_iter and it.get("island") == island_name:
                return it.get("hypothesis")
    return None


def compare_islands(
    run_id: str,
    island_a: str,
    island_b: str,
    repo: Path | None = None,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    """Compare two islands in an experiment ledger and return delta, winner, and winning lineage."""
    _clean_id, _root, _resolved_state, _path, ledger = _open_ledger(run_id, repo, state_dir)
    islands = ledger.get("islands", {})
    if island_a not in islands:
        raise ValueError(
            f"Island '{island_a}' not found in experiment '{run_id}'. Available: {sorted(islands)}"
        )
    if island_b not in islands:
        raise ValueError(
            f"Island '{island_b}' not found in experiment '{run_id}'. Available: {sorted(islands)}"
        )

    direction = str(ledger.get("direction", "maximize"))
    iterations = list(ledger.get("iterations", []))
    data_a = islands[island_a]
    data_b = islands[island_b]
    score_a = data_a.get("best_score")
    score_b = data_b.get("best_score")

    if score_a is None and score_b is None:
        delta: float | None = None
        winner = "tie"
    elif score_a is None:
        delta = None
        winner = island_b
    elif score_b is None:
        delta = None
        winner = island_a
    else:
        delta = round(float(score_b) - float(score_a), 6)
        if float(score_a) == float(score_b):
            winner = "tie"
        elif direction == "maximize":
            winner = island_a if float(score_a) > float(score_b) else island_b
        else:
            winner = island_a if float(score_a) < float(score_b) else island_b

    return {
        "ok": True,
        "run_id": ledger["run_id"],
        "metric": ledger["metric"],
        "direction": direction,
        "island_a": {"name": island_a, **data_a},
        "island_b": {"name": island_b, **data_b},
        "delta": delta,
        "winner": winner,
        "winning_commits": {
            island_a: data_a.get("best_commit"),
            island_b: data_b.get("best_commit"),
        },
        "winning_hypotheses": {
            island_a: _best_hypothesis_for_island(iterations, island_a, data_a.get("best_iteration")),
            island_b: _best_hypothesis_for_island(iterations, island_b, data_b.get("best_iteration")),
        },
    }
