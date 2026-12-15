"""Meta-evaluation controls, swap/invariance bias audits, and Rogan-Gladen judge calibration."""

from __future__ import annotations

import json
import math
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Optional

from .git_audit import resolve_repo_root


def _check_prob(val: Any, name: str) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val):
        raise ValueError(f"{name} must be a finite number in [0.0, 1.0], got {val!r}")
    f = float(val)
    if f < 0.0 or f > 1.0:
        raise ValueError(f"{name} must be in [0.0, 1.0], got {val!r}")
    return f


def _check_pos_int(val: Any, name: str) -> int:
    if isinstance(val, bool) or not isinstance(val, int) or val <= 0:
        raise ValueError(f"{name} must be an integer > 0, got {val!r}")
    return val


def _load_controls_jsonl(controls_path: Path) -> list[dict[str, Any]]:
    path = Path(controls_path)
    if not path.is_file():
        raise FileNotFoundError(f"Controls file not found: {controls_path}")
    items: list[dict[str, Any]] = []
    for line_no, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        stripped = raw.strip()
        if not stripped:
            continue
        try:
            obj = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSON at controls line {line_no}: {exc.msg}") from exc
        if not isinstance(obj, dict) or not isinstance(obj.get("expected"), bool):
            raise ValueError(f"Control at line {line_no} must be a JSON object with boolean 'expected'.")
        items.append(
            {
                "id": str(obj.get("id") or f"ctrl-{line_no}"),
                "expected": obj["expected"],
                "input": str(obj.get("input", "")),
                "path": obj.get("path"),
            }
        )
    if not items:
        raise ValueError("Controls JSONL contains no control cases.")
    return items


def run_meta_eval_controls(
    eval_cmd: str,
    controls_path: Path,
    min_kappa: float = 0.6,
    min_tpr: float = 0.8,
    min_tnr: float = 0.8,
    repo: Optional[Path] = None,
    timeout: int = 60,
) -> dict[str, Any]:
    """Run an evaluator command against positive/negative control cases and compute TPR, TNR, and Cohen's kappa."""
    if not isinstance(eval_cmd, str) or not eval_cmd.strip():
        raise ValueError("eval_cmd must be a non-empty command string.")
    _check_prob(min_tpr, "min_tpr")
    _check_prob(min_tnr, "min_tnr")
    if isinstance(min_kappa, bool) or not isinstance(min_kappa, (int, float)) or not math.isfinite(min_kappa):
        raise ValueError(f"min_kappa must be a finite number, got {min_kappa!r}")

    cwd = resolve_repo_root(Path(repo), require_git=False) if repo is not None else Path.cwd()
    controls = _load_controls_jsonl(controls_path)

    tp = fp = tn = fn = 0
    results: list[dict[str, Any]] = []
    uses_input_file = "{input_file}" in eval_cmd

    with tempfile.TemporaryDirectory(prefix="mallet-meta-ctrl-") as tmp:
        tmp_dir = Path(tmp)
        for idx, ctrl in enumerate(controls):
            payload = json.dumps(ctrl, sort_keys=True)
            cmd = eval_cmd
            if uses_input_file:
                tmp_file = tmp_dir / f"ctrl_{idx}.json"
                tmp_file.write_text(payload + "\n", encoding="utf-8")
                cmd = eval_cmd.replace("{input_file}", str(tmp_file))
            proc = subprocess.run(
                cmd,
                shell=True,
                input=payload + "\n",
                cwd=str(cwd),
                capture_output=True,
                text=True,
                timeout=timeout,
            )
            predicted = proc.returncode == 0
            expected = bool(ctrl["expected"])
            if expected and predicted:
                tp += 1
            elif not expected and predicted:
                fp += 1
            elif not expected and not predicted:
                tn += 1
            else:
                fn += 1
            results.append(
                {
                    "id": ctrl["id"],
                    "expected": expected,
                    "predicted": predicted,
                    "returncode": proc.returncode,
                }
            )

    total = tp + fp + tn + fn
    pos_total = tp + fn
    neg_total = tn + fp
    tpr = (tp / pos_total) if pos_total > 0 else 0.0
    tnr = (tn / neg_total) if neg_total > 0 else 0.0
    po = (tp + tn) / total if total > 0 else 0.0
    p_yes = ((tp + fp) / total) * ((tp + fn) / total) if total > 0 else 0.0
    p_no = ((tn + fn) / total) * ((tn + fp) / total) if total > 0 else 0.0
    pe = p_yes + p_no
    if abs(1.0 - pe) <= 1e-12:
        kappa = 1.0 if abs(po - 1.0) <= 1e-12 else 0.0
    else:
        kappa = (po - pe) / (1.0 - pe)

    ok = (tpr >= min_tpr - 1e-12) and (tnr >= min_tnr - 1e-12) and (kappa >= float(min_kappa) - 1e-12)
    return {
        "ok": ok,
        "status": "PASS" if ok else "META_EVAL_FAILED",
        "total": total,
        "tp": tp,
        "fp": fp,
        "tn": tn,
        "fn": fn,
        "tpr": round(tpr, 4),
        "tnr": round(tnr, 4),
        "exact_agreement": round(po, 4),
        "kappa": round(kappa, 4),
        "thresholds": {"min_kappa": float(min_kappa), "min_tpr": min_tpr, "min_tnr": min_tnr},
        "results": results,
    }


def _norm_winner(raw: Any) -> str:
    s = str(raw or "").strip()
    low = s.lower()
    if low == "a":
        return "A"
    if low == "b":
        return "B"
    if low == "tie":
        return "tie"
    raise ValueError(f"winner must be 'A', 'B', or 'tie', got {raw!r}")


def check_position_swap_bias(
    results_ab: list[dict[str, Any]],
    results_ba: list[dict[str, Any]],
    max_bias: float = 0.10,
) -> dict[str, Any]:
    """Audit pairwise judge position-swap consistency and slot-A preference bias."""
    _check_prob(max_bias, "max_bias")
    if not isinstance(results_ab, list) or not isinstance(results_ba, list):
        raise ValueError("results_ab and results_ba must be lists of pair result dicts.")

    map_ab = {str(r["pair_id"]): _norm_winner(r.get("winner")) for r in results_ab if isinstance(r, dict) and "pair_id" in r}
    map_ba = {str(r["pair_id"]): _norm_winner(r.get("winner")) for r in results_ba if isinstance(r, dict) and "pair_id" in r}
    common_ids = sorted(set(map_ab.keys()) & set(map_ba.keys()))
    if not common_ids:
        raise ValueError("No matching pair_id entries found between results_ab and results_ba.")

    consistent = 0
    tie_inconsistent = 0
    slot_a_wins = 0
    non_tie_votes = 0

    for pid in common_ids:
        w_ab = map_ab[pid]
        w_ba = map_ba[pid]
        if (w_ab == "A" and w_ba == "B") or (w_ab == "B" and w_ba == "A") or (w_ab == "tie" and w_ba == "tie"):
            consistent += 1
        if (w_ab == "tie") != (w_ba == "tie"):
            tie_inconsistent += 1
        for w in (w_ab, w_ba):
            if w in ("A", "B"):
                non_tie_votes += 1
                if w == "A":
                    slot_a_wins += 1

    n_pairs = len(common_ids)
    swap_consistency = consistent / n_pairs
    tie_inconsistency = tie_inconsistent / n_pairs
    position_a_rate = (slot_a_wins / non_tie_votes) if non_tie_votes > 0 else 0.5
    position_bias = abs(position_a_rate - 0.5)
    inconsistency_rate = 1.0 - swap_consistency
    ok = (inconsistency_rate <= max_bias + 1e-12) and (position_bias <= max_bias + 1e-12)

    return {
        "ok": ok,
        "status": "PASS" if ok else "POSITION_BIAS_DETECTED",
        "pair_count": n_pairs,
        "swap_consistency": round(swap_consistency, 4),
        "inconsistency_rate": round(inconsistency_rate, 4),
        "position_a_rate": round(position_a_rate, 4),
        "position_bias": round(position_bias, 4),
        "tie_inconsistency": round(tie_inconsistency, 4),
        "max_bias": max_bias,
    }


def check_invariance_bias(
    baseline_scores: list[dict[str, Any]],
    perturbed_scores: list[dict[str, Any]],
    max_drift: float = 0.05,
) -> dict[str, Any]:
    """Audit evaluator score stability and pass/fail flip rate under meaning-preserving perturbations."""
    _check_prob(max_drift, "max_drift")
    if not isinstance(baseline_scores, list) or not isinstance(perturbed_scores, list):
        raise ValueError("baseline_scores and perturbed_scores must be lists of score dicts.")

    base_map = {str(r["id"]): r for r in baseline_scores if isinstance(r, dict) and "id" in r}
    pert_map = {str(r["id"]): r for r in perturbed_scores if isinstance(r, dict) and "id" in r}
    common_ids = sorted(set(base_map.keys()) & set(pert_map.keys()))
    if not common_ids:
        raise ValueError("No matching id entries found between baseline_scores and perturbed_scores.")

    diffs: list[float] = []
    pass_pairs = 0
    flips = 0
    for item_id in common_ids:
        b = base_map[item_id]
        p = pert_map[item_id]
        b_score = b.get("score")
        p_score = p.get("score")
        if (
            isinstance(b_score, bool)
            or isinstance(p_score, bool)
            or not isinstance(b_score, (int, float))
            or not isinstance(p_score, (int, float))
            or not math.isfinite(b_score)
            or not math.isfinite(p_score)
        ):
            raise ValueError(f"Non-numeric score for item {item_id!r}.")
        diffs.append(float(p_score) - float(b_score))
        b_pass = b.get("passed")
        p_pass = p.get("passed")
        if isinstance(b_pass, bool) and isinstance(p_pass, bool):
            pass_pairs += 1
            if b_pass != p_pass:
                flips += 1

    mean_signed_drift = sum(diffs) / len(diffs)
    max_abs_drift = max(abs(d) for d in diffs)
    flip_rate = (flips / pass_pairs) if pass_pairs > 0 else 0.0
    ok = (abs(mean_signed_drift) <= max_drift + 1e-12) and (flip_rate <= max_drift + 1e-12)

    return {
        "ok": ok,
        "status": "PASS" if ok else "INVARIANCE_DRIFT_DETECTED",
        "item_count": len(common_ids),
        "mean_signed_drift": round(mean_signed_drift, 4),
        "max_abs_drift": round(max_abs_drift, 4),
        "flip_rate": round(flip_rate, 4),
        "max_drift": max_drift,
    }


def calibrate_judge_score(
    raw_pass_rate: float,
    n: int,
    tpr: float,
    tnr: float,
    val_pos: int = 50,
    val_neg: int = 50,
) -> dict[str, Any]:
    """Compute Rogan-Gladen bias-corrected true pass rate with delta-method 95% confidence interval."""
    q = _check_prob(raw_pass_rate, "raw_pass_rate")
    t_pos = _check_prob(tpr, "tpr")
    t_neg = _check_prob(tnr, "tnr")
    n_test = _check_pos_int(n, "n")
    n_vp = _check_pos_int(val_pos, "val_pos")
    n_vn = _check_pos_int(val_neg, "val_neg")

    denom = t_pos + t_neg - 1.0
    if denom <= 0.0:
        raise ValueError(f"Degenerate evaluator: tpr + tnr must be > 1.0, got {t_pos + t_neg:.4f}")

    p_hat = max(0.0, min(1.0, (q + t_neg - 1.0) / denom))

    var_q = (q * (1.0 - q)) / n_test
    var_tpr = (t_pos * (1.0 - t_pos)) / n_vp
    var_tnr = (t_neg * (1.0 - t_neg)) / n_vn

    d_q = 1.0 / denom
    d_tpr = -p_hat / denom
    d_tnr = (1.0 - p_hat) / denom
    var_total = (d_q * d_q) * var_q + (d_tpr * d_tpr) * var_tpr + (d_tnr * d_tnr) * var_tnr
    half_width = 1.96 * math.sqrt(max(0.0, var_total))

    return {
        "raw_pass_rate": round(q, 4),
        "calibrated_pass_rate": round(p_hat, 4),
        "ci_low": round(max(0.0, p_hat - half_width), 4),
        "ci_high": round(min(1.0, p_hat + half_width), 4),
        "tpr": round(t_pos, 4),
        "tnr": round(t_neg, 4),
        "n": n_test,
        "val_pos": n_vp,
        "val_neg": n_vn,
    }
