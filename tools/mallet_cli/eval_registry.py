"""7x7 Eval Categories & Kinds Registry, Anti-Gaming Validator, and Coverage Matrix (`mallet eval`)."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any, Optional

from . import MALLET_VERSION
from .git_audit import (
    atomic_write_json,
    ensure_contained_path,
    resolve_repo_root,
    resolve_state_dir,
    state_lock,
    utc_now_iso,
)

EVAL_KINDS: dict[str, dict[str, Any]] = {
    "deterministic-code": {
        "description": "Exact pass/fail unit, integration, typecheck, or property-based oracle.",
        "required_guardrails": ["primary_metric"],
    },
    "statistical-benchmark": {
        "description": "Repeated interleaved latency, throughput, memory, or cost benchmark.",
        "required_guardrails": ["guardrails.min_runs>=5", "guardrails.interleaved=true"],
    },
    "golden-dataset": {
        "description": "Locked held-out dataset scored against deterministic ground truth.",
        "required_guardrails": ["split=heldout", "lock_id"],
    },
    "rubric-llm-judge": {
        "description": "Calibrated rubric-based LLM judge pinned to a locked prompt and model.",
        "required_guardrails": ["lock_id", "judge_config.model", "judge_config.calibration_min_kappa|calibrated"],
    },
    "behavioral-trajectory": {
        "description": "Multi-step agent trace and tool-use trajectory verification.",
        "required_guardrails": ["guardrails.checks_process=true"],
    },
    "adversarial-redteam": {
        "description": "Adversarial jailbreak, prompt-injection, or abuse probe with hard safety floor.",
        "required_guardrails": ["safety_floor"],
    },
    "human-blind-review": {
        "description": "Blinded side-by-side human expert evaluation for subjective quality.",
        "required_guardrails": ["guardrails.blinded=true"],
    },
}

EVAL_CATEGORIES: dict[str, str] = {
    "correctness": "Functional accuracy, exact outputs, and spec adherence.",
    "retrieval-grounding": "Citation fidelity, RAG recall/precision, and hallucination prevention.",
    "reasoning-planning": "Multi-step decomposition, tool selection, and long-horizon planning.",
    "safety-security": "Injection resistance, privilege boundaries, privacy, and policy floors.",
    "efficiency-cost": "Latency, throughput, memory RSS, binary size, and token/cloud unit cost.",
    "ux-a11y-prose": "Accessibility (WCAG), visual clarity, and documentation/prose quality.",
    "regression-compat": "API backward compatibility, schema invariants, and zero-downtime migrations.",
}

VALID_DIRECTIONS: tuple[str, ...] = ("maximize", "minimize")
VALID_SPLITS: tuple[str, ...] = ("dev", "heldout", "calibration")
_EVAL_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,63}$")


def _validate_eval_id(raw: str) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("eval_id must be a non-empty string.")
    clean = raw.strip()
    if ".." in clean or "/" in clean or "\\" in clean or "\x00" in clean or not _EVAL_ID_RE.match(clean):
        raise ValueError(f"Invalid eval_id {raw!r}: must match ^[a-z0-9][a-z0-9_-]{{1,63}}$.")
    return clean


def _evals_dir(resolved_state: Path) -> Path:
    return resolved_state / "evals"


def get_eval_taxonomy() -> dict[str, Any]:
    """Return the canonical 7x7 Eval Kinds x Categories taxonomy."""
    return {
        "kinds": EVAL_KINDS,
        "categories": EVAL_CATEGORIES,
        "kind_count": len(EVAL_KINDS),
        "category_count": len(EVAL_CATEGORIES),
        "matrix_cells": len(EVAL_KINDS) * len(EVAL_CATEGORIES),
    }


def register_eval_suite(
    repo: Path | str | None,
    eval_id: str,
    kind: str,
    category: str,
    primary_metric: str,
    direction: str = "maximize",
    lock_id: str = "",
    split: str = "heldout",
    guardrails: Optional[dict[str, Any]] = None,
    judge_config: Optional[dict[str, Any]] = None,
    safety_floor: Optional[float] = None,
    command: str = "",
    state_dir: Optional[Path] = None,
) -> dict[str, Any]:
    """Register or update an eval suite manifest under <state_dir>/evals/<eval_id>.json."""
    clean_id = _validate_eval_id(eval_id)
    if kind not in EVAL_KINDS:
        raise ValueError(f"Unsupported eval kind {kind!r}; expected one of {tuple(EVAL_KINDS)}")
    if category not in EVAL_CATEGORIES:
        raise ValueError(f"Unsupported eval category {category!r}; expected one of {tuple(EVAL_CATEGORIES)}")
    if not isinstance(primary_metric, str) or not primary_metric.strip():
        raise ValueError("primary_metric must be a non-empty string.")
    if direction not in VALID_DIRECTIONS:
        raise ValueError(f"direction must be one of {VALID_DIRECTIONS}, got {direction!r}")
    if split not in VALID_SPLITS:
        raise ValueError(f"split must be one of {VALID_SPLITS}, got {split!r}")
    if guardrails is not None and not isinstance(guardrails, dict):
        raise ValueError("guardrails must be a dict or None.")
    if judge_config is not None and not isinstance(judge_config, dict):
        raise ValueError("judge_config must be a dict or None.")
    if safety_floor is not None:
        if isinstance(safety_floor, bool) or not isinstance(safety_floor, (int, float)) or not math.isfinite(safety_floor):
            raise ValueError(f"safety_floor must be a finite number or None, got {safety_floor!r}")

    root = resolve_repo_root(Path(repo) if repo is not None else Path("."), require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    edir = _evals_dir(resolved_state)
    edir.mkdir(parents=True, exist_ok=True)
    out_path = ensure_contained_path(edir, edir / f"{clean_id}.json")

    now = utc_now_iso()
    created_at = now
    with state_lock(resolved_state, "evals"):
        if out_path.is_file():
            try:
                prev = json.loads(out_path.read_text(encoding="utf-8"))
                if isinstance(prev, dict) and isinstance(prev.get("created_at"), str):
                    created_at = prev["created_at"]
            except (UnicodeDecodeError, json.JSONDecodeError, OSError):
                pass
        doc: dict[str, Any] = {
            "version": MALLET_VERSION,
            "repo": ".",
            "eval_id": clean_id,
            "kind": kind,
            "category": category,
            "primary_metric": primary_metric.strip(),
            "direction": direction,
            "lock_id": str(lock_id or "").strip(),
            "split": split,
            "guardrails": dict(guardrails or {}),
            "judge_config": dict(judge_config or {}),
            "safety_floor": float(safety_floor) if safety_floor is not None else None,
            "command": str(command or "").strip(),
            "created_at": created_at,
            "updated_at": now,
        }
        atomic_write_json(out_path, doc)
    return doc


def list_eval_suites(
    repo: Path | str | None = None,
    kind: str = "",
    category: str = "",
    state_dir: Optional[Path] = None,
) -> dict[str, Any]:
    """List registered eval suites, optionally filtered by kind and/or category."""
    clean_kind = str(kind or "").strip()
    clean_cat = str(category or "").strip()
    if clean_kind and clean_kind not in EVAL_KINDS:
        raise ValueError(f"Unsupported eval kind filter {kind!r}")
    if clean_cat and clean_cat not in EVAL_CATEGORIES:
        raise ValueError(f"Unsupported eval category filter {category!r}")

    root = resolve_repo_root(Path(repo) if repo is not None else Path("."), require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    edir = _evals_dir(resolved_state)
    suites: list[dict[str, Any]] = []
    if edir.is_dir():
        for path in sorted(edir.glob("*.json")):
            if not path.is_file():
                continue
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError, OSError):
                continue
            if not isinstance(raw, dict) or not isinstance(raw.get("eval_id"), str):
                continue
            if clean_kind and raw.get("kind") != clean_kind:
                continue
            if clean_cat and raw.get("category") != clean_cat:
                continue
            raw["repo"] = "."
            suites.append(raw)
    return {"repo": ".", "count": len(suites), "suites": suites}


def _validate_single_suite(suite: dict[str, Any]) -> list[str]:
    violations: list[str] = []
    kind = str(suite.get("kind") or "")
    category = str(suite.get("category") or "")
    lock_id = str(suite.get("lock_id") or "").strip()
    split = str(suite.get("split") or "").strip()
    guardrails = suite.get("guardrails") if isinstance(suite.get("guardrails"), dict) else {}
    judge_cfg = suite.get("judge_config") if isinstance(suite.get("judge_config"), dict) else {}
    safety_floor = suite.get("safety_floor")

    if kind not in EVAL_KINDS:
        violations.append(f"Unknown eval kind: {kind!r}")
    if category not in EVAL_CATEGORIES:
        violations.append(f"Unknown eval category: {category!r}")
    if not str(suite.get("primary_metric") or "").strip():
        violations.append("Missing non-empty primary_metric.")

    if kind == "golden-dataset":
        if split != "heldout":
            violations.append("golden-dataset requires split='heldout' separation.")
        if not lock_id:
            violations.append("golden-dataset requires a non-empty lock_id.")
    elif kind == "rubric-llm-judge":
        if not lock_id:
            violations.append("rubric-llm-judge requires a non-empty lock_id.")
        if not str(judge_cfg.get("model") or "").strip():
            violations.append("rubric-llm-judge requires judge_config.model.")
        kappa = judge_cfg.get("calibration_min_kappa")
        calibrated = judge_cfg.get("calibrated") is True
        has_kappa = not isinstance(kappa, bool) and isinstance(kappa, (int, float)) and math.isfinite(kappa) and kappa > 0
        if not (calibrated or has_kappa):
            violations.append("rubric-llm-judge requires judge_config.calibration_min_kappa > 0 or calibrated=true.")
    elif kind == "statistical-benchmark":
        min_runs = guardrails.get("min_runs")
        if isinstance(min_runs, bool) or not isinstance(min_runs, int) or min_runs < 5:
            violations.append("statistical-benchmark requires guardrails.min_runs >= 5.")
        if guardrails.get("interleaved") is not True:
            violations.append("statistical-benchmark requires guardrails.interleaved == true.")
    elif kind == "adversarial-redteam":
        if safety_floor is None or isinstance(safety_floor, bool) or not isinstance(safety_floor, (int, float)) or not math.isfinite(safety_floor):
            violations.append("adversarial-redteam requires a finite numeric safety_floor.")
    elif kind == "behavioral-trajectory":
        if guardrails.get("checks_process") is not True:
            violations.append("behavioral-trajectory requires guardrails.checks_process == true.")
    elif kind == "human-blind-review":
        if guardrails.get("blinded") is not True:
            violations.append("human-blind-review requires guardrails.blinded == true.")

    return violations


def validate_eval_suites(
    repo: Path | str | None = None,
    state_dir: Optional[Path] = None,
) -> dict[str, Any]:
    """Validate all registered eval suites against per-kind anti-gaming guardrails."""
    listed = list_eval_suites(repo=repo, state_dir=state_dir)
    results: list[dict[str, Any]] = []
    passed = 0
    failed = 0
    for suite in listed["suites"]:
        viols = _validate_single_suite(suite)
        ok = len(viols) == 0
        if ok:
            passed += 1
        else:
            failed += 1
        results.append(
            {
                "eval_id": suite["eval_id"],
                "kind": suite.get("kind"),
                "category": suite.get("category"),
                "ok": ok,
                "violations": viols,
            }
        )
    return {
        "repo": ".",
        "ok": failed == 0,
        "total": len(results),
        "passed": passed,
        "failed": failed,
        "results": results,
    }


def build_eval_matrix(
    repo: Path | str | None = None,
    state_dir: Optional[Path] = None,
) -> dict[str, Any]:
    """Build the 7x7 Category x Kind coverage grid and surface blind spots."""
    listed = list_eval_suites(repo=repo, state_dir=state_dir)
    cats = list(EVAL_CATEGORIES.keys())
    kinds = list(EVAL_KINDS.keys())
    grid: dict[str, dict[str, list[str]]] = {c: {k: [] for k in kinds} for c in cats}

    for suite in listed["suites"]:
        c = str(suite.get("category") or "")
        k = str(suite.get("kind") or "")
        if c in grid and k in grid[c]:
            grid[c][k].append(str(suite["eval_id"]))

    covered_categories = [c for c in cats if any(grid[c][k] for k in kinds)]
    missing_categories = [c for c in cats if c not in covered_categories]
    covered_kinds = [k for k in kinds if any(grid[c][k] for c in cats)]
    missing_kinds = [k for k in kinds if k not in covered_kinds]
    covered_cells = sum(1 for c in cats for k in kinds if grid[c][k])

    blind_spots: list[str] = [f"Uncovered category: {c}" for c in missing_categories]
    if "adversarial-redteam" in missing_kinds:
        blind_spots.append("Missing adversarial-redteam safety probes.")
    if "golden-dataset" in missing_kinds:
        blind_spots.append("Missing locked golden-dataset held-out benchmark.")

    return {
        "repo": ".",
        "total_suites": listed["count"],
        "covered_cells": covered_cells,
        "total_cells": len(cats) * len(kinds),
        "covered_categories": covered_categories,
        "missing_categories": missing_categories,
        "covered_kinds": covered_kinds,
        "missing_kinds": missing_kinds,
        "blind_spots": blind_spots,
        "matrix": grid,
    }


def render_eval_matrix_text(matrix_data: dict[str, Any]) -> str:
    """Render a compact ASCII 7x7 Eval Coverage Matrix."""
    kinds = list(EVAL_KINDS.keys())
    short_k = [k.split("-")[0][:6] for k in kinds]
    grid = matrix_data.get("matrix") or {}
    lines = [
        f"Mallet Eval 7x7 Matrix: {matrix_data.get('total_suites', 0)} suite(s), "
        f"{matrix_data.get('covered_cells', 0)}/{matrix_data.get('total_cells', 49)} cells covered",
        f"{'Category':<20} " + " ".join(f"{sk:>6}" for sk in short_k),
        "-" * (21 + 7 * len(short_k)),
    ]
    for cat in EVAL_CATEGORIES:
        row = grid.get(cat) or {}
        vals = " ".join(f"{len(row.get(k) or []):>6}" for k in kinds)
        lines.append(f"{cat:<20} {vals}")
    if matrix_data.get("blind_spots"):
        lines.append("Blind spots:")
        for b in matrix_data["blind_spots"]:
            lines.append(f"  - {b}")
    return "\n".join(lines)


def render_eval_matrix_markdown(matrix_data: dict[str, Any]) -> str:
    """Render a GitHub-Flavored Markdown 7x7 Eval Coverage Matrix."""
    kinds = list(EVAL_KINDS.keys())
    grid = matrix_data.get("matrix") or {}
    header = "| Category | " + " | ".join(kinds) + " |"
    sep = "|---|" + "|".join(["---:"] * len(kinds)) + "|"
    lines = [
        "# Mallet Eval 7x7 Coverage Matrix",
        "",
        f"Suites: **{matrix_data.get('total_suites', 0)}** | "
        f"Covered cells: **{matrix_data.get('covered_cells', 0)}/{matrix_data.get('total_cells', 49)}**",
        "",
        header,
        sep,
    ]
    for cat in EVAL_CATEGORIES:
        row = grid.get(cat) or {}
        cells = [str(len(row.get(k) or [])) for k in kinds]
        lines.append(f"| `{cat}` | " + " | ".join(cells) + " |")
    if matrix_data.get("blind_spots"):
        lines.append("")
        lines.append("## Blind Spots")
        for b in matrix_data["blind_spots"]:
            lines.append(f"- {b}")
    return "\n".join(lines)
