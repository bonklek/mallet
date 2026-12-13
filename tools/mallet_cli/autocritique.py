"""Deterministic strategic repository profiler & AREAS generator (`mallet autocritique`).

Computes subsystem-level hotspots, git co-change coupling clusters, detected tech stack
& verification oracles, and 3-5 evidence-backed strategic AREAS ready for `mallet campaign init`.
"""

from __future__ import annotations

import itertools
import json
import re
import shlex
import subprocess
import tomllib
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from .ambition_policy import (
    STRATEGY_AREA_PRIORITY,
    explain_ambition_policy,
    meets_blast_radius_floor,
    meets_impact_floor,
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
    run_git,
)
from .status import _load_all_manifests

SOURCE_EXTENSIONS = {
    ".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs",
    ".rs", ".go", ".java", ".kt", ".c", ".cc", ".cpp", ".h", ".hpp",
    ".rb", ".php", ".cs", ".swift", ".scala", ".ex", ".exs",
    ".sql", ".sh", ".bash", ".zsh", ".lean", ".tla", ".dfy",
}

MAX_COCHANGE_COMMIT_FILES = 25
MAX_LOC_FILE_BYTES = 512 * 1024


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
        # Ignore huge formatting / initial-import commits for coupling signal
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
    for (a, b), shared in pair_counts.most_common(12):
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
    return dict(churn), coupled_pairs[:8]


def _clean_workspace_pattern(raw: str) -> str:
    pat = raw.strip().strip("'\"")
    while pat.startswith("./"):
        pat = pat[2:]
    return pat.strip("/").replace("\\", "/")


def _workspace_glob_regex(pattern: str) -> re.Pattern[str] | None:
    core = _clean_workspace_pattern(pattern)
    if not core:
        return None
    out: list[str] = []
    i = 0
    n = len(core)
    while i < n:
        if core[i : i + 2] == "**":
            out.append(".+")
            i += 2
        elif core[i] == "*":
            out.append("[^/]+")
            i += 1
        elif core[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(core[i]))
            i += 1
    return re.compile("^" + "".join(out) + "$")


def _parse_pnpm_workspace_yaml(text: str) -> list[str]:
    patterns: list[str] = []
    in_packages = False
    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if not raw_line[0].isspace():
            in_packages = stripped.startswith("packages:")
            continue
        if in_packages and stripped.startswith("-"):
            val = stripped[1:].split("#", 1)[0].strip().strip("'\"")
            if val:
                patterns.append(val)
    return patterns


def _parse_go_work(text: str) -> list[str]:
    patterns: list[str] = []
    in_use_block = False
    for raw_line in text.splitlines():
        line = raw_line.split("//", 1)[0].strip()
        if not line:
            continue
        if in_use_block:
            if line == ")":
                in_use_block = False
                continue
            val = line.strip("'\"")
            if val:
                patterns.append(val)
            continue
        if line.startswith("use ") and "(" in line:
            in_use_block = True
            continue
        if line == "use(":
            in_use_block = True
            continue
        if line.startswith("use "):
            val = line[4:].strip().strip("'\"")
            if val:
                patterns.append(val)
    return patterns


def _read_manifest_text(
    repo: Path,
    rel_path: str,
    tracked_set: set[str],
    snapshot: str = "head",
) -> str | None:
    """Read a manifest file from HEAD (snapshot='head') or the working tree (snapshot='worktree')."""
    if rel_path not in tracked_set:
        return None
    if snapshot == "head":
        proc = run_git(repo, ["show", f"HEAD:{rel_path}"], check=False)
        if proc.returncode == 0:
            return proc.stdout
        return None
    full = repo / rel_path
    if full.is_symlink() or not full.is_file():
        return None
    try:
        return full.read_text(encoding="utf-8")
    except OSError:
        return None


def _detect_monorepo_workspaces(
    repo: Path,
    tracked_files: list[str],
    snapshot: str = "head",
) -> tuple[bool, list[str], list[str]]:
    """Detect monorepo workspace manifests and expand workspace globs against tracked_files."""
    tracked_set = set(tracked_files)
    dir_prefixes: set[str] = set()
    for rel in tracked_files:
        parts = rel.split("/")
        for idx in range(1, len(parts)):
            dir_prefixes.add("/".join(parts[:idx]))

    manifests: list[str] = []
    raw_patterns: list[str] = []

    pkg_text = _read_manifest_text(repo, "package.json", tracked_set, snapshot=snapshot)
    if pkg_text is not None:
        try:
            pkg_data = json.loads(pkg_text)
        except json.JSONDecodeError:
            pkg_data = {}
        ws = pkg_data.get("workspaces") if isinstance(pkg_data, dict) else None
        ws_list: list[str] = []
        if isinstance(ws, list):
            ws_list = [str(x) for x in ws if isinstance(x, str) and x.strip()]
        elif isinstance(ws, dict) and isinstance(ws.get("packages"), list):
            ws_list = [str(x) for x in ws["packages"] if isinstance(x, str) and x.strip()]
        if ws_list:
            manifests.append("package.json")
            raw_patterns.extend(ws_list)

    pnpm_text = _read_manifest_text(repo, "pnpm-workspace.yaml", tracked_set, snapshot=snapshot)
    if pnpm_text is not None:
        manifests.append("pnpm-workspace.yaml")
        raw_patterns.extend(_parse_pnpm_workspace_yaml(pnpm_text))

    cargo_text = _read_manifest_text(repo, "Cargo.toml", tracked_set, snapshot=snapshot)
    if cargo_text is not None:
        try:
            cargo_data = tomllib.loads(cargo_text)
        except (tomllib.TOMLDecodeError, ValueError):
            cargo_data = {}
        ws_tbl = cargo_data.get("workspace") if isinstance(cargo_data, dict) else None
        if isinstance(ws_tbl, dict):
            manifests.append("Cargo.toml")
            for m in ws_tbl.get("members") or []:
                if isinstance(m, str) and m.strip():
                    raw_patterns.append(m)
            for ex in ws_tbl.get("exclude") or []:
                if isinstance(ex, str) and ex.strip():
                    raw_patterns.append("!" + ex.lstrip("!"))

    gowork_text = _read_manifest_text(repo, "go.work", tracked_set, snapshot=snapshot)
    if gowork_text is not None:
        manifests.append("go.work")
        raw_patterns.extend(_parse_go_work(gowork_text))

    for marker in ("nx.json", "turbo.json", "lerna.json"):
        if marker in tracked_set:
            manifests.append(marker)

    inc_rxs: list[re.Pattern[str]] = []
    exc_rxs: list[re.Pattern[str]] = []
    for raw in raw_patterns:
        s = raw.strip()
        if not s:
            continue
        if s.startswith("!"):
            rx = _workspace_glob_regex(s[1:])
            if rx is not None:
                exc_rxs.append(rx)
        else:
            rx = _workspace_glob_regex(s)
            if rx is not None:
                inc_rxs.append(rx)

    matched_pkgs: set[str] = set()
    if inc_rxs:
        for d in dir_prefixes:
            if any(rx.match(d) for rx in inc_rxs) and not any(rx.match(d) for rx in exc_rxs):
                matched_pkgs.add(d)

    if not matched_pkgs:
        conventional = {
            f"{p.split('/')[0]}/{p.split('/')[1]}"
            for p in tracked_files
            if p.startswith(("packages/", "apps/", "services/", "crates/", "libs/")) and p.count("/") >= 2
        }
        if len(conventional) >= 2 or (manifests and conventional):
            matched_pkgs = conventional

    workspace_packages = sorted(matched_pkgs)
    is_monorepo = bool(manifests) or len(workspace_packages) >= 2
    return is_monorepo, workspace_packages, sorted(dict.fromkeys(manifests))


_LOCAL_CI_PREFIXES = ("tools/", "scripts/", "ci/", ".github/", "bin/", "hack/")
_LOCAL_CI_TOKEN_SPLIT_RE = re.compile(r"[\s;&|()\"'=`]+")


def _detect_local_ci_entrypoints(
    repo: Path,
    tracked_files: list[str],
    snapshot: str = "head",
) -> list[str]:
    """Detect tracked local CI/check scripts referenced by package.json scripts, Makefile, or pyproject.toml."""
    tracked_set = set(tracked_files)
    candidate_blobs: list[str] = []

    pkg_text = _read_manifest_text(repo, "package.json", tracked_set, snapshot=snapshot)
    if pkg_text is not None:
        try:
            pkg_data = json.loads(pkg_text)
        except json.JSONDecodeError:
            pkg_data = {}
        scripts = pkg_data.get("scripts") if isinstance(pkg_data, dict) else None
        if isinstance(scripts, dict):
            for val in scripts.values():
                if isinstance(val, str) and val.strip():
                    candidate_blobs.append(val)

    for mk in ("Makefile", "GNUmakefile"):
        mk_text = _read_manifest_text(repo, mk, tracked_set, snapshot=snapshot)
        if mk_text is not None:
            candidate_blobs.append(mk_text)

    pyproj_text = _read_manifest_text(repo, "pyproject.toml", tracked_set, snapshot=snapshot)
    if pyproj_text is not None:
        try:
            pyproj_data = tomllib.loads(pyproj_text)
        except (tomllib.TOMLDecodeError, ValueError):
            pyproj_data = {}

        def _collect_strings(obj: Any) -> None:
            if isinstance(obj, str):
                candidate_blobs.append(obj)
            elif isinstance(obj, list):
                for item in obj:
                    _collect_strings(item)
            elif isinstance(obj, dict):
                for v in obj.values():
                    _collect_strings(v)

        _collect_strings(pyproj_data)

    found: set[str] = set()
    for blob in candidate_blobs:
        for raw_tok in _LOCAL_CI_TOKEN_SPLIT_RE.split(blob):
            tok = raw_tok.strip()
            while tok.startswith("./"):
                tok = tok[2:]
            if not tok or tok not in tracked_set:
                continue
            if tok.startswith(_LOCAL_CI_PREFIXES):
                found.add(tok)
    return sorted(found)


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
        "/test" in f"/{f.lower()}" or f.lower().startswith("tests/") or "_test." in f.lower() or ".test." in f.lower() or ".spec." in f.lower()
        for f in tracked_files
    )
    has_benchmarks = any(
        "bench" in f.lower() or "perf" in f.lower()
        for f in tracked_files
    )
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
        recommended_lenses.append("query-perf")
        recommended_lenses.append("compat-audit")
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
        # If target is a broader parent bucket (e.g., tools/build or ".") containing narrower
        # caller selectors (e.g., tools/build/test or tools/build/test/a.ts), narrow to the selector(s).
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


def generate_autocritique_dossier(
    repo: Path | None = None,
    state_dir: Path | None = None,
    snapshot: str = "head",
    paths: list[str] | None = None,
    owners: list[str] | None = None,
    max_areas: int = 5,
    ambition: str | None = None,
    strategy: str | None = None,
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
    all_non_ignored = sorted(
        rel for rel in raw_blobs.keys() if not is_ignored(rel, ignore_patterns)
    )
    warnings: list[str] = []
    unmatched_owners: list[str] = []
    owner_file_set: set[str] = set()
    if scoped_owners:
        owner_file_set, unmatched_owners, owner_warnings = resolve_owner_scope(
            root, scoped_owners, all_non_ignored
        )
        warnings.extend(owner_warnings)

    # Filter out ignored files and out-of-scope tracked files (list_snapshot_blobs keeps all tracked
    # files for rename detection in scan_repo, so the profiler must narrow its own inventory).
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

    churn_map, coupled_pairs = _compute_churn_and_cochange(root, set(tracked_files))
    stack = _detect_stack_and_oracles(root, tracked_files, resolved_state, snapshot=snapshot)
    active_strategy = str(policy.get("strategy") or "balanced")
    if active_strategy != "balanced" and policy.get("prioritize_lenses"):
        stack["recommended_lenses"] = list(
            dict.fromkeys([*policy["prioritize_lenses"], *stack["recommended_lenses"]])
        )

    # Compute audited coverage per lens from existing manifests
    audited_by_lens: dict[str, set[str]] = defaultdict(set)
    for manifest in _load_all_manifests(root, resolved_state):
        lens_name = str(manifest.get("lens", "")).strip()
        if not lens_name:
            continue
        for p, sha in _extract_manifest_files(manifest).items():
            if p in blobs and sha == blobs[p]:
                audited_by_lens[lens_name].add(p)

    # Subsystem rollups
    subsystems_acc: dict[str, dict[str, Any]] = {}
    god_files: list[dict[str, Any]] = []
    total_source_loc = 0

    for rel in tracked_files:
        sub = _subsystem_key(rel)
        loc = _count_source_loc(root, rel)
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
            for lens_name in stack["recommended_lenses"][:5]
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
                "largest_files": sorted(
                    acc["monolith_files"], key=lambda x: (-x["loc"], x["path"])
                )[:3],
                "uncovered_lenses": uncovered,
                "leverage_score": hot_score,
            }
        )

    subsystems.sort(key=lambda s: (-s["leverage_score"], -s["source_loc"], s["subsystem"]))
    god_files.sort(key=lambda g: (-g["loc"], -g["churn_90d"], g["path"]))

    # Synthesize 3-5 concrete, evidence-backed candidate AREAS
    matched_scoped = [p for p in scoped_paths if p not in unmatched_paths]
    candidate_areas: list[dict[str, Any]] = []

    # AREA A: High-churn monolith / architectural decomposition (only when breaking refactors are allowed)
    if god_files and policy["allow_breaking_refactor"]:
        top_monolith_sub = subsystems[0] if subsystems else None
        top_paths = _constrain_target_paths([g["path"] for g in god_files[:4]], matched_scoped)
        monolith_loc = sum(g["loc"] for g in god_files[:5])
        sub_label = top_monolith_sub["subsystem"] if top_monolith_sub else "core"
        title = f"Decompose high-churn monoliths in {sub_label}"
        area_desc = (
            f"{len(god_files)} files >= 500 LOC (top 5 total {monolith_loc} LOC) "
            f"concentrate change risk and coupling."
        )
        north_star = "Split top monolith modules (< 500 LOC per module) with zero regression in tests & CLI parity"
        lenses = ["architecture", "bug-audit"]
        top_files_desc = ", ".join(
            f"{g['path']} ({g['loc']} LOC, churn={g['churn_90d']})" for g in god_files[:4]
        )
        candidate_areas.append(
            {
                "area_id": "area-monolith-decomposition",
                "title": title,
                "blast_radius": "subsystem",
                "impact_tier": "breakthrough" if len(god_files) >= 4 else "major",
                "evidence": f"Top large files: {top_files_desc}",
                "north_star": north_star,
                "candidate_lenses": lenses,
                "target_paths": top_paths,
                "suggested_campaign_cmd": _build_campaign_cmd(
                    "camp-monolith-decomp",
                    title,
                    area_desc,
                    north_star,
                    "breakthrough" if len(god_files) >= 4 else "major",
                    "subsystem",
                    lenses,
                    top_paths,
                ),
            }
        )

    # AREA B: Co-change coupling & shared contract boundaries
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
                    "camp-cochange-contracts",
                    title,
                    area_desc,
                    north_star,
                    "major",
                    "subsystem",
                    lenses,
                    coupled_files,
                ),
            }
        )

    # AREA C: Cross-lens blind spots on hottest subsystem
    hot_with_blindspots = [s for s in subsystems if s["uncovered_lenses"] and s["source_loc"] > 0]
    if hot_with_blindspots:
        hottest = hot_with_blindspots[0]
        missing = hottest["uncovered_lenses"][:3]
        title = f"Close {', '.join(missing)} blind spots in {hottest['subsystem']}"
        area_desc = (
            f"Hottest subsystem '{hottest['subsystem']}' ({hottest['file_count']} files, "
            f"{hottest['source_loc']} LOC, churn_90d={hottest['churn_90d']}) has 0% audited coverage on {', '.join(missing)}."
        )
        north_star = f"Achieve >= 80% audited coverage across {', '.join(missing)} in {hottest['subsystem']} and fix all P0/major findings"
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
                    "camp-blindspot-hardening",
                    title,
                    area_desc,
                    north_star,
                    "major",
                    "subsystem",
                    missing,
                    blindspot_targets,
                ),
            }
        )

    # AREA D: Missing locked verification / benchmark / CI speed oracles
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
                "evidence": f"verifier_locks={stack['verifier_lock_count']}, has_ci={stack['has_ci']}, has_benchmarks={stack['has_benchmarks']}, missing={stack['missing_oracles']}",
                "north_star": north_star,
                "candidate_lenses": lenses,
                "target_paths": ci_targets,
                "suggested_campaign_cmd": _build_campaign_cmd(
                    "camp-ci-and-oracles",
                    title,
                    area_desc,
                    north_star,
                    "breakthrough",
                    "repo",
                    lenses,
                    ci_targets,
                ),
            }
        )

    # AREA E: Prior-art & SOTA capability benchmark (always gives an ambitious outward-looking lever)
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
                    "camp-prior-art-leap",
                    title,
                    area_desc,
                    north_star,
                    "major",
                    "repo",
                    lenses,
                    top_sub_paths,
                ),
            }
        )

    # Apply ambition policy mechanical floors to candidate AREAS
    filtered_areas = [
        area
        for area in candidate_areas
        if meets_impact_floor(area.get("impact_tier"), policy["min_impact_tier"])
        and meets_blast_radius_floor(area.get("blast_radius"), policy["min_blast_radius"])
    ]
    # If strict moonshot filters out all generated areas, keep breakthrough/repo-eligible areas or synthesize one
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

    # Reorder candidate AREAS according to strategy profile boost
    strat_boost = STRATEGY_AREA_PRIORITY.get(policy.get("strategy", "balanced"), {})
    if strat_boost:
        filtered_areas.sort(key=lambda a: -strat_boost.get(a.get("area_id", ""), 0))

    # Recommend per-package path policies for multi-package monorepos
    recommended_path_policies: list[dict[str, Any]] = []
    ws_pkgs = stack.get("workspace_packages") or []
    if len(ws_pkgs) >= 2:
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
                pkg_loc = sum(_count_source_loc(root, f) for f in pkg_files)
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
        "warnings": warnings,
        "summary": {
            "total_files": len(tracked_files),
            "total_source_loc": total_source_loc,
            "subsystem_count": len(subsystems),
            "monolith_file_count": len(god_files),
            "coupled_pair_count": len(coupled_pairs),
            "candidate_area_count": len(filtered_areas[:max_areas]),
        },
        "stack": stack,
        "top_subsystems": subsystems[:6],
        "top_monoliths": god_files[:6],
        "cochange_clusters": coupled_pairs[:6],
        "candidate_areas": filtered_areas[:max_areas],
        "recommended_path_policies": recommended_path_policies,
    }
