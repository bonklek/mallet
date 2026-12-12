"""Mechanical Ambition Policy control plane for Mallet.

Compiles a 4-tier ambition ladder (`conservative`, `standard`, `high`, `moonshot`) plus
optional per-repo `ambition_policy` overrides in `config.json` into concrete, deterministic
gates enforced across `next`, `autocritique`, `campaign`, `issue`, and `scan`.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

VALID_AMBITIONS = ("conservative", "standard", "high", "moonshot")
VALID_IMPACT_TIERS = ("incremental", "major", "breakthrough")
VALID_BLAST_RADII = ("file", "subsystem", "repo")

IMPACT_RANK = {"incremental": 1, "major": 2, "breakthrough": 3}
BLAST_RADIUS_RANK = {"file": 1, "subsystem": 2, "repo": 3}

AMBITION_PRESETS: dict[str, dict[str, Any]] = {
    "conservative": {
        "tier": "conservative",
        "min_impact_tier": "incremental",
        "min_blast_radius": "file",
        "require_campaign": False,
        "require_quantified_north_star": False,
        "allow_breaking_refactor": False,
        "min_churn_90d": 0,
        "min_file_loc": 0,
        "prioritize_lenses": ["bug-audit", "reliability", "security"],
        "plateau_escalation_after": 3,
    },
    "standard": {
        "tier": "standard",
        "min_impact_tier": "incremental",
        "min_blast_radius": "file",
        "require_campaign": False,
        "require_quantified_north_star": False,
        "allow_breaking_refactor": False,
        "min_churn_90d": 0,
        "min_file_loc": 0,
        "prioritize_lenses": ["bug-audit", "efficiency"],
        "plateau_escalation_after": 3,
    },
    "high": {
        "tier": "high",
        "min_impact_tier": "major",
        "min_blast_radius": "subsystem",
        "require_campaign": True,
        "require_quantified_north_star": True,
        "allow_breaking_refactor": True,
        "min_churn_90d": 2,
        "min_file_loc": 100,
        "prioritize_lenses": ["architecture", "efficiency", "ci-perf", "security", "bug-audit"],
        "plateau_escalation_after": 2,
    },
    "moonshot": {
        "tier": "moonshot",
        "min_impact_tier": "breakthrough",
        "min_blast_radius": "repo",
        "require_campaign": True,
        "require_quantified_north_star": True,
        "allow_breaking_refactor": True,
        "min_churn_90d": 5,
        "min_file_loc": 300,
        "prioritize_lenses": [
            "architecture",
            "efficiency",
            "ci-perf",
            "prior-art",
            "formal-verify",
            "metric-grind",
        ],
        "plateau_escalation_after": 1,
    },
}

_QUANTIFIED_RE = re.compile(
    r"(\d+(\.\d+)?\s*(%|x|ms|s|us|ns|kb|mb|gb|loc|fps|qps|rps|ops|p95|p99)?\b|[<>]=?|\bzero\b)",
    re.IGNORECASE,
)


def is_north_star_quantified(text: str) -> bool:
    """Return True if a campaign north_star contains a concrete numeric/comparative/zero target."""
    if not text or not text.strip():
        return False
    return bool(_QUANTIFIED_RE.search(text))


def meets_impact_floor(impact_tier: str | None, min_impact_tier: str) -> bool:
    """Return True iff impact_tier meets or exceeds min_impact_tier."""
    required = IMPACT_RANK.get(min_impact_tier, 1)
    if required <= 1:
        return True
    if not impact_tier:
        return False
    return IMPACT_RANK.get(impact_tier, 0) >= required


def meets_blast_radius_floor(blast_radius: str | None, min_blast_radius: str) -> bool:
    """Return True iff blast_radius meets or exceeds min_blast_radius."""
    required = BLAST_RADIUS_RANK.get(min_blast_radius, 1)
    if required <= 1:
        return True
    if not blast_radius:
        return False
    return BLAST_RADIUS_RANK.get(blast_radius, 0) >= required


def resolve_ambition_policy(
    cfg: dict[str, Any],
    cli_ambition: str | None = None,
) -> dict[str, Any]:
    """Resolve effective ambition policy from CLI tier, config default_ambition, and ambition_policy overrides."""
    cfg_tier = str(cfg.get("default_ambition", "standard")).strip().lower()
    if cfg_tier not in VALID_AMBITIONS:
        cfg_tier = "standard"

    tier = (cli_ambition or cfg_tier).strip().lower()
    if tier not in VALID_AMBITIONS:
        raise ValueError(f"Unsupported ambition {tier!r}; expected one of {VALID_AMBITIONS}")

    policy = dict(AMBITION_PRESETS[tier])
    policy["prioritize_lenses"] = list(policy["prioritize_lenses"])

    # Overlay custom per-repo ambition_policy overrides only when using the repo's configured tier
    # (so explicit `--ambition standard` cleanly drops back to standard without stale high overrides).
    overrides = cfg.get("ambition_policy")
    if isinstance(overrides, dict) and (cli_ambition is None or tier == cfg_tier):
        if overrides.get("min_impact_tier") in VALID_IMPACT_TIERS:
            policy["min_impact_tier"] = overrides["min_impact_tier"]
        if overrides.get("min_blast_radius") in VALID_BLAST_RADII:
            policy["min_blast_radius"] = overrides["min_blast_radius"]
        if isinstance(overrides.get("require_campaign"), bool):
            policy["require_campaign"] = overrides["require_campaign"]
        if isinstance(overrides.get("require_quantified_north_star"), bool):
            policy["require_quantified_north_star"] = overrides["require_quantified_north_star"]
        if isinstance(overrides.get("allow_breaking_refactor"), bool):
            policy["allow_breaking_refactor"] = overrides["allow_breaking_refactor"]
        if isinstance(overrides.get("min_churn_90d"), int) and overrides["min_churn_90d"] >= 0:
            policy["min_churn_90d"] = overrides["min_churn_90d"]
        if isinstance(overrides.get("min_file_loc"), int) and overrides["min_file_loc"] >= 0:
            policy["min_file_loc"] = overrides["min_file_loc"]
        if isinstance(overrides.get("prioritize_lenses"), list) and overrides["prioritize_lenses"]:
            policy["prioritize_lenses"] = [str(x).strip() for x in overrides["prioritize_lenses"] if str(x).strip()]
        if isinstance(overrides.get("plateau_escalation_after"), int) and overrides["plateau_escalation_after"] >= 1:
            policy["plateau_escalation_after"] = overrides["plateau_escalation_after"]

    return policy


def set_ambition_policy(
    repo: Path | None = None,
    state_dir: Path | None = None,
    tier: str | None = None,
    min_impact_tier: str | None = None,
    min_blast_radius: str | None = None,
    require_campaign: bool | None = None,
    require_quantified_north_star: bool | None = None,
    allow_breaking_refactor: bool | None = None,
    min_churn_90d: int | None = None,
    min_file_loc: int | None = None,
    prioritize_lenses: list[str] | None = None,
    plateau_escalation_after: int | None = None,
    reset_overrides: bool = False,
) -> dict[str, Any]:
    """Persist ambition tier and/or custom mechanical ambition_policy overrides in config.json."""
    from .git_audit import atomic_write_json, load_config, resolve_repo_root, resolve_state_dir

    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    resolved_state.mkdir(parents=True, exist_ok=True)
    cfg_path = resolved_state / "config.json"
    cfg = load_config(root, state_dir=resolved_state)

    if tier is not None:
        clean_tier = tier.strip().lower()
        if clean_tier not in VALID_AMBITIONS:
            raise ValueError(f"Unsupported ambition tier {tier!r}; expected one of {VALID_AMBITIONS}")
        cfg["default_ambition"] = clean_tier

    overrides = {} if reset_overrides else dict(cfg.get("ambition_policy") or {})
    if min_impact_tier is not None:
        if min_impact_tier not in VALID_IMPACT_TIERS:
            raise ValueError(f"min_impact_tier must be one of {VALID_IMPACT_TIERS}")
        overrides["min_impact_tier"] = min_impact_tier
    if min_blast_radius is not None:
        if min_blast_radius not in VALID_BLAST_RADII:
            raise ValueError(f"min_blast_radius must be one of {VALID_BLAST_RADII}")
        overrides["min_blast_radius"] = min_blast_radius
    if require_campaign is not None:
        overrides["require_campaign"] = bool(require_campaign)
    if require_quantified_north_star is not None:
        overrides["require_quantified_north_star"] = bool(require_quantified_north_star)
    if allow_breaking_refactor is not None:
        overrides["allow_breaking_refactor"] = bool(allow_breaking_refactor)
    if min_churn_90d is not None:
        if min_churn_90d < 0:
            raise ValueError("min_churn_90d must be >= 0")
        overrides["min_churn_90d"] = min_churn_90d
    if min_file_loc is not None:
        if min_file_loc < 0:
            raise ValueError("min_file_loc must be >= 0")
        overrides["min_file_loc"] = min_file_loc
    if prioritize_lenses is not None:
        cleaned_lenses = [x.strip() for x in prioritize_lenses if x.strip()]
        if not cleaned_lenses:
            raise ValueError("prioritize_lenses must be non-empty")
        overrides["prioritize_lenses"] = cleaned_lenses
    if plateau_escalation_after is not None:
        if plateau_escalation_after < 1:
            raise ValueError("plateau_escalation_after must be >= 1")
        overrides["plateau_escalation_after"] = plateau_escalation_after

    if overrides:
        cfg["ambition_policy"] = overrides
    else:
        cfg.pop("ambition_policy", None)

    atomic_write_json(cfg_path, cfg)
    effective = resolve_ambition_policy(cfg)
    return {
        "ok": True,
        "repo": str(root),
        "state_dir": str(resolved_state),
        "default_ambition": cfg["default_ambition"],
        "overrides": overrides,
        "effective_policy": effective,
    }
