"""Statistical median + MAD + IQR benchmark comparison engine (paired interleaved and unpaired)."""

from __future__ import annotations

import json
import math
import statistics
from pathlib import Path
from typing import Any

from .hw_fingerprint import compare_hw_fingerprints

_MAD_SCALE = 1.4826


def _load_samples(path: Path) -> tuple[list[float], str | None, bool, dict[str, Any] | None]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    direction: str | None = None
    interleaved = False
    hw_fp: dict[str, Any] | None = None
    if isinstance(raw, list):
        samples = raw
    elif isinstance(raw, dict):
        direction = raw.get("direction") or raw.get("metric_direction")
        interleaved = bool(raw.get("interleaved", False))
        raw_hw = raw.get("hw_fingerprint")
        if isinstance(raw_hw, dict):
            hw_fp = raw_hw
        samples = raw.get("samples") if "samples" in raw else raw.get("values")
    else:
        samples = None
    if not isinstance(samples, list) or not all(
        isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(float(x))
        for x in samples
    ):
        raise ValueError(
            f"Expected a JSON list of finite numbers or object with 'samples'/'values' in {path}"
        )
    return [float(x) for x in samples], direction, interleaved, hw_fp


def _attach_hw_compatibility(
    result: dict[str, Any],
    hw_compat: dict[str, Any] | None,
) -> dict[str, Any]:
    if hw_compat is None:
        return result
    result["hw_compatibility"] = hw_compat
    if hw_compat.get("severity") != "none":
        diff_desc = ", ".join(
            f"{d['field']} ({d['baseline']} vs {d['candidate']})"
            for d in hw_compat.get("diffs", [])
        )
        msg = (
            f"Hardware/runtime fingerprint {hw_compat['severity']}: {diff_desc}"
            if diff_desc
            else f"Hardware/runtime fingerprint {hw_compat['severity']} detected."
        )
        result.setdefault("warnings", []).append(msg)
    return result


def _median_mad_quartiles(samples: list[float]) -> tuple[float, float, float, float]:
    med = float(statistics.median(samples))
    deviations = [abs(x - med) for x in samples]
    mad = float(statistics.median(deviations))
    if len(samples) >= 2:
        qs = statistics.quantiles(samples, n=4, method="inclusive")
        q25, q75 = float(qs[0]), float(qs[2])
    else:
        q25 = q75 = med
    return med, mad, q25, q75


VALID_SAMPLE_KINDS = ("repeated_runs", "paired_domains")
_PAIRED_DOMAINS_CAVEAT = (
    "Distinct domain strata are not i.i.d. repeated runs; "
    "this comparison does not imply statistical independence across unseen domains."
)


def compare_benchmarks(
    baseline_path: Path,
    candidate_path: Path,
    min_runs: int = 5,
    min_effect_pct: float = 2.0,
    direction: str | None = None,
    sample_kind: str = "repeated_runs",
) -> dict[str, Any]:
    if sample_kind not in VALID_SAMPLE_KINDS:
        raise ValueError(f"sample_kind must be one of {VALID_SAMPLE_KINDS}, got {sample_kind!r}")
    independence_assumed = sample_kind == "repeated_runs"
    if isinstance(min_runs, bool) or not isinstance(min_runs, int) or min_runs < 1:
        raise ValueError(f"min_runs must be an integer >= 1, got {min_runs!r}")
    if (
        isinstance(min_effect_pct, bool)
        or not isinstance(min_effect_pct, (int, float))
        or not math.isfinite(float(min_effect_pct))
        or float(min_effect_pct) < 0
    ):
        raise ValueError(f"min_effect_pct must be a finite number >= 0, got {min_effect_pct!r}")
    min_effect_pct = float(min_effect_pct)

    b_samples, b_dir, b_interleaved, b_hw = _load_samples(baseline_path)
    c_samples, c_dir, c_interleaved, c_hw = _load_samples(candidate_path)
    hw_compat = (
        compare_hw_fingerprints(b_hw, c_hw)
        if b_hw is not None and c_hw is not None
        else None
    )
    resolved_dir = direction or b_dir or c_dir or "minimize"
    interleaved = b_interleaved or c_interleaved
    if resolved_dir not in ("minimize", "maximize"):
        raise ValueError(f"Unsupported metric direction: {resolved_dir!r}")

    if len(b_samples) < min_runs or len(c_samples) < min_runs:
        insuff_payload: dict[str, Any] = {
            "ok": False,
            "verdict": "INCONCLUSIVE_NOISE",
            "reason": f"Insufficient runs: baseline={len(b_samples)}, candidate={len(c_samples)}, required>={min_runs}",
            "direction": resolved_dir,
            "interleaved": interleaved,
            "sample_kind": sample_kind,
            "independence_assumed": independence_assumed,
            "min_runs": min_runs,
            "min_effect_pct": min_effect_pct,
            "baseline": {"count": len(b_samples)},
            "candidate": {"count": len(c_samples)},
        }
        if not independence_assumed:
            insuff_payload["sample_kind_caveat"] = _PAIRED_DOMAINS_CAVEAT
            insuff_payload["reason"] = f"{insuff_payload['reason']} [Note: {_PAIRED_DOMAINS_CAVEAT}]"
        return _attach_hw_compatibility(insuff_payload, hw_compat)

    med_b, mad_b, q25_b, q75_b = _median_mad_quartiles(b_samples)
    med_c, mad_c, q25_c, q75_c = _median_mad_quartiles(c_samples)
    band_b = _MAD_SCALE * mad_b
    band_c = _MAD_SCALE * mad_c

    denom = abs(med_b) if med_b != 0 else 1.0
    noise_floor = denom * (min_effect_pct / 100.0)

    baseline_stats = {
        "count": len(b_samples),
        "median": round(med_b, 6),
        "mad": round(mad_b, 6),
        "band": round(band_b, 6),
        "q25": round(q25_b, 6),
        "q75": round(q75_b, 6),
    }
    candidate_stats = {
        "count": len(c_samples),
        "median": round(med_c, 6),
        "mad": round(mad_c, 6),
        "band": round(band_c, 6),
        "q25": round(q25_c, 6),
        "q75": round(q75_c, 6),
    }

    def _build_compare_payload(
        ok: bool,
        verdict: str,
        reason: str,
        method: str,
        is_interleaved: bool,
        effect_pct: float,
        **extra: Any,
    ) -> dict[str, Any]:
        final_reason = reason if independence_assumed else f"{reason} [Note: {_PAIRED_DOMAINS_CAVEAT}]"
        payload: dict[str, Any] = {
            "ok": ok,
            "verdict": verdict,
            "reason": final_reason,
            "method": method,
            "direction": resolved_dir,
            "interleaved": is_interleaved,
            "sample_kind": sample_kind,
            "independence_assumed": independence_assumed,
            "min_runs": min_runs,
            "min_effect_pct": min_effect_pct,
            "noise_floor": round(noise_floor, 6),
            "effect_pct": round(effect_pct, 4),
            "baseline": baseline_stats,
            "candidate": candidate_stats,
        }
        if not independence_assumed:
            payload["sample_kind_caveat"] = _PAIRED_DOMAINS_CAVEAT
        payload.update(extra)
        return _attach_hw_compatibility(payload, hw_compat)

    # Paired per-trial delta path when both payloads declare interleaved=true and equal N >= min_runs
    if b_interleaved and c_interleaved and len(b_samples) == len(c_samples):
        deltas = [
            (b - c) if resolved_dir == "minimize" else (c - b)
            for b, c in zip(b_samples, c_samples)
        ]
        n_pairs = len(deltas)
        med_d, mad_d, q25_d, q75_d = _median_mad_quartiles(deltas)
        band_d = _MAD_SCALE * mad_d
        effect_pct = (med_d / denom) * 100.0
        pos_count = sum(1 for d in deltas if d > 0)
        neg_count = sum(1 for d in deltas if d < 0)
        pos_ratio = pos_count / n_pairs
        neg_ratio = neg_count / n_pairs
        effective_sep = max(band_d, noise_floor)

        paired_improved = (
            med_d >= effective_sep
            and (med_d - band_d) > 0
            and q25_d > 0
            and pos_ratio >= 0.75
        )
        paired_regressed = (
            (-med_d) >= effective_sep
            and (med_d + band_d) < 0
            and q75_d < 0
            and neg_ratio >= 0.75
        )

        if effect_pct >= min_effect_pct and paired_improved:
            verdict = "IMPROVED"
            ok = True
            reason = (
                f"Paired interleaved {effect_pct:.2f}% improvement "
                f"(>= {min_effect_pct:.2f}%, {pos_count}/{n_pairs} trials improved, "
                "non-overlapping paired MAD/IQR)."
            )
        elif paired_regressed and effect_pct <= -min_effect_pct:
            verdict = "REGRESSED"
            ok = False
            reason = (
                f"Paired interleaved {abs(effect_pct):.2f}% regression "
                f"({neg_count}/{n_pairs} trials regressed)."
            )
        else:
            verdict = "INCONCLUSIVE_NOISE"
            ok = False
            reason = (
                f"Paired interleaved effect {effect_pct:.2f}% is below threshold "
                f"({min_effect_pct:.2f}%), lacks sign consistency, or crosses zero."
            )

        return _build_compare_payload(
            ok,
            verdict,
            reason,
            "paired_median_mad",
            True,
            effect_pct,
            paired={
                "count": n_pairs,
                "median_delta": round(med_d, 6),
                "mad_delta": round(mad_d, 6),
                "band_delta": round(band_d, 6),
                "q25_delta": round(q25_d, 6),
                "q75_delta": round(q75_d, 6),
                "positive_count": pos_count,
                "negative_count": neg_count,
                "sign_consistency": round(max(pos_ratio, neg_ratio), 4),
            },
        )

    effective_sep = max(band_b + band_c, noise_floor)
    delta = med_b - med_c if resolved_dir == "minimize" else med_c - med_b
    effect_pct = (delta / denom) * 100.0

    # Check both MAD+floor separation AND IQR separation (guards against quantized MAD==0 ties)
    if resolved_dir == "minimize":
        mad_improved = delta >= effective_sep and (med_c + band_c) < (med_b - band_b)
        iqr_improved = q75_c < q25_b
        mad_regressed = (-delta) >= effective_sep and (med_c - band_c) > (med_b + band_b)
        iqr_regressed = q25_c > q75_b
    else:
        mad_improved = delta >= effective_sep and (med_c - band_c) > (med_b + band_b)
        iqr_improved = q25_c > q75_b
        mad_regressed = (-delta) >= effective_sep and (med_c + band_c) < (med_b - band_b)
        iqr_regressed = q75_c < q25_b

    separated_improved = mad_improved and iqr_improved
    separated_regressed = mad_regressed and iqr_regressed

    if effect_pct >= min_effect_pct and separated_improved:
        verdict = "IMPROVED"
        ok = True
        reason = (
            f"Statistically separated {effect_pct:.2f}% improvement "
            f"(>= {min_effect_pct:.2f}%, non-overlapping MAD/IQR bands)."
        )
    elif separated_regressed and effect_pct <= -min_effect_pct:
        verdict = "REGRESSED"
        ok = False
        reason = f"Statistically separated {abs(effect_pct):.2f}% regression."
    else:
        verdict = "INCONCLUSIVE_NOISE"
        ok = False
        reason = (
            f"Effect {effect_pct:.2f}% is below threshold ({min_effect_pct:.2f}%) "
            "or MAD/IQR bands overlap (noise)."
        )

    return _build_compare_payload(ok, verdict, reason, "median_mad", interleaved, effect_pct)
