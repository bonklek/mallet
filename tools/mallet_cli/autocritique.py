"""Deterministic strategic repository profiler & AREAS generator (`mallet autocritique`).

Computes subsystem-level hotspots, git co-change coupling clusters, detected tech stack
& verification oracles, and 3-5 evidence-backed strategic AREAS ready for `mallet campaign init`.
"""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Any

from .ambition_policy import explain_ambition_policy
from .autocritique_helpers import (
    MAX_COCHANGE_COMMIT_FILES,
    _build_campaign_cmd,
    _compute_churn_and_cochange,
    _constrain_target_paths,
    _detect_stack_and_oracles,
    _partition_cochange_pairs,
    _recommend_monorepo_path_policies,
    _rollup_subsystems,
    _synthesize_candidate_areas,
)
from .codeowners import resolve_owner_scope
from .git_audit import (
    _extract_manifest_files,
    _matches_path_scope,
    is_ignored,
    list_snapshot_blobs,
    load_config,
    load_ignore_patterns,
    resolve_repo_root,
    resolve_state_dir,
)
from .status import _load_all_manifests
from .workspace_detect import (
    _LOCAL_CI_PREFIXES,
    _LOCAL_CI_TOKEN_SPLIT_RE,
    _clean_workspace_pattern,
    _detect_local_ci_entrypoints,
    _detect_monorepo_workspaces,
    _parse_go_work,
    _parse_pnpm_workspace_yaml,
    _read_manifest_text,
    _workspace_glob_regex,
)

SOURCE_EXTENSIONS = {
    ".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs",
    ".rs", ".go", ".java", ".kt", ".c", ".cc", ".cpp", ".h", ".hpp",
    ".rb", ".php", ".cs", ".swift", ".scala", ".ex", ".exs",
    ".sql", ".sh", ".bash", ".zsh", ".lean", ".tla", ".dfy",
}

MAX_LOC_FILE_BYTES = 512 * 1024

_TEST_DIR_NAMES = frozenset({"tests", "test", "__tests__"})
_TEST_FILE_SUFFIXES = (
    "_test.py",
    "_test.go",
    "_test.rs",
    ".test.ts",
    ".test.tsx",
    ".test.js",
    ".test.jsx",
    ".test.mjs",
    ".test.cjs",
    ".spec.ts",
    ".spec.tsx",
    ".spec.js",
    ".spec.jsx",
    ".spec.mjs",
    ".spec.cjs",
)


def _is_test_file(rel: str) -> bool:
    """Return True if a repo-relative path matches common test directory or filename conventions."""
    norm = rel.replace("\\", "/").strip("/")
    if not norm:
        return False
    parts = norm.lower().split("/")
    if any(part in _TEST_DIR_NAMES for part in parts[:-1]):
        return True
    name = parts[-1]
    if name.startswith("test_") and name.endswith(".py"):
        return True
    return name.endswith(_TEST_FILE_SUFFIXES)


def _subsystem_key(rel_path: str) -> str:
    """Group files into a meaningful 1- or 2-level subsystem bucket."""
    parts = Path(rel_path).parts
    if len(parts) <= 1:
        return "."
    if len(parts) == 2:
        return parts[0]
    if parts[0] in ("packages", "apps", "services", "crates", "libs", "modules", "tools", "src", "skills"):
        return f"{parts[0]}/{parts[1]}"
    return parts[0]


def _count_source_loc(repo: Path, rel_path: str) -> int:
    """Fast line count for source files (best-effort, skips binaries/oversized files)."""
    ext = Path(rel_path).suffix.lower()
    if ext not in SOURCE_EXTENSIONS:
        return 0
    full = repo / rel_path
    if full.is_symlink():
        return 0
    try:
        st = full.stat()
        if st.st_size > MAX_LOC_FILE_BYTES or st.st_size == 0:
            return 0
        raw = full.read_bytes()
        if b"\x00" in raw[:1024]:
            return 0
        return raw.count(b"\n") + (0 if raw.endswith(b"\n") else 1)
    except OSError:
        return 0


def generate_autocritique_dossier(
    repo: Path | None = None,
    state_dir: Path | None = None,
    snapshot: str = "head",
    paths: list[str] | None = None,
    owners: list[str] | None = None,
    max_areas: int = 5,
    ambition: str | None = None,
    strategy: str | None = None,
    separate_test_coupling: bool = False,
) -> dict[str, Any]:
    """Build a deterministic strategic repository dossier and 3-5 candidate AREAS."""
    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    cfg = load_config(root, state_dir=resolved_state)
    scoped_paths = [p for p in (paths or []) if p.strip()]
    scoped_owners = list(dict.fromkeys(o.strip() for o in (owners or []) if o and o.strip()))
    ignore_patterns = load_ignore_patterns(root, state_dir=resolved_state)

    raw_blobs = list_snapshot_blobs(
        root,
        snapshot=snapshot,
        paths=None if scoped_owners else paths,
        ignore_patterns=ignore_patterns,
    )
    all_non_ignored = sorted(rel for rel in raw_blobs.keys() if not is_ignored(rel, ignore_patterns))
    warnings: list[str] = []
    unmatched_owners: list[str] = []
    owner_file_set: set[str] = set()
    if scoped_owners:
        owner_file_set, unmatched_owners, owner_warnings = resolve_owner_scope(
            root, scoped_owners, all_non_ignored
        )
        warnings.extend(owner_warnings)

    blobs = {
        rel: sha
        for rel, sha in raw_blobs.items()
        if not is_ignored(rel, ignore_patterns)
        and (not scoped_paths or _matches_path_scope(rel, scoped_paths))
        and (not scoped_owners or rel in owner_file_set)
    }
    tracked_files = sorted(blobs.keys())
    unmatched_paths = [
        p for p in scoped_paths if not any(_matches_path_scope(rel, [p]) for rel in all_non_ignored)
    ]
    if unmatched_paths:
        warnings.append(f"No files matched path selector(s): {', '.join(unmatched_paths)}")
    if scoped_owners and owner_file_set and scoped_paths and not unmatched_paths and not tracked_files:
        warnings.append(
            f"No files matched intersection of owner(s) ({', '.join(scoped_owners)}) "
            f"and path(s) ({', '.join(scoped_paths)})"
        )

    explained = explain_ambition_policy(
        cfg,
        cli_ambition=ambition,
        cli_strategy=strategy,
        paths=scoped_paths or (tracked_files or None),
    )
    policy = explained["effective_policy"]

    churn_map, raw_coupled_pairs = _compute_churn_and_cochange(root, set(tracked_files))
    coupled_pairs, test_coupled_pairs = _partition_cochange_pairs(
        raw_coupled_pairs, separate_test_coupling, _is_test_file
    )
    stack = _detect_stack_and_oracles(root, tracked_files, resolved_state, snapshot=snapshot)
    active_strategy = str(policy.get("strategy") or "balanced")
    if active_strategy != "balanced" and policy.get("prioritize_lenses"):
        stack["recommended_lenses"] = list(
            dict.fromkeys([*policy["prioritize_lenses"], *stack["recommended_lenses"]])
        )

    audited_by_lens: dict[str, set[str]] = defaultdict(set)
    for manifest in _load_all_manifests(root, resolved_state):
        lens_name = str(manifest.get("lens", "")).strip()
        if not lens_name:
            continue
        for p, sha in _extract_manifest_files(manifest).items():
            if p in blobs and sha == blobs[p]:
                audited_by_lens[lens_name].add(p)

    subsystems, god_files, total_source_loc = _rollup_subsystems(
        root=root,
        tracked_files=tracked_files,
        churn_map=churn_map,
        audited_by_lens=audited_by_lens,
        recommended_lenses=stack["recommended_lenses"],
        subsystem_key_fn=_subsystem_key,
        count_loc_fn=_count_source_loc,
    )

    matched_scoped = [p for p in scoped_paths if p not in unmatched_paths]
    filtered_areas = _synthesize_candidate_areas(
        tracked_files=tracked_files,
        total_source_loc=total_source_loc,
        subsystems=subsystems,
        god_files=god_files,
        coupled_pairs=coupled_pairs,
        stack=stack,
        policy=policy,
        matched_scoped=matched_scoped,
        max_areas=max_areas,
    )
    recommended_path_policies = _recommend_monorepo_path_policies(
        root=root,
        stack=stack,
        subsystems=subsystems,
        tracked_files=tracked_files,
        churn_map=churn_map,
        count_loc_fn=_count_source_loc,
    )

    return {
        "repo": str(root),
        "state_dir": str(resolved_state),
        "snapshot": snapshot,
        "ambition": policy["tier"],
        "strategy": policy["strategy"],
        "matched_path_policy": explained["matched_path_policy"],
        "ambition_policy": policy,
        "policy_sources": explained["sources"],
        "scoped_paths": scoped_paths,
        "unmatched_paths": unmatched_paths,
        "scoped_owners": scoped_owners,
        "unmatched_owners": unmatched_owners,
        "separate_test_coupling": separate_test_coupling,
        "warnings": warnings,
        "summary": {
            "total_files": len(tracked_files),
            "total_source_loc": total_source_loc,
            "subsystem_count": len(subsystems),
            "monolith_file_count": len(god_files),
            "coupled_pair_count": len(coupled_pairs),
            "test_coupled_pair_count": len(test_coupled_pairs),
            "candidate_area_count": len(filtered_areas[:max_areas]),
        },
        "stack": stack,
        "top_subsystems": subsystems[:6],
        "top_monoliths": god_files[:6],
        "cochange_clusters": coupled_pairs[:6],
        "cochange_pairs": coupled_pairs[:6],
        "test_cochange_pairs": test_coupled_pairs[:6],
        "candidate_areas": filtered_areas[:max_areas],
        "recommended_path_policies": recommended_path_policies,
    }
