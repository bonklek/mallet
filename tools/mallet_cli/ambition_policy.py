"""Mechanical Ambition Policy Control Plane v2 for Mallet.

Compiles:
  1. 4-tier ambition ladder (`conservative`, `standard`, `high`, `moonshot`)
  2. Orthogonal strategy profiles (`balanced`, `speed`, `hardening`, `modernize`, `cost`)
  3. Risk envelope & verification gates (`allow_public_api_break`, `allow_schema_migration`,
     `allow_new_dependencies`, `max_files_per_pr`, `required_gates`, `max_consecutive_incremental`)
  4. Per-path monorepo policy overlays (`path_policies` in `config.json`)
  5. Full provenance tracing (`explain_ambition_policy`)
"""

from __future__ import annotations

import fnmatch
import math
import re
from pathlib import Path
from typing import Any

VALID_AMBITIONS = ("conservative", "standard", "high", "moonshot")
VALID_STRATEGIES = ("balanced", "speed", "hardening", "modernize", "cost")
VALID_IMPACT_TIERS = ("incremental", "major", "breakthrough")
VALID_BLAST_RADII = ("file", "subsystem", "repo")

IMPACT_RANK = {"incremental": 1, "major": 2, "breakthrough": 3}
BLAST_RADIUS_RANK = {"file": 1, "subsystem": 2, "repo": 3}

STRATEGY_LENSES: dict[str, list[str] | None] = {
    "balanced": None,
    "speed": ["efficiency", "ci-perf", "query-perf", "size-mem-grind", "metric-grind"],
    "hardening": ["security", "reliability", "bug-audit", "fuzz-pbt", "formal-verify", "mutation-test"],
    "modernize": ["architecture", "compat-audit", "prior-art", "efficiency"],
    "cost": ["finops-grind", "ci-perf", "efficiency", "size-mem-grind"],
}

STRATEGY_AREA_PRIORITY: dict[str, dict[str, int]] = {
    "balanced": {},
    "speed": {
        "area-verification-and-ci-oracles": 100,
        "area-monolith-decomposition": 60,
        "area-prior-art-sota": 50,
    },
    "hardening": {
        "area-cross-lens-blindspots": 100,
        "area-cochange-coupling": 80,
        "area-verification-and-ci-oracles": 70,
    },
    "modernize": {
        "area-monolith-decomposition": 100,
        "area-cochange-coupling": 90,
        "area-prior-art-sota": 80,
    },
    "cost": {
        "area-verification-and-ci-oracles": 100,
        "area-cross-lens-blindspots": 70,
        "area-prior-art-sota": 60,
    },
}

_BASE_PRESET: dict[str, Any] = {
    "strategy": "balanced",
    "min_impact_tier": "incremental",
    "min_blast_radius": "file",
    "require_campaign": False,
    "require_quantified_north_star": False,
    "allow_breaking_refactor": False,
    "allow_public_api_break": False,
    "allow_schema_migration": False,
    "allow_new_dependencies": False,
    "allow_greenfield": False,
    "exploration_ratio": 0.05,
    "compounding_ratio": 0.05,
    "max_files_per_pr": 15,
    "required_gates": ["tests"],
    "min_churn_90d": 0,
    "min_file_loc": 0,
    "prioritize_lenses": ["bug-audit", "efficiency"],
    "plateau_escalation_after": 3,
    "max_consecutive_incremental": None,
}

AMBITION_PRESETS: dict[str, dict[str, Any]] = {
    "conservative": {
        **_BASE_PRESET,
        "tier": "conservative",
        "allow_greenfield": False,
        "exploration_ratio": 0.0,
        "compounding_ratio": 0.0,
        "max_files_per_pr": 5,
        "prioritize_lenses": ["bug-audit", "reliability", "security"],
    },
    "standard": {
        **_BASE_PRESET,
        "tier": "standard",
        "allow_greenfield": False,
        "exploration_ratio": 0.05,
        "compounding_ratio": 0.05,
    },
    "high": {
        **_BASE_PRESET,
        "tier": "high",
        "min_impact_tier": "major",
        "min_blast_radius": "subsystem",
        "require_campaign": True,
        "require_quantified_north_star": True,
        "allow_breaking_refactor": True,
        "allow_schema_migration": True,
        "allow_new_dependencies": True,
        "allow_greenfield": True,
        "exploration_ratio": 0.15,
        "compounding_ratio": 0.15,
        "max_files_per_pr": 40,
        "required_gates": ["tests", "verify_lock"],
        "min_churn_90d": 2,
        "min_file_loc": 100,
        "prioritize_lenses": ["architecture", "efficiency", "ci-perf", "security", "bug-audit"],
        "plateau_escalation_after": 2,
        "max_consecutive_incremental": 3,
    },
    "moonshot": {
        **_BASE_PRESET,
        "tier": "moonshot",
        "min_impact_tier": "breakthrough",
        "min_blast_radius": "repo",
        "require_campaign": True,
        "require_quantified_north_star": True,
        "allow_breaking_refactor": True,
        "allow_public_api_break": True,
        "allow_schema_migration": True,
        "allow_new_dependencies": True,
        "allow_greenfield": True,
        "exploration_ratio": 0.35,
        "compounding_ratio": 0.25,
        "max_files_per_pr": None,
        "required_gates": ["tests", "verify_lock", "benchmark_delta"],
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
        "max_consecutive_incremental": 0,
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


def _is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_valid_exploration_ratio(value: Any) -> bool:
    return (
        not isinstance(value, bool)
        and isinstance(value, (int, float))
        and math.isfinite(float(value))
        and 0.0 <= float(value) <= 1.0
    )


def _normalize_selector(raw: str) -> str:
    s = raw.strip().replace("\\", "/")
    while s.startswith("./"):
        s = s[2:]
    s = s.lstrip("/").rstrip("/")
    return "" if s == "." else s


def _glob_matches_path(path_str: str, pattern: str) -> bool:
    """Match a repo-relative file or directory selector against a path_policies glob/prefix."""
    clean_p = _normalize_selector(path_str)
    clean_pat = _normalize_selector(pattern)
    if not clean_p or not clean_pat:
        return False
    if clean_p == clean_pat:
        return True
    if fnmatch.fnmatch(clean_p, clean_pat):
        return True
    if clean_pat.endswith("/**"):
        prefix = clean_pat[:-3].rstrip("/")
        if clean_p == prefix or clean_p.startswith(prefix + "/"):
            return True
    if "*" not in clean_pat and "?" not in clean_pat and "[" not in clean_pat:
        if clean_p.startswith(clean_pat + "/"):
            return True
    return False


def _select_path_overlay(
    paths: list[str] | None,
    path_policies: dict[str, Any] | None,
) -> tuple[str | None, dict[str, Any] | None]:
    """Select the most-specific matching path_policies overlay for the given paths."""
    if not paths or not isinstance(path_policies, dict) or not path_policies:
        return None, None

    candidates: list[tuple[int, str, dict[str, Any]]] = []
    for pat, overlay in path_policies.items():
        if not isinstance(pat, str) or not isinstance(overlay, dict):
            continue
        if any(_glob_matches_path(p, pat) for p in paths if isinstance(p, str) and p.strip()):
            # Specificity = count of non-wildcard characters (longer concrete prefix wins)
            specificity = len(pat.replace("*", "").replace("?", "").rstrip("/"))
            candidates.append((specificity, pat, overlay))

    if not candidates:
        return None, None
    candidates.sort(key=lambda item: (-item[0], item[1]))
    _, best_pat, best_overlay = candidates[0]
    return best_pat, best_overlay


def _apply_policy_overrides(
    policy: dict[str, Any],
    sources: dict[str, str],
    overrides: dict[str, Any],
    source_label: str,
) -> None:
    if overrides.get("strategy") in VALID_STRATEGIES:
        policy["strategy"] = overrides["strategy"]
        sources["strategy"] = source_label
        strat_lenses = STRATEGY_LENSES.get(policy["strategy"])
        if strat_lenses is not None:
            policy["prioritize_lenses"] = list(strat_lenses)
            sources["prioritize_lenses"] = f"strategy:{policy['strategy']}"
    if overrides.get("min_impact_tier") in VALID_IMPACT_TIERS:
        policy["min_impact_tier"] = overrides["min_impact_tier"]
        sources["min_impact_tier"] = source_label
    if overrides.get("min_blast_radius") in VALID_BLAST_RADII:
        policy["min_blast_radius"] = overrides["min_blast_radius"]
        sources["min_blast_radius"] = source_label
    for bool_key in (
        "require_campaign",
        "require_quantified_north_star",
        "allow_breaking_refactor",
        "allow_public_api_break",
        "allow_schema_migration",
        "allow_new_dependencies",
        "allow_greenfield",
    ):
        if isinstance(overrides.get(bool_key), bool):
            policy[bool_key] = overrides[bool_key]
            sources[bool_key] = source_label
    for ratio_key in ("exploration_ratio", "compounding_ratio"):
        if ratio_key in overrides:
            val = overrides[ratio_key]
            if _is_valid_exploration_ratio(val):
                policy[ratio_key] = float(val)
                sources[ratio_key] = source_label
    for int_key in ("min_churn_90d", "min_file_loc"):
        val = overrides.get(int_key)
        if _is_strict_int(val) and val >= 0:
            policy[int_key] = val
            sources[int_key] = source_label
    if "max_files_per_pr" in overrides:
        val = overrides["max_files_per_pr"]
        if val is None or (_is_strict_int(val) and val >= 1):
            policy["max_files_per_pr"] = val
            sources["max_files_per_pr"] = source_label
    if "max_consecutive_incremental" in overrides:
        val = overrides["max_consecutive_incremental"]
        if val is None or (_is_strict_int(val) and val >= 0):
            policy["max_consecutive_incremental"] = val
            sources["max_consecutive_incremental"] = source_label
    if isinstance(overrides.get("required_gates"), list):
        policy["required_gates"] = [
            x.strip() for x in overrides["required_gates"] if isinstance(x, str) and x.strip()
        ]
        sources["required_gates"] = source_label
    if isinstance(overrides.get("prioritize_lenses"), list):
        cleaned = [x.strip() for x in overrides["prioritize_lenses"] if isinstance(x, str) and x.strip()]
        if cleaned:
            policy["prioritize_lenses"] = cleaned
            sources["prioritize_lenses"] = source_label
    raw_plateau = overrides.get("plateau_escalation_after")
    if _is_strict_int(raw_plateau) and raw_plateau >= 1:
        policy["plateau_escalation_after"] = raw_plateau
        sources["plateau_escalation_after"] = source_label


def explain_ambition_policy(
    cfg: dict[str, Any],
    cli_ambition: str | None = None,
    cli_strategy: str | None = None,
    paths: list[str] | None = None,
) -> dict[str, Any]:
    """Resolve effective ambition policy with full provenance trace across preset, strategy, repo, path, and CLI."""
    safe_cfg = cfg if isinstance(cfg, dict) else {}
    raw_default = safe_cfg.get("default_ambition", "standard")
    cfg_tier = raw_default.strip().lower() if isinstance(raw_default, str) else "standard"
    if cfg_tier not in VALID_AMBITIONS:
        cfg_tier = "standard"

    matched_pat, path_overlay = _select_path_overlay(paths, safe_cfg.get("path_policies"))
    path_overlay_tier: str | None = None
    if path_overlay and isinstance(path_overlay.get("tier"), str):
        candidate_tier = path_overlay["tier"].strip().lower()
        if candidate_tier in VALID_AMBITIONS:
            path_overlay_tier = candidate_tier

    # Determine base tier: CLI wins > path overlay tier > repo default_ambition
    if cli_ambition is not None:
        if not isinstance(cli_ambition, str):
            raise ValueError(f"Unsupported ambition {cli_ambition!r}; expected one of {VALID_AMBITIONS}")
        tier = cli_ambition.strip().lower()
        tier_source = "cli_override"
    elif path_overlay_tier is not None:
        tier = path_overlay_tier
        tier_source = f"path_overlay:{matched_pat}"
    else:
        tier = cfg_tier
        tier_source = "repo_default"

    if tier not in VALID_AMBITIONS:
        raise ValueError(f"Unsupported ambition {tier!r}; expected one of {VALID_AMBITIONS}")

    policy = dict(AMBITION_PRESETS[tier])
    policy["prioritize_lenses"] = list(policy["prioritize_lenses"])
    policy["required_gates"] = list(policy["required_gates"])
    sources: dict[str, str] = {k: f"preset:{tier}" for k in policy}
    sources["tier"] = tier_source

    # Apply repo-level ambition_policy overrides only when not switching away via CLI or path overlay tier
    repo_overrides = safe_cfg.get("ambition_policy")
    if isinstance(repo_overrides, dict) and (cli_ambition is None or tier == cfg_tier) and not (
        path_overlay_tier is not None and path_overlay_tier != cfg_tier
    ):
        _apply_policy_overrides(policy, sources, repo_overrides, "repo_override")

    # Apply matched path_policies overlay (except its tier which already seeded the preset)
    if path_overlay is not None and matched_pat is not None and cli_ambition is None:
        _apply_policy_overrides(policy, sources, path_overlay, f"path_overlay:{matched_pat}")

    # Apply CLI strategy override last (always wins)
    if cli_strategy is not None:
        if not isinstance(cli_strategy, str):
            raise ValueError(f"Unsupported strategy {cli_strategy!r}; expected one of {VALID_STRATEGIES}")
        clean_strat = cli_strategy.strip().lower()
        if clean_strat not in VALID_STRATEGIES:
            raise ValueError(f"Unsupported strategy {cli_strategy!r}; expected one of {VALID_STRATEGIES}")
        policy["strategy"] = clean_strat
        sources["strategy"] = "cli_override"
        strat_lenses = STRATEGY_LENSES.get(clean_strat)
        if strat_lenses is not None:
            policy["prioritize_lenses"] = list(strat_lenses)
            sources["prioritize_lenses"] = f"cli_strategy:{clean_strat}"

    return {
        "effective_policy": policy,
        "matched_path_policy": matched_pat,
        "sources": sources,
    }


def resolve_ambition_policy(
    cfg: dict[str, Any],
    cli_ambition: str | None = None,
    cli_strategy: str | None = None,
    paths: list[str] | None = None,
) -> dict[str, Any]:
    """Return the resolved effective ambition policy dict."""
    return explain_ambition_policy(
        cfg,
        cli_ambition=cli_ambition,
        cli_strategy=cli_strategy,
        paths=paths,
    )["effective_policy"]


def _build_override_dict(
    *,
    strategy: str | None = None,
    min_impact_tier: str | None = None,
    min_blast_radius: str | None = None,
    require_campaign: bool | None = None,
    require_quantified_north_star: bool | None = None,
    allow_breaking_refactor: bool | None = None,
    allow_public_api_break: bool | None = None,
    allow_schema_migration: bool | None = None,
    allow_new_dependencies: bool | None = None,
    allow_greenfield: bool | None = None,
    exploration_ratio: float | None = None,
    compounding_ratio: float | None = None,
    max_files_per_pr: int | None = None,
    required_gates: list[str] | None = None,
    min_churn_90d: int | None = None,
    min_file_loc: int | None = None,
    prioritize_lenses: list[str] | None = None,
    plateau_escalation_after: int | None = None,
    max_consecutive_incremental: int | None = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if strategy is not None:
        if not isinstance(strategy, str):
            raise ValueError(f"strategy must be one of {VALID_STRATEGIES}")
        clean_strat = strategy.strip().lower()
        if clean_strat not in VALID_STRATEGIES:
            raise ValueError(f"strategy must be one of {VALID_STRATEGIES}")
        out["strategy"] = clean_strat
    if min_impact_tier is not None:
        if min_impact_tier not in VALID_IMPACT_TIERS:
            raise ValueError(f"min_impact_tier must be one of {VALID_IMPACT_TIERS}")
        out["min_impact_tier"] = min_impact_tier
    if min_blast_radius is not None:
        if min_blast_radius not in VALID_BLAST_RADII:
            raise ValueError(f"min_blast_radius must be one of {VALID_BLAST_RADII}")
        out["min_blast_radius"] = min_blast_radius
    for key, val in (
        ("require_campaign", require_campaign),
        ("require_quantified_north_star", require_quantified_north_star),
        ("allow_breaking_refactor", allow_breaking_refactor),
        ("allow_public_api_break", allow_public_api_break),
        ("allow_schema_migration", allow_schema_migration),
        ("allow_new_dependencies", allow_new_dependencies),
        ("allow_greenfield", allow_greenfield),
    ):
        if val is not None:
            if not isinstance(val, bool):
                raise ValueError(f"{key} must be a boolean, got {val!r}")
            out[key] = val
    for ratio_key, ratio_val in (
        ("exploration_ratio", exploration_ratio),
        ("compounding_ratio", compounding_ratio),
    ):
        if ratio_val is not None:
            if not _is_valid_exploration_ratio(ratio_val):
                raise ValueError(
                    f"{ratio_key} must be a finite number in [0.0, 1.0], got {ratio_val!r}"
                )
            out[ratio_key] = float(ratio_val)
    if max_files_per_pr is not None:
        if not _is_strict_int(max_files_per_pr) or max_files_per_pr < 1:
            raise ValueError(f"max_files_per_pr must be an integer >= 1, got {max_files_per_pr!r}")
        out["max_files_per_pr"] = max_files_per_pr
    if required_gates is not None:
        if not isinstance(required_gates, list) or not all(isinstance(g, str) for g in required_gates):
            raise ValueError("required_gates must be a list of strings")
        out["required_gates"] = [g.strip() for g in required_gates if g.strip()]
    if min_churn_90d is not None:
        if not _is_strict_int(min_churn_90d) or min_churn_90d < 0:
            raise ValueError(f"min_churn_90d must be an integer >= 0, got {min_churn_90d!r}")
        out["min_churn_90d"] = min_churn_90d
    if min_file_loc is not None:
        if not _is_strict_int(min_file_loc) or min_file_loc < 0:
            raise ValueError(f"min_file_loc must be an integer >= 0, got {min_file_loc!r}")
        out["min_file_loc"] = min_file_loc
    if prioritize_lenses is not None:
        if not isinstance(prioritize_lenses, list) or not all(isinstance(x, str) for x in prioritize_lenses):
            raise ValueError("prioritize_lenses must be a non-empty list of strings")
        cleaned_lenses = [x.strip() for x in prioritize_lenses if x.strip()]
        if not cleaned_lenses:
            raise ValueError("prioritize_lenses must be non-empty")
        out["prioritize_lenses"] = cleaned_lenses
    if plateau_escalation_after is not None:
        if not _is_strict_int(plateau_escalation_after) or plateau_escalation_after < 1:
            raise ValueError(
                f"plateau_escalation_after must be an integer >= 1, got {plateau_escalation_after!r}"
            )
        out["plateau_escalation_after"] = plateau_escalation_after
    if max_consecutive_incremental is not None:
        if not _is_strict_int(max_consecutive_incremental) or max_consecutive_incremental < 0:
            raise ValueError(
                f"max_consecutive_incremental must be an integer >= 0, got {max_consecutive_incremental!r}"
            )
        out["max_consecutive_incremental"] = max_consecutive_incremental
    return out


def _normalize_optional_tier(tier: str | None) -> str | None:
    if tier is None:
        return None
    if not isinstance(tier, str):
        raise ValueError(f"Unsupported ambition tier {tier!r}; expected one of {VALID_AMBITIONS}")
    clean = tier.strip().lower()
    if clean not in VALID_AMBITIONS:
        raise ValueError(f"Unsupported ambition tier {tier!r}; expected one of {VALID_AMBITIONS}")
    return clean


def _prepare_config_path(repo: Path | None, state_dir: Path | None) -> tuple[Path, Path, Path]:
    from .git_audit import resolve_repo_root, resolve_state_dir

    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    resolved_state.mkdir(parents=True, exist_ok=True)
    return root, resolved_state, resolved_state / "config.json"


def set_ambition_policy(
    repo: Path | None = None,
    state_dir: Path | None = None,
    tier: str | None = None,
    strategy: str | None = None,
    min_impact_tier: str | None = None,
    min_blast_radius: str | None = None,
    require_campaign: bool | None = None,
    require_quantified_north_star: bool | None = None,
    allow_breaking_refactor: bool | None = None,
    allow_public_api_break: bool | None = None,
    allow_schema_migration: bool | None = None,
    allow_new_dependencies: bool | None = None,
    allow_greenfield: bool | None = None,
    exploration_ratio: float | None = None,
    compounding_ratio: float | None = None,
    max_files_per_pr: int | None = None,
    required_gates: list[str] | None = None,
    min_churn_90d: int | None = None,
    min_file_loc: int | None = None,
    prioritize_lenses: list[str] | None = None,
    plateau_escalation_after: int | None = None,
    max_consecutive_incremental: int | None = None,
    reset_overrides: bool = False,
) -> dict[str, Any]:
    """Persist ambition tier and/or custom mechanical ambition_policy overrides in config.json."""
    from .git_audit import atomic_write_json, load_config, state_lock

    clean_tier = _normalize_optional_tier(tier)

    new_overrides = _build_override_dict(
        strategy=strategy,
        min_impact_tier=min_impact_tier,
        min_blast_radius=min_blast_radius,
        require_campaign=require_campaign,
        require_quantified_north_star=require_quantified_north_star,
        allow_breaking_refactor=allow_breaking_refactor,
        allow_public_api_break=allow_public_api_break,
        allow_schema_migration=allow_schema_migration,
        allow_new_dependencies=allow_new_dependencies,
        allow_greenfield=allow_greenfield,
        exploration_ratio=exploration_ratio,
        compounding_ratio=compounding_ratio,
        max_files_per_pr=max_files_per_pr,
        required_gates=required_gates,
        min_churn_90d=min_churn_90d,
        min_file_loc=min_file_loc,
        prioritize_lenses=prioritize_lenses,
        plateau_escalation_after=plateau_escalation_after,
        max_consecutive_incremental=max_consecutive_incremental,
    )

    root, resolved_state, cfg_path = _prepare_config_path(repo, state_dir)

    with state_lock(resolved_state, "config"):
        cfg = load_config(root, state_dir=resolved_state)
        if clean_tier is not None:
            cfg["default_ambition"] = clean_tier

        raw_overrides = cfg.get("ambition_policy")
        overrides = {} if (reset_overrides or not isinstance(raw_overrides, dict)) else dict(raw_overrides)
        overrides.update(new_overrides)

        if overrides:
            cfg["ambition_policy"] = overrides
        else:
            cfg.pop("ambition_policy", None)

        atomic_write_json(cfg_path, cfg)

    explained = explain_ambition_policy(cfg)
    raw_pp = cfg.get("path_policies")
    return {
        "ok": True,
        "repo": str(root),
        "state_dir": str(resolved_state),
        "default_ambition": cfg.get("default_ambition", explained["effective_policy"]["tier"]),
        "overrides": overrides,
        "path_policies": raw_pp if isinstance(raw_pp, dict) else {},
        "effective_policy": explained["effective_policy"],
        "sources": explained["sources"],
    }


def set_path_policy(
    pattern: str,
    repo: Path | None = None,
    state_dir: Path | None = None,
    tier: str | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    """Create or update a glob-keyed path_policies overlay in config.json."""
    from .git_audit import atomic_write_json, load_config, state_lock

    if not isinstance(pattern, str):
        raise ValueError("Path policy glob pattern must be a non-empty string.")
    clean_pat = pattern.strip()
    if not clean_pat or not _normalize_selector(clean_pat):
        raise ValueError("Path policy glob pattern must be non-empty.")

    clean_tier = _normalize_optional_tier(tier)
    new_overrides = _build_override_dict(**kwargs)

    root, resolved_state, cfg_path = _prepare_config_path(repo, state_dir)

    with state_lock(resolved_state, "config"):
        cfg = load_config(root, state_dir=resolved_state)
        raw_pp = cfg.get("path_policies")
        path_policies = dict(raw_pp) if isinstance(raw_pp, dict) else {}
        raw_entry = path_policies.get(clean_pat)
        entry = dict(raw_entry) if isinstance(raw_entry, dict) else {}
        if clean_tier is not None:
            entry["tier"] = clean_tier
        entry.update(new_overrides)
        if not entry:
            raise ValueError("Specify at least one policy setting (e.g. --tier, --strategy, --min-impact).")

        path_policies[clean_pat] = entry
        cfg["path_policies"] = path_policies
        atomic_write_json(cfg_path, cfg)

    explained = explain_ambition_policy(cfg, paths=[clean_pat])
    return {
        "ok": True,
        "repo": str(root),
        "state_dir": str(resolved_state),
        "pattern": clean_pat,
        "overlay": entry,
        "path_policies": path_policies,
        "effective_policy": explained["effective_policy"],
        "sources": explained["sources"],
    }


def remove_path_policy(
    pattern: str,
    repo: Path | None = None,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    """Remove a glob-keyed path_policies overlay from config.json."""
    from .git_audit import atomic_write_json, load_config, resolve_repo_root, resolve_state_dir, state_lock

    if not isinstance(pattern, str) or not pattern.strip():
        raise ValueError("Path policy glob pattern must be non-empty.")
    clean_pat = pattern.strip()
    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    resolved_state.mkdir(parents=True, exist_ok=True)
    cfg_path = resolved_state / "config.json"

    with state_lock(resolved_state, "config"):
        cfg = load_config(root, state_dir=resolved_state)
        raw_pp = cfg.get("path_policies")
        path_policies = dict(raw_pp) if isinstance(raw_pp, dict) else {}
        removed = path_policies.pop(clean_pat, None) is not None
        if path_policies:
            cfg["path_policies"] = path_policies
        else:
            cfg.pop("path_policies", None)
        if removed:
            atomic_write_json(cfg_path, cfg)

    return {
        "ok": True,
        "repo": str(root),
        "state_dir": str(resolved_state),
        "pattern": clean_pat,
        "removed": removed,
        "path_policies": path_policies,
    }
