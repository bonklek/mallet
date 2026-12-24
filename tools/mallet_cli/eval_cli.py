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

    p_chk = esub.add_parser("check-splits", help="Verify train/val/test leakage and any existing test-split lock.")
    p_chk.add_argument("--split-id", required=True, help="Split identifier to verify.")
    p_chk.add_argument("--lock-test", action="store_true", default=False, help="Create the initial test-split lock; existing locks are always checked.")
    _add_state_args(p_chk, add_common_state_args)

    p_bp = esub.add_parser("blind-pack", help="Create a blinded A/B review pack with a sealed external answer key.")
    p_bp.add_argument("--gold", type=Path, required=True, help="Gold reference directory or JSONL file.")
    p_bp.add_argument("--candidates", type=Path, required=True, help="Candidate output directory or JSONL file.")
    p_bp.add_argument("--output", type=Path, required=True, help="Reviewer-facing blinded output directory.")
    p_bp.add_argument("--seed", type=int, default=42, help="Deterministic A/B shuffle seed (default: 42).")
    p_bp.add_argument("--pack-id", default=None, help="Optional blind pack ID.")
    _add_state_args(p_bp, add_common_state_args)

    p_bl = esub.add_parser("blind-lint", help="Lint a blinded review pack for identifying cues or home-path leaks.")
    p_bl.add_argument("--pack", type=Path, required=True, help="Blinded pack directory to lint.")
    p_bl.add_argument("--forbidden-term", dest="forbidden_terms", action="append", default=[], help="Extra forbidden term (repeatable).")
    p_bl.add_argument("--format", choices=("text", "json"), default="text")

    p_bs = esub.add_parser("blind-score", help="Score reviewer blind guesses against the sealed answer key.")
    p_bs.add_argument("--pack-id", required=True, help="Blind pack ID to score.")
    p_bs.add_argument("--guesses", type=Path, required=True, help="JSON or JSONL file of reviewer guesses.")
    p_bs.add_argument("--alpha", type=float, default=0.05, help="Two-sided binomial significance level (default: 0.05).")
    p_bs.add_argument("--pack", type=Path, default=None, help="Optional pack dir to verify SHA-256 item digests.")
    _add_state_args(p_bs, add_common_state_args)

    p_gh = esub.add_parser("goodhart-check", help="Detect Goodhart gap between automated pass rate and blind human score.")
    p_gh.add_argument("--auto-scores", type=Path, required=True, help="JSON file of automated evaluation scores.")
    p_gh.add_argument("--blind-result", type=Path, required=True, help="JSON file from 'mallet eval blind-score'.")
    p_gh.add_argument("--auto-threshold", type=float, default=0.80, help="Automated pass-rate threshold (default: 0.80).")
    p_gh.add_argument("--format", choices=("text", "json"), default="text")

    p_mt = esub.add_parser("meta-test", help="Meta-evaluate an evaluator command on labeled positive/negative controls.")
    p_mt.add_argument("--eval-cmd", dest="meta_eval_cmd", required=True, help="Shell command for the evaluator under test.")
    p_mt.add_argument("--controls", type=Path, required=True, help="JSONL file of labeled control cases.")
    p_mt.add_argument("--min-kappa", type=float, default=0.6, help="Minimum Cohen's kappa (default: 0.6).")
    p_mt.add_argument("--min-tpr", type=float, default=0.8, help="Minimum true-positive rate (default: 0.8).")
    p_mt.add_argument("--min-tnr", type=float, default=0.8, help="Minimum true-negative rate (default: 0.8).")
    p_mt.add_argument("--repo", type=Path, default=None, help="Target repository path (default: cwd).")
    p_mt.add_argument("--format", choices=("text", "json"), default="text")

    p_bc = esub.add_parser("bias-check", help="Audit an evaluator for position-swap or invariance bias.")
    bc_grp = p_bc.add_mutually_exclusive_group(required=True)
    bc_grp.add_argument("--swap", action="store_true", default=False, help="Run A/B vs B/A position-swap bias audit.")
    bc_grp.add_argument("--invariance", action="store_true", default=False, help="Run baseline vs perturbed invariance audit.")
    p_bc.add_argument("--results-ab", type=Path, default=None, help="JSON/JSONL file of A/B pairwise results (--swap).")
    p_bc.add_argument("--results-ba", type=Path, default=None, help="JSON/JSONL file of B/A pairwise results (--swap).")
    p_bc.add_argument("--max-bias", type=float, default=0.10, help="Max allowed swap inconsistency/position bias (default: 0.10).")
    p_bc.add_argument("--baseline-scores", type=Path, default=None, help="JSON/JSONL baseline scores (--invariance).")
    p_bc.add_argument("--perturbed-scores", type=Path, default=None, help="JSON/JSONL perturbed scores (--invariance).")
    p_bc.add_argument("--max-drift", type=float, default=0.05, help="Max allowed mean drift or flip rate (default: 0.05).")
    p_bc.add_argument("--format", choices=("text", "json"), default="text")

    p_cal = esub.add_parser("calibrate", help="Compute Rogan-Gladen bias-corrected pass rate and 95%% CI.")
    p_cal.add_argument("--raw-pass-rate", type=float, required=True, help="Observed raw pass rate in [0, 1].")
    p_cal.add_argument("--n", type=int, required=True, help="Evaluation sample size (> 0).")
    p_cal.add_argument("--tpr", type=float, required=True, help="Judge true-positive rate on calibration set.")
    p_cal.add_argument("--tnr", type=float, required=True, help="Judge true-negative rate on calibration set.")
    p_cal.add_argument("--val-pos", type=int, default=50, help="Positive calibration sample count (default: 50).")
    p_cal.add_argument("--val-neg", type=int, default=50, help="Negative calibration sample count (default: 50).")
    p_cal.add_argument("--format", choices=("text", "json"), default="text")

    p_run = esub.add_parser("run", help="Execute registered eval suites with filtering, timeout, and JSONL recording.")
    p_run.add_argument("--suite", dest="suites", action="append", default=[], help="Registered eval suite ID to run (repeatable).")
    p_run.add_argument("--all", dest="run_all", action="store_true", default=False, help="Run all registered eval suites.")
    p_run.add_argument("--category", default=None, help="Filter suites by eval category.")
    p_run.add_argument("--kind", default=None, help="Filter suites by eval kind.")
    p_run.add_argument("--timeout", type=int, default=120, help="Per-suite execution timeout in seconds (default: 120).")
    p_run.add_argument("--record", action="store_true", default=False, help="Append redacted run record to <state-dir>/evals/runs.jsonl.")
    _add_state_args(p_run, add_common_state_args)

    p_rec = esub.add_parser("record-split-evaluation", help="Record a completed split evaluation by candidate digest.")
    p_rec.add_argument("--split-id", required=True, help="Registered split identifier.")
    p_rec.add_argument("--candidate-digest", required=True, help="Stable digest of the evaluated candidate content.")
    p_rec.add_argument("--split-name", choices=("train", "val", "test"), default="test")
    p_rec.add_argument("--branch", default=None, help="Optional branch label.")
    _add_state_args(p_rec, add_common_state_args)

    p_rep = esub.add_parser("split-reuse-report", help="Report candidate and replay counts for a registered split.")
    p_rep.add_argument("--split-id", required=True, help="Registered split identifier.")
    p_rep.add_argument("--split-name", choices=("train", "val", "test"), default="test")
    _add_state_args(p_rep, add_common_state_args)


def _parse_ratios(raw: str) -> tuple[int, int, int]:
    parts = [p.strip() for p in str(raw).split(",") if p.strip()]
    if len(parts) != 3:
        raise ValueError(f"--ratios must be 3 comma-separated integers (train,val,test), got {raw!r}")
    vals = tuple(int(p) for p in parts)
    return (vals[0], vals[1], vals[2])


def _load_records(path: Path) -> list[dict[str, Any]]:
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        return []
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return [json.loads(ln) for ln in text.splitlines() if ln.strip()]
    if isinstance(parsed, list):
        return [x for x in parsed if isinstance(x, dict)]
    if isinstance(parsed, dict):
        for key in ("guesses", "results", "scores", "items"):
            if isinstance(parsed.get(key), list):
                return [x for x in parsed[key] if isinstance(x, dict)]
    raise ValueError(f"Expected JSON array or JSONL records in {path}")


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
        + (f" | input_drift={data['input_drift']}" if data.get("input_drift") else "")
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

    if args.eval_cmd == "blind-pack":
        from .eval_blind import create_blind_pack

        res = create_blind_pack(
            use_repo, gold_source=args.gold, candidate_source=args.candidates,
            output_dir=args.output, seed=args.seed, pack_id=args.pack_id, state_dir=use_state,
        )
        print(json.dumps(res, indent=2) if fmt == "json" else f"Mallet Blind Pack: {res.get('pack_id')} (pairs={res.get('pair_count', len(res.get('pairs') or []))})")
        return 0

    if args.eval_cmd == "blind-lint":
        from .eval_blind import lint_blind_pack

        res = lint_blind_pack(args.pack, forbidden_terms=args.forbidden_terms or None)
        st = "PASS" if res.get("ok") else "FAIL"
        print(json.dumps(res, indent=2) if fmt == "json" else f"Mallet Blind Lint [{st}]: checked={res.get('checked_items', 0)}, findings={len(res.get('findings') or [])}")
        return 0 if res.get("ok") else 1

    if args.eval_cmd == "blind-score":
        from .eval_blind import score_blind_pack

        guesses = _load_records(args.guesses)
        res = score_blind_pack(use_repo, pack_id=args.pack_id, guesses=guesses, alpha=args.alpha, pack_dir=args.pack, state_dir=use_state)
        print(json.dumps(res, indent=2) if fmt == "json" else f"Mallet Blind Score: {res.get('classification')} (acc={res.get('accuracy')}, p={res.get('p_value')})")
        return 0

    if args.eval_cmd == "goodhart-check":
        from .eval_blind import detect_goodhart_gap

        auto_doc = json.loads(args.auto_scores.read_text(encoding="utf-8"))
        blind_doc = json.loads(args.blind_result.read_text(encoding="utf-8"))
        res = detect_goodhart_gap(auto_doc, blind_doc, auto_threshold=args.auto_threshold)
        print(json.dumps(res, indent=2) if fmt == "json" else f"Mallet Goodhart Check: {res.get('status')} (gap={res.get('goodhart_gap')})")
        return 1 if res.get("goodhart_gap") else 0

    if args.eval_cmd == "meta-test":
        from .eval_meta import run_meta_eval_controls

        res = run_meta_eval_controls(
            eval_cmd=args.meta_eval_cmd, controls_path=args.controls,
            min_kappa=args.min_kappa, min_tpr=args.min_tpr, min_tnr=args.min_tnr, repo=use_repo,
        )
        print(json.dumps(res, indent=2) if fmt == "json" else f"Mallet Meta-Test [{res.get('status')}]: kappa={res.get('kappa')}, tpr={res.get('tpr')}, tnr={res.get('tnr')}")
        return 0 if res.get("ok") else 1

    if args.eval_cmd == "bias-check":
        from .eval_meta import check_invariance_bias, check_position_swap_bias

        if args.swap:
            if args.results_ab is None or args.results_ba is None:
                raise ValueError("--swap requires both --results-ab and --results-ba.")
            res = check_position_swap_bias(_load_records(args.results_ab), _load_records(args.results_ba), max_bias=args.max_bias)
        else:
            if args.baseline_scores is None or args.perturbed_scores is None:
                raise ValueError("--invariance requires both --baseline-scores and --perturbed-scores.")
            res = check_invariance_bias(_load_records(args.baseline_scores), _load_records(args.perturbed_scores), max_drift=args.max_drift)
        st = "PASS" if res.get("ok") else "FAIL"
        print(json.dumps(res, indent=2) if fmt == "json" else f"Mallet Bias Check [{st}]: {res}")
        return 0 if res.get("ok") else 1

    if args.eval_cmd == "calibrate":
        from .eval_meta import calibrate_judge_score

        res = calibrate_judge_score(
            raw_pass_rate=args.raw_pass_rate, n=args.n, tpr=args.tpr, tnr=args.tnr,
            val_pos=args.val_pos, val_neg=args.val_neg,
        )
        print(json.dumps(res, indent=2) if fmt == "json" else f"Mallet Calibrate: raw={res.get('raw_pass_rate')} -> calibrated={res.get('calibrated_pass_rate')} (95% CI [{res.get('ci_low')}, {res.get('ci_high')}])")
        return 0

    if args.eval_cmd == "run":
        from .eval_runner import render_eval_run_text, run_eval_suites

        res = run_eval_suites(
            repo_root=use_repo,
            state_dir=use_state,
            suite_ids=list(args.suites or []),
            run_all=bool(args.run_all),
            category=args.category,
            kind=args.kind,
            timeout_sec=args.timeout,
            record=bool(args.record),
        )
        print(json.dumps(res, indent=2) if fmt == "json" else render_eval_run_text(res))
        return 0 if res.get("passed") else 1

    if args.eval_cmd in ("record-split-evaluation", "split-reuse-report"):
        from .eval_splits import get_split_reuse_report, record_split_evaluation

        if args.eval_cmd == "record-split-evaluation":
            res = record_split_evaluation(
                use_repo, split_id=args.split_id, candidate_digest=args.candidate_digest,
                split_name=args.split_name, branch=args.branch, state_dir=use_state,
            )
        else:
            res = get_split_reuse_report(
                use_repo, split_id=args.split_id, split_name=args.split_name, state_dir=use_state,
            )
        if fmt == "json":
            print(json.dumps(res, indent=2))
        else:
            print(
                f"Mallet Split Reuse: {res['split_id']}/{res['split_name']} | "
                f"evaluations={res['total_evaluations']}, "
                f"distinct_candidates={res['distinct_candidates_count']}, replays={res['replays_count']}"
            )
            if res["reuse_warning"]:
                print(f"WARNING: {res['warning_message']}")
        return 0

    raise ValueError(f"Unsupported eval subcommand: {args.eval_cmd!r}")
