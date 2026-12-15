"""Thin CLI subparser and dispatcher for `mallet eval` (taxonomy, registry, matrix, splits)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional


def _add_state_args(p: Any, add_common_state_args: Any, format_choices: tuple[str, ...] = ("text", "json")) -> None:
    if add_common_state_args is not None:
        add_common_state_args(p, format_choices=format_choices)
        return
    p.add_argument("--repo", type=Path, default=None, help="Target repository path (default: cwd).")
    p.add_argument("--state-dir", type=Path, default=None, help="External Mallet state directory.")
    p.add_argument("--format", choices=format_choices, default="text", help="Output format.")


def register_eval_subparser(subparsers: Any, add_common_state_args: Any = None) -> None:
    """Register `mallet eval taxonomy|register|list|validate|matrix|split|check-splits`."""
    p_eval = subparsers.add_parser(
        "eval",
        help="7x7 eval taxonomy, suite registry, anti-gaming validation, coverage matrix, and deterministic splits.",
    )
    esub = p_eval.add_subparsers(dest="eval_cmd", required=True)

    p_tax = esub.add_parser("taxonomy", help="Display the canonical 7x7 eval kinds and categories taxonomy.")
    p_tax.add_argument("--format", choices=("text", "json"), default="text")

    p_reg = esub.add_parser("register", help="Register or update a typed eval suite in <state-dir>/evals/.")
    p_reg.add_argument("--eval-id", required=True, help="Unique eval suite slug ID.")
    p_reg.add_argument("--kind", required=True, help="Eval kind (see 'mallet eval taxonomy').")
    p_reg.add_argument("--category", required=True, help="Eval category (see 'mallet eval taxonomy').")
    p_reg.add_argument("--primary-metric", required=True, help="Primary scalar metric name.")
    p_reg.add_argument("--direction", choices=("maximize", "minimize"), default="maximize")
    p_reg.add_argument("--lock-id", default="", help="Verifier lock ID protecting this eval suite.")
    p_reg.add_argument("--split", choices=("dev", "heldout", "calibration"), default="heldout")
    p_reg.add_argument("--safety-floor", type=float, default=None, help="Hard safety/security floor.")
    p_reg.add_argument("--min-runs", type=int, default=None, help="Minimum repeated runs (statistical-benchmark).")
    p_reg.add_argument("--interleaved", action="store_true", default=False, help="Mark interleaved A/B execution.")
    p_reg.add_argument("--judge-model", default="", help="LLM judge model name (rubric-llm-judge).")
    p_reg.add_argument("--calibration-min-kappa", type=float, default=None, help="Min Cohen's kappa for judge calibration.")
    p_reg.add_argument("--checks-process", action="store_true", default=False, help="Mark trajectory/process verification.")
    p_reg.add_argument("--blinded", action="store_true", default=False, help="Mark blinded human evaluation.")
    p_reg.add_argument("--command", dest="eval_command", default="", help="Optional shell command to execute this eval suite.")
    _add_state_args(p_reg, add_common_state_args)

    p_lst = esub.add_parser("list", help="List registered eval suites.")
    p_lst.add_argument("--kind", default="", help="Optional eval kind filter.")
    p_lst.add_argument("--category", default="", help="Optional eval category filter.")
    _add_state_args(p_lst, add_common_state_args)

    p_val = esub.add_parser("validate", help="Validate registered eval suites against per-kind anti-gaming invariants.")
    _add_state_args(p_val, add_common_state_args)

    p_mat = esub.add_parser("matrix", help="Render the 7x7 Category x Kind eval coverage matrix and blind spots.")
    _add_state_args(p_mat, add_common_state_args, format_choices=("text", "json", "markdown"))

    p_spl = esub.add_parser("split", help="Create a deterministic train/val/test split manifest.")
    p_spl.add_argument("--split-id", required=True, help="Unique split identifier.")
    p_spl.add_argument("--inputs", nargs="+", required=True, help="Repo-relative file/glob pattern(s) or JSONL path.")
    p_spl.add_argument("--seed", type=int, default=42, help="Deterministic hash seed (default: 42).")
    p_spl.add_argument("--ratios", default="60,20,20", help="Comma-separated train,val,test ratios (default: 60,20,20).")
    p_spl.add_argument("--stratify-by", default="", help="Optional JSONL field name to stratify splits by.")
    _add_state_args(p_spl, add_common_state_args)

    p_chk = esub.add_parser("check-splits", help="Verify zero train/val/test leakage and optional test-split lock.")
    p_chk.add_argument("--split-id", required=True, help="Split identifier to verify.")
    p_chk.add_argument("--lock-test", action="store_true", default=False, help="Create or verify a verifier lock on the split.")
    _add_state_args(p_chk, add_common_state_args)


def _parse_ratios(raw: str) -> tuple[int, int, int]:
    parts = [p.strip() for p in str(raw).split(",") if p.strip()]
    if len(parts) != 3:
        raise ValueError(f"--ratios must be 3 comma-separated integers (train,val,test), got {raw!r}")
    vals = tuple(int(p) for p in parts)
    return (vals[0], vals[1], vals[2])


def _render_taxonomy_text(data: dict[str, Any]) -> str:
    kinds = data.get("kinds") or {}
    cats = data.get("categories") or []
    lines = [f"Mallet Eval Taxonomy: {len(kinds)} kinds x {len(cats)} categories"]
    lines.append("Kinds:")
    for k, meta in (kinds.items() if isinstance(kinds, dict) else []):
        desc = meta.get("description", "") if isinstance(meta, dict) else str(meta)
        lines.append(f"  - {k}: {desc}")
    lines.append("Categories: " + ", ".join(str(c) for c in cats))
    return "\n".join(lines)


def _render_list_text(data: dict[str, Any]) -> str:
    suites = data.get("suites") or []
    lines = [f"Mallet Eval Suites: {len(suites)}"]
    for s in suites:
        lines.append(f"  - {s.get('eval_id')} [{s.get('kind')} / {s.get('category')}] metric={s.get('primary_metric')} ({s.get('direction')})")
    return "\n".join(lines)


def _render_validate_text(data: dict[str, Any]) -> str:
    st = "PASS" if data.get("ok") else "FAIL"
    lines = [f"Mallet Eval Validate [{st}]: {data.get('passed', 0)}/{data.get('total', 0)} passed, {data.get('failed', 0)} failed"]
    for r in data.get("results") or []:
        mark = "OK" if r.get("ok") else "FAIL"
        errs = "; ".join(r.get("errors") or [])
        suffix = f" ({errs})" if errs else ""
        lines.append(f"  - [{mark}] {r.get('eval_id')} ({r.get('kind')}){suffix}")
    return "\n".join(lines)


def _render_split_text(data: dict[str, Any]) -> str:
    splits = data.get("splits") or {}
    counts = {k: len(v) for k, v in splits.items()} if isinstance(splits, dict) else data.get("counts") or {}
    return f"Mallet Eval Split: {data.get('split_id')} (seed={data.get('seed')}, counts={counts})"


def _render_check_splits_text(data: dict[str, Any]) -> str:
    st = "PASS" if data.get("ok") else "FAIL"
    return (
        f"Mallet Eval Split Check [{st}]: {data.get('split_id')} | "
        f"exact_overlaps={len(data.get('exact_overlaps') or [])}, "
        f"near_dupes={len(data.get('near_duplicate_leaks') or [])}, "
        f"test_lock_ok={data.get('test_lock_ok')}"
    )


def handle_eval_command(args: Any, repo: Optional[Path] = None, state_dir: Optional[Path] = None) -> int:
    """Dispatch `mallet eval` subcommands and return process exit code."""
    use_repo = getattr(args, "repo", None) or repo or Path(".")
    use_state = getattr(args, "state_dir", None) or state_dir
    fmt = getattr(args, "format", "text")

    if args.eval_cmd == "taxonomy":
        from .eval_registry import get_eval_taxonomy

        res = get_eval_taxonomy()
        print(json.dumps(res, indent=2) if fmt == "json" else _render_taxonomy_text(res))
        return 0

    if args.eval_cmd == "register":
        from .eval_registry import register_eval_suite

        guardrails: dict[str, Any] = {}
        if args.min_runs is not None:
            guardrails["min_runs"] = args.min_runs
        if args.interleaved:
            guardrails["interleaved"] = True
        if args.checks_process:
            guardrails["checks_process"] = True
        if args.blinded:
            guardrails["blinded"] = True
        judge_cfg: Optional[dict[str, Any]] = None
        if args.judge_model or args.calibration_min_kappa is not None:
            judge_cfg = {}
            if args.judge_model:
                judge_cfg["model"] = args.judge_model
            if args.calibration_min_kappa is not None:
                judge_cfg["calibration_min_kappa"] = args.calibration_min_kappa
        res = register_eval_suite(
            use_repo,
            eval_id=args.eval_id,
            kind=args.kind,
            category=args.category,
            primary_metric=args.primary_metric,
            direction=args.direction,
            lock_id=args.lock_id,
            split=args.split,
            guardrails=guardrails or None,
            judge_config=judge_cfg,
            safety_floor=args.safety_floor,
            command=args.eval_command,
            state_dir=use_state,
        )
        print(json.dumps(res, indent=2) if fmt == "json" else f"Registered eval suite {res.get('eval_id')} [{res.get('kind')} / {res.get('category')}]")
        return 0

    if args.eval_cmd == "list":
        from .eval_registry import list_eval_suites

        res = list_eval_suites(use_repo, kind=args.kind, category=args.category, state_dir=use_state)
        print(json.dumps(res, indent=2) if fmt == "json" else _render_list_text(res))
        return 0

    if args.eval_cmd == "validate":
        from .eval_registry import validate_eval_suites

        res = validate_eval_suites(use_repo, state_dir=use_state)
        print(json.dumps(res, indent=2) if fmt == "json" else _render_validate_text(res))
        return 0 if res.get("ok") else 1

    if args.eval_cmd == "matrix":
        from .eval_registry import build_eval_matrix, render_eval_matrix_markdown, render_eval_matrix_text

        res = build_eval_matrix(use_repo, state_dir=use_state)
        if fmt == "json":
            print(json.dumps(res, indent=2))
        elif fmt == "markdown":
            print(render_eval_matrix_markdown(res))
        else:
            print(render_eval_matrix_text(res))
        return 0

    if args.eval_cmd == "split":
        from .eval_splits import create_eval_split

        res = create_eval_split(
            use_repo,
            split_id=args.split_id,
            input_paths=list(args.inputs),
            seed=args.seed,
            ratios=_parse_ratios(args.ratios),
            stratify_by=args.stratify_by,
            state_dir=use_state,
        )
        print(json.dumps(res, indent=2) if fmt == "json" else _render_split_text(res))
        return 0

    if args.eval_cmd == "check-splits":
        from .eval_splits import check_eval_splits

        res = check_eval_splits(use_repo, split_id=args.split_id, lock_test=args.lock_test, state_dir=use_state)
        print(json.dumps(res, indent=2) if fmt == "json" else _render_check_splits_text(res))
        return 0 if res.get("ok") else 1

    raise ValueError(f"Unsupported eval subcommand: {args.eval_cmd!r}")
