"""Cohesive pure helpers for `mallet autocritique` (co-change scoring, stack/oracle detection, rollups, AREA synthesis)."""

from __future__ import annotations

import itertools
import shlex
from collections import Counter
from pathlib import Path
from typing import Any, Callable

from .ambition_policy import (
    STRATEGY_AREA_PRIORITY,
    meets_blast_radius_floor,
    meets_impact_floor,
)
from .git_audit import _matches_path_scope, run_git
from .workspace_detect import (
    _detect_local_ci_entrypoints,
    _detect_monorepo_workspaces,
)

MAX_COCHANGE_COMMIT_FILES = 25


def _compute_churn_and_cochange(
    repo: Path,
    allowed_files: set[str],
    days: int = 90,
    max_commits: int = 300,
) -> tuple[dict[str, int], list[dict[str, Any]]]:
    """Single-pass git log to compute 90-day per-file churn and co-change coupling pairs."""
    churn: Counter[str] = Counter()
    pair_counts: Counter[tuple[str, str]] = Counter()
    try:
        proc = run_git(
            repo,
            [
                "log",
                f"--since={days}.days.ago",
                f"-n{max_commits}",
                "--name-only",
                "--pretty=format:---MALLET-COMMIT---",
            ],
            check=False,
        )
        out = proc.stdout if proc.returncode == 0 else ""
    except Exception:
        return {}, []

    current_commit_files: set[str] = set()

    def _flush() -> None:
        if not current_commit_files:
            return
        for f in current_commit_files:
            churn[f] += 1
        if 2 <= len(current_commit_files) <= MAX_COCHANGE_COMMIT_FILES:
            for a, b in itertools.combinations(sorted(current_commit_files), 2):
                pair_counts[(a, b)] += 1

    for raw_line in out.splitlines():
        line = raw_line.strip()
        if line == "---MALLET-COMMIT---":
            _flush()
            current_commit_files = set()
            continue
        if line and line in allowed_files:
            current_commit_files.add(line)
    _flush()

    coupled_pairs: list[dict[str, Any]] = []
    for (a, b), shared in pair_counts.items():
        if shared < 2:
            continue
        union = churn[a] + churn[b] - shared
        jaccard = round(shared / union, 3) if union > 0 else 0.0
        coupled_pairs.append(
            {
                "file_a": a,
                "file_b": b,
                "shared_commits": shared,
                "jaccard": jaccard,
            }
        )
    coupled_pairs.sort(key=lambda item: (-item["shared_commits"], -item["jaccard"], item["file_a"], item["file_b"]))
    return dict(churn), coupled_pairs


def _partition_cochange_pairs(
    raw_coupled_pairs: list[dict[str, Any]],
    separate_test_coupling: bool,
    is_test_fn: Callable[[str], bool],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if not separate_test_coupling:
        return raw_coupled_pairs[:8], []
    prod_pairs: list[dict[str, Any]] = []
    test_pairs: list[dict[str, Any]] = []
    for pair in raw_coupled_pairs:
        if is_test_fn(pair["file_a"]) or is_test_fn(pair["file_b"]):
            test_pairs.append(pair)
        else:
            prod_pairs.append(pair)
    return prod_pairs[:8], test_pairs[:8]


def _detect_stack_and_oracles(
    repo: Path,
    tracked_files: list[str],
    state_dir: Path,
    snapshot: str = "head",
) -> dict[str, Any]:
    """Detect repository languages, monorepo layout, CI pipelines, and missing oracles."""
    ext_counts: Counter[str] = Counter()
    for rel in tracked_files:
        ext = Path(rel).suffix.lower()
        if ext:
            ext_counts[ext] += 1

    languages: list[str] = []
    if ext_counts[".py"] > 0 or "pyproject.toml" in tracked_files or "setup.py" in tracked_files:
        languages.append("python")
    if (ext_counts[".ts"] + ext_counts[".tsx"]) > 0 or "tsconfig.json" in tracked_files:
        languages.append("typescript")
    if (ext_counts[".js"] + ext_counts[".jsx"] + ext_counts[".mjs"]) > 0 or "package.json" in tracked_files:
        languages.append("javascript")
    if ext_counts[".rs"] > 0 or "Cargo.toml" in tracked_files:
        languages.append("rust")
    if ext_counts[".go"] > 0 or "go.mod" in tracked_files:
        languages.append("go")
    if ext_counts[".sql"] > 0:
        languages.append("sql")
    if ext_counts[".lean"] > 0:
        languages.append("lean4")
    if ext_counts[".tla"] > 0 or ext_counts[".dfy"] > 0:
        languages.append("formal-specs")

    has_ci = any(
        f.startswith(".github/workflows/") or f in (".gitlab-ci.yml", "Jenkinsfile", ".circleci/config.yml")
        for f in tracked_files
    )
    has_tests = any(
        "/test" in f"/{f.lower()}"
        or f.lower().startswith("tests/")
        or "_test." in f.lower()
        or ".test." in f.lower()
        or ".spec." in f.lower()
        for f in tracked_files
    )
    has_benchmarks = any("bench" in f.lower() or "perf" in f.lower() for f in tracked_files)
    has_docker = any(
        Path(f).name.startswith("Dockerfile") or Path(f).name.startswith("docker-compose")
        for f in tracked_files
    )
    has_monorepo, workspace_packages, workspace_manifests = _detect_monorepo_workspaces(
        repo, tracked_files, snapshot=snapshot
    )
    local_ci_entrypoints = _detect_local_ci_entrypoints(repo, tracked_files, snapshot=snapshot)
    locks_dir = state_dir / "locks"
    locks = sorted(locks_dir.glob("*.json")) if locks_dir.is_dir() else []

    recommended_lenses: list[str] = ["bug-audit", "architecture", "efficiency", "security"]
    if has_ci:
        recommended_lenses.append("ci-perf")
    if has_tests:
        recommended_lenses.append("mutation-test")
    if "sql" in languages:
        recommended_lenses.extend(["query-perf", "compat-audit"])
    if "typescript" in languages or "javascript" in languages or has_docker:
        recommended_lenses.append("size-mem-grind")
    if "lean4" in languages:
        recommended_lenses.append("math-proof")
    if "formal-specs" in languages or "rust" in languages:
        recommended_lenses.append("formal-verify")

    missing_oracles: list[str] = []
    if not locks:
        missing_oracles.append("no_verifier_locks")
    if not has_benchmarks:
        missing_oracles.append("no_benchmark_harness")
    if not has_tests:
        missing_oracles.append("no_test_suite_detected")

    return {
        "languages": languages,
        "monorepo": has_monorepo,
        "workspace_packages": workspace_packages,
        "workspace_manifests": workspace_manifests,
        "has_ci": has_ci,
        "local_ci_entrypoints": local_ci_entrypoints,
        "has_tests": has_tests,
        "has_benchmarks": has_benchmarks,
        "has_docker": has_docker,
        "verifier_lock_count": len(locks),
        "missing_oracles": missing_oracles,
        "recommended_lenses": recommended_lenses,
    }


def _constrain_target_paths(
    raw_targets: list[str],
    matched_scoped: list[str],
) -> list[str]:
    """Intersect candidate target_paths with caller --path selectors so suggestions never expand scope."""
    if not matched_scoped:
        return raw_targets
    constrained: list[str] = []
    seen: set[str] = set()

    def _add(p: str) -> None:
        if p and p not in seen:
            seen.add(p)
            constrained.append(p)

    for target in raw_targets:
        clean = target.rstrip("/")
        if not clean:
            continue
        if _matches_path_scope(clean, matched_scoped):
            _add(target)
            continue
        for sel in matched_scoped:
            sel_clean = sel.rstrip("/")
            if clean == "." or _matches_path_scope(sel_clean, [clean]):
                _add(sel)
    return constrained or list(matched_scoped)


def _build_campaign_cmd(
    campaign_id: str,
    title: str,
    area: str,
    north_star: str,
    impact_tier: str,
    blast_radius: str,
    lenses: list[str],
    target_paths: list[str],
) -> str:
    parts = [
        "mallet campaign init",
        f"--campaign-id {shlex.quote(campaign_id)}",
        f"--title {shlex.quote(title)}",
        f"--area {shlex.quote(area)}",
        f"--north-star {shlex.quote(north_star)}",
        f"--impact-tier {impact_tier}",
        f"--blast-radius {blast_radius}",
    ]
    if lenses:
        parts.append("--lenses " + " ".join(shlex.quote(x) for x in lenses))
    if target_paths:
        parts.append("--target-paths " + " ".join(shlex.quote(x) for x in target_paths))
    return " ".join(parts)


def _rollup_subsystems(
    *,
    root: Path,
    tracked_files: list[str],
    churn_map: dict[str, int],
    audited_by_lens: dict[str, set[str]],
    recommended_lenses: list[str],
    subsystem_key_fn: Callable[[str], str],
    count_loc_fn: Callable[[Path, str], int],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
    subsystems_acc: dict[str, dict[str, Any]] = {}
    god_files: list[dict[str, Any]] = []
    total_source_loc = 0

    for rel in tracked_files:
        sub = subsystem_key_fn(rel)
        loc = count_loc_fn(root, rel)
        total_source_loc += loc
        ch = churn_map.get(rel, 0)
        acc = subsystems_acc.setdefault(
            sub,
            {
                "subsystem": sub,
                "file_count": 0,
                "source_loc": 0,
                "churn_90d": 0,
                "monolith_files": [],
                "files": [],
            },
        )
        acc["file_count"] += 1
        acc["source_loc"] += loc
        acc["churn_90d"] += ch
        acc["files"].append(rel)
        if loc >= 500:
            item = {"path": rel, "loc": loc, "churn_90d": ch, "subsystem": sub}
            acc["monolith_files"].append(item)
            god_files.append(item)

    subsystems: list[dict[str, Any]] = []
    for sub, acc in subsystems_acc.items():
        sub_files = set(acc["files"])
        uncovered = [
            lens_name
            for lens_name in recommended_lenses[:5]
            if not (sub_files & audited_by_lens.get(lens_name, set()))
        ]
        hot_score = (
            acc["churn_90d"] * 3
            + len(acc["monolith_files"]) * 25
            + min(acc["source_loc"] // 400, 40)
            + len(uncovered) * 5
        )
        subsystems.append(
            {
                "subsystem": sub,
                "file_count": acc["file_count"],
                "source_loc": acc["source_loc"],
                "churn_90d": acc["churn_90d"],
                "monolith_count": len(acc["monolith_files"]),
                "largest_files": sorted(acc["monolith_files"], key=lambda x: (-x["loc"], x["path"]))[:3],
                "uncovered_lenses": uncovered,
                "leverage_score": hot_score,
            }
        )

    subsystems.sort(key=lambda s: (-s["leverage_score"], -s["source_loc"], s["subsystem"]))
    god_files.sort(key=lambda g: (-g["loc"], -g["churn_90d"], g["path"]))
    return subsystems, god_files, total_source_loc


def _synthesize_candidate_areas(
    *,
    tracked_files: list[str],
    total_source_loc: int,
    subsystems: list[dict[str, Any]],
    god_files: list[dict[str, Any]],
    coupled_pairs: list[dict[str, Any]],
    stack: dict[str, Any],
    policy: dict[str, Any],
    matched_scoped: list[str],
    max_areas: int,
) -> list[dict[str, Any]]:
    candidate_areas: list[dict[str, Any]] = []

    if god_files and policy["allow_breaking_refactor"]:
        top_monolith_sub = subsystems[0] if subsystems else None
        top_paths = _constrain_target_paths([g["path"] for g in god_files[:4]], matched_scoped)
        monolith_loc = sum(g["loc"] for g in god_files[:5])
        sub_label = top_monolith_sub["subsystem"] if top_monolith_sub else "core"
        title = f"Decompose high-churn monoliths in {sub_label}"
        area_desc = (
            f"{len(god_files)} files >= 500 LOC (top 5 total {monolith_loc} LOC) "
            "concentrate change risk and coupling."
        )
        north_star = "Split top monolith modules (< 500 LOC per module) with zero regression in tests & CLI parity"
        lenses = ["architecture", "bug-audit"]
        tier = "breakthrough" if len(god_files) >= 4 else "major"
        top_files_desc = ", ".join(f"{g['path']} ({g['loc']} LOC, churn={g['churn_90d']})" for g in god_files[:4])
        candidate_areas.append(
            {
                "area_id": "area-monolith-decomposition",
                "title": title,
                "blast_radius": "subsystem",
                "impact_tier": tier,
                "evidence": f"Top large files: {top_files_desc}",
                "north_star": north_star,
                "candidate_lenses": lenses,
                "target_paths": top_paths,
                "suggested_campaign_cmd": _build_campaign_cmd(
                    "camp-monolith-decomp", title, area_desc, north_star, tier, "subsystem", lenses, top_paths
                ),
            }
        )

    if coupled_pairs:
        top_pairs = coupled_pairs[:3]
        coupled_files = _constrain_target_paths(
            sorted({f for p in top_pairs for f in (p["file_a"], p["file_b"])})[:6],
            matched_scoped,
        )
        title = "Extract shared contracts for tightly coupled co-changing modules"
        area_desc = (
            f"Top co-changing pairs share {top_pairs[0]['shared_commits']} commits in 90d "
            f"(jaccard={top_pairs[0]['jaccard']}), signaling hidden cross-file contracts."
        )
        north_star = (
            "Reduce cross-module co-change coupling by >= 50% or achieve zero untested cross-module "
            "contracts via explicit contract_dependencies"
        )
        lenses = ["architecture", "compat-audit", "bug-audit"]
        candidate_areas.append(
            {
                "area_id": "area-cochange-coupling",
                "title": title,
                "blast_radius": "subsystem",
                "impact_tier": "major",
                "evidence": "; ".join(
                    f"{p['file_a']} <-> {p['file_b']} ({p['shared_commits']} shared commits, jaccard={p['jaccard']})"
                    for p in top_pairs
                ),
                "north_star": north_star,
                "candidate_lenses": lenses,
                "target_paths": coupled_files,
                "suggested_campaign_cmd": _build_campaign_cmd(
                    "camp-cochange-contracts", title, area_desc, north_star, "major", "subsystem", lenses, coupled_files
                ),
            }
        )

    hot_with_blindspots = [s for s in subsystems if s["uncovered_lenses"] and s["source_loc"] > 0]
    if hot_with_blindspots:
        hottest = hot_with_blindspots[0]
        missing = hottest["uncovered_lenses"][:3]
        title = f"Close {', '.join(missing)} blind spots in {hottest['subsystem']}"
        area_desc = (
            f"Hottest subsystem '{hottest['subsystem']}' ({hottest['file_count']} files, "
            f"{hottest['source_loc']} LOC, churn_90d={hottest['churn_90d']}) has 0% audited coverage on {', '.join(missing)}."
        )
        north_star = (
            f"Achieve >= 80% audited coverage across {', '.join(missing)} in {hottest['subsystem']} "
            "and fix all P0/major findings"
        )
        blindspot_targets = _constrain_target_paths([hottest["subsystem"]], matched_scoped)
        candidate_areas.append(
            {
                "area_id": "area-cross-lens-blindspots",
                "title": title,
                "blast_radius": "subsystem",
                "impact_tier": "major",
                "evidence": area_desc,
                "north_star": north_star,
                "candidate_lenses": missing,
                "target_paths": blindspot_targets,
                "suggested_campaign_cmd": _build_campaign_cmd(
                    "camp-blindspot-hardening", title, area_desc, north_star, "major", "subsystem", missing, blindspot_targets
                ),
            }
        )

    has_ci_surface = bool(stack["has_ci"] or stack.get("local_ci_entrypoints"))
    if tracked_files and (stack["missing_oracles"] or has_ci_surface):
        oracles_desc = ", ".join(stack["missing_oracles"]) if stack["missing_oracles"] else "CI critical-path wall-clock"
        title = "Establish locked benchmark & CI wall-clock verification oracles"
        area_desc = (
            f"Verification/CI leverage gap ({oracles_desc}); locking deterministic evaluators enables safe continuous metric grinding."
        )
        north_star = "Lock >= 1 immutable verifier contract (mallet verify-lock) and cut CI/test wall-clock >= 40% with zero dropped checks"
        lenses = ["ci-perf", "efficiency", "metric-grind"] if has_ci_surface else ["efficiency", "metric-grind"]
        ci_raw_targets = list(
            dict.fromkeys(
                [
                    *[f for f in tracked_files if f.startswith(".github/workflows/")][:3],
                    *(stack.get("local_ci_entrypoints") or [])[:3],
                ]
            )
        )
        if not ci_raw_targets and subsystems:
            ci_raw_targets = [subsystems[0]["subsystem"]]
        ci_targets = _constrain_target_paths(ci_raw_targets, matched_scoped)
        candidate_areas.append(
            {
                "area_id": "area-verification-and-ci-oracles",
                "title": title,
                "blast_radius": "repo",
                "impact_tier": "breakthrough",
                "evidence": (
                    f"verifier_locks={stack['verifier_lock_count']}, has_ci={stack['has_ci']}, "
                    f"has_benchmarks={stack['has_benchmarks']}, missing={stack['missing_oracles']}"
                ),
                "north_star": north_star,
                "candidate_lenses": lenses,
                "target_paths": ci_targets,
                "suggested_campaign_cmd": _build_campaign_cmd(
                    "camp-ci-and-oracles", title, area_desc, north_star, "breakthrough", "repo", lenses, ci_targets
                ),
            }
        )

    if tracked_files and len(candidate_areas) < max_areas:
        title = "Benchmark against external SOTA prior art and close top capability gaps"
        area_desc = "Survey top external implementations for this repository's core problem domain to identify 5-10x algorithmic or UX leaps."
        north_star = "Log >= 3 non-duplicated prior-art claims in .mallet/research/ and ship top structural upgrade"
        lenses = ["prior-art", "efficiency", "architecture"]
        top_sub_paths = _constrain_target_paths(
            [s["subsystem"] for s in subsystems[:2] if s["subsystem"] != "."],
            matched_scoped,
        )
        candidate_areas.append(
            {
                "area_id": "area-prior-art-sota",
                "title": title,
                "blast_radius": "repo",
                "impact_tier": "major",
                "evidence": f"Detected stack={stack['languages'] or ['general']}, tracked_files={len(tracked_files)}, total_source_loc={total_source_loc}",
                "north_star": north_star,
                "candidate_lenses": lenses,
                "target_paths": top_sub_paths,
                "suggested_campaign_cmd": _build_campaign_cmd(
                    "camp-prior-art-leap", title, area_desc, north_star, "major", "repo", lenses, top_sub_paths
                ),
            }
        )

    filtered_areas = [
        area
        for area in candidate_areas
        if meets_impact_floor(area.get("impact_tier"), policy["min_impact_tier"])
        and meets_blast_radius_floor(area.get("blast_radius"), policy["min_blast_radius"])
    ]
    if not filtered_areas and candidate_areas:
        top = dict(candidate_areas[0])
        top["impact_tier"] = policy["min_impact_tier"]
        top["blast_radius"] = policy["min_blast_radius"]
        top["suggested_campaign_cmd"] = _build_campaign_cmd(
            "camp-moonshot-leap",
            top["title"],
            top["evidence"],
            top["north_star"],
            top["impact_tier"],
            top["blast_radius"],
            top["candidate_lenses"],
            top["target_paths"],
        )
        filtered_areas = [top]

    strat_boost = STRATEGY_AREA_PRIORITY.get(policy.get("strategy", "balanced"), {})
    if strat_boost:
        filtered_areas.sort(key=lambda a: -strat_boost.get(a.get("area_id", ""), 0))
    return filtered_areas


def _recommend_monorepo_path_policies(
    *,
    root: Path,
    stack: dict[str, Any],
    subsystems: list[dict[str, Any]],
    tracked_files: list[str],
    churn_map: dict[str, int],
    count_loc_fn: Callable[[Path, str], int],
) -> list[dict[str, Any]]:
    recommended_path_policies: list[dict[str, Any]] = []
    ws_pkgs = stack.get("workspace_packages") or []
    if len(ws_pkgs) < 2:
        return recommended_path_policies

    sub_by_name = {s["subsystem"]: s for s in subsystems}
    scored_pkgs: list[tuple[int, int, str]] = []
    for pkg in ws_pkgs:
        if pkg in sub_by_name:
            sub = sub_by_name[pkg]
            scored_pkgs.append((sub["leverage_score"], sub["source_loc"], pkg))
        else:
            prefix = pkg + "/"
            pkg_files = [f for f in tracked_files if f.startswith(prefix)]
            pkg_churn = sum(churn_map.get(f, 0) for f in pkg_files)
            pkg_loc = sum(count_loc_fn(root, f) for f in pkg_files)
            scored_pkgs.append((pkg_churn * 3 + min(pkg_loc // 400, 40), pkg_loc, pkg))
    scored_pkgs.sort(key=lambda item: (-item[0], -item[1], item[2]))
    for score, _loc, pkg in scored_pkgs[:5]:
        pat = f"{pkg}/**"
        recommended_path_policies.append(
            {
                "package": pkg,
                "pattern": pat,
                "recommended_tier": "high",
                "leverage_score": score,
                "command": f"mallet ambition set-path {shlex.quote(pat)} --tier high",
            }
        )
    return recommended_path_policies
