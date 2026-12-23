"""Constraint-gate validation and incumbent/rejection summary helpers."""

from __future__ import annotations

from typing import Any


def validate_failed_gates(value: Any) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, (list, tuple)):
        raise ValueError(
            f"failed_gates must be a list or tuple of non-empty strings, got {type(value).__name__}"
        )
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


def last_verified_incumbent(ledger: dict[str, Any]) -> dict[str, Any] | None:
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


def closest_rejected_candidate(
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
        return (oriented, len(it.get("failed_gates") or []), int(it.get("iteration", 0)))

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


def format_closest_rejected_line(candidate: dict[str, Any]) -> str:
    rej_short = f"`{str(candidate['commit'])[:8]}`" if candidate.get("commit") else "-"
    gates_list = candidate.get("failed_gates") or []
    gates_str = ", ".join(f"`{g}`" for g in gates_list) if gates_list else "none recorded"
    return (
        f"- **Closest rejected candidate:** Iter #{candidate['iteration']}"
        f" (`{candidate['island']}`, {rej_short})"
        f" score `{candidate['score']}` — failed gates: {gates_str}"
    )
