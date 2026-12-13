"""Pre-flight environment readiness check (`mallet doctor`) with ancestor writability and active lock verification."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from .ambition_policy import (
    VALID_AMBITIONS,
    VALID_BLAST_RADII,
    VALID_IMPACT_TIERS,
    VALID_STRATEGIES,
    explain_ambition_policy,
)
from .codeowners import load_codeowners
from .git_audit import resolve_repo_root, resolve_state_dir, run_git
from .verifier_guard import check_all_locks

OPTIONAL_TOOLCHAINS = ("gh", "lean", "lake", "kani", "tlc", "verus", "dafny")


def _nearest_existing_ancestor(path: Path) -> Path:
    probe = path
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    return probe


def run_doctor(
    repo: Path | None = None,
    state_dir: Path | None = None,
    strict_locks: bool = False,
    required_locks: list[str] | None = None,
) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    warnings: list[str] = []
    overall_ok = True

    # 1. Python version >= 3.10
    py_ok = sys.version_info >= (3, 10)
    if not py_ok:
        overall_ok = False
    checks.append(
        {
            "name": "python_version",
            "ok": py_ok,
            "detail": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        }
    )

    # 2. Git CLI availability (invoke without -C so a missing --repo path doesn't misreport git_cli)
    try:
        git_ver = subprocess.run(
            ["git", "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        git_ok = git_ver.returncode == 0
        git_detail = git_ver.stdout.strip() if git_ok else (git_ver.stderr.strip() or "git not found")
    except OSError as exc:
        git_ok = False
        git_detail = str(exc)
    if not git_ok:
        overall_ok = False
    checks.append(
        {
            "name": "git_cli",
            "ok": git_ok,
            "detail": git_detail,
        }
    )

    # 3. Git repository & shallow-clone status
    root = resolve_repo_root(repo, require_git=False)
    in_git = run_git(root, ["rev-parse", "--is-inside-work-tree"], check=False).returncode == 0
    is_shallow = False
    if in_git:
        sh_proc = run_git(root, ["rev-parse", "--is-shallow-repository"], check=False)
        is_shallow = sh_proc.returncode == 0 and sh_proc.stdout.strip().lower() == "true"
        if is_shallow:
            warnings.append(
                "Repository is a shallow clone; git churn defaults to 0 and history-only trailers may be truncated."
            )
    else:
        warnings.append(f"{root} is not inside a git work tree.")
    checks.append(
        {
            "name": "git_repo",
            "ok": in_git,
            "detail": f"{root} (shallow={is_shallow})" if in_git else "not a git repo",
        }
    )

    # 4. State dir writability (walks up ancestors so nested uninitialized --state-dir paths work)
    resolved_state = resolve_state_dir(root, state_dir)
    probe = _nearest_existing_ancestor(resolved_state)
    writable = probe.exists() and os.access(probe, os.W_OK)
    if not writable:
        overall_ok = False
    checks.append(
        {
            "name": "state_dir_writable",
            "ok": writable,
            "detail": f"{resolved_state} (checked ancestor {probe})" if probe != resolved_state else str(resolved_state),
        }
    )

    # 5. .mallet/config.json syntax & field-type validation
    cfg_path = resolved_state / "config.json"
    parsed_cfg: dict[str, Any] = {}
    if cfg_path.is_file():
        cfg_errors: list[str] = []
        try:
            parsed = json.loads(cfg_path.read_text(encoding="utf-8"))
            if not isinstance(parsed, dict):
                cfg_errors.append("config.json must be a JSON object")
            else:
                parsed_cfg = parsed
                if "max_open_issues" in parsed:
                    v = parsed["max_open_issues"]
                    if isinstance(v, bool) or not isinstance(v, int) or v < 1:
                        cfg_errors.append("max_open_issues must be a positive integer")
                if "min_lens_version" in parsed:
                    v = parsed["min_lens_version"]
                    if isinstance(v, bool) or not isinstance(v, int) or v < 1:
                        cfg_errors.append("min_lens_version must be a positive integer")
                for list_key in ("lenses", "ignore_patterns", "ignore_globs", "priority_paths"):
                    if list_key in parsed:
                        val = parsed[list_key]
                        if not isinstance(val, list) or not all(isinstance(x, str) and x.strip() for x in val):
                            cfg_errors.append(f"{list_key} must be a list of non-empty strings")
        except json.JSONDecodeError as exc:
            cfg_errors.append(f"Invalid JSON in config.json: {exc}")
        cfg_ok = len(cfg_errors) == 0
        if not cfg_ok:
            overall_ok = False
        checks.append(
            {
                "name": "config_json",
                "ok": cfg_ok,
                "detail": str(cfg_path) if cfg_ok else "; ".join(cfg_errors),
            }
        )
    else:
        warnings.append(f"Config not found at {cfg_path}; run `mallet init` to scaffold defaults.")
        checks.append({"name": "config_json", "ok": True, "detail": "not initialized (using defaults)"})

    # 5b. Scan state directories for corrupt / unparseable JSON files
    corrupt_state_files: list[str] = []
    for sub in ("audits", "research", "experiments", "issues"):
        sub_dir = resolved_state / sub
        if not sub_dir.is_dir():
            continue
        for jf in sorted(sub_dir.rglob("*.json")):
            try:
                loaded = json.loads(jf.read_text(encoding="utf-8"))
                if not isinstance(loaded, dict):
                    corrupt_state_files.append(f"{jf.relative_to(resolved_state).as_posix()}: top-level must be JSON object")
            except (json.JSONDecodeError, OSError) as exc:
                corrupt_state_files.append(f"{jf.relative_to(resolved_state).as_posix()}: {exc}")
    if corrupt_state_files:
        overall_ok = False
    checks.append(
        {
            "name": "state_json_integrity",
            "ok": len(corrupt_state_files) == 0,
            "detail": (
                "all state JSON files valid"
                if not corrupt_state_files
                else f"{len(corrupt_state_files)} corrupt state file(s): {'; '.join(corrupt_state_files[:5])}"
            ),
        }
    )

    # 5c. Control Plane v2: ambition_policy validation
    amb_errors: list[str] = []
    for tier_key in ("default_ambition", "ambition"):
        if tier_key in parsed_cfg:
            val = parsed_cfg[tier_key]
            if not isinstance(val, str) or val.strip().lower() not in VALID_AMBITIONS:
                amb_errors.append(f"{tier_key} must be one of {VALID_AMBITIONS}")
    if "strategy" in parsed_cfg:
        val = parsed_cfg["strategy"]
        if not isinstance(val, str) or val.strip().lower() not in VALID_STRATEGIES:
            amb_errors.append(f"strategy must be one of {VALID_STRATEGIES}")
    if "ambition_policy" in parsed_cfg:
        ap = parsed_cfg["ambition_policy"]
        if not isinstance(ap, dict):
            amb_errors.append("ambition_policy must be a JSON object")
        else:
            if "tier" in ap and (not isinstance(ap["tier"], str) or ap["tier"].strip().lower() not in VALID_AMBITIONS):
                amb_errors.append(f"ambition_policy.tier must be one of {VALID_AMBITIONS}")
            if "strategy" in ap and (not isinstance(ap["strategy"], str) or ap["strategy"].strip().lower() not in VALID_STRATEGIES):
                amb_errors.append(f"ambition_policy.strategy must be one of {VALID_STRATEGIES}")
            if "min_impact_tier" in ap and (not isinstance(ap["min_impact_tier"], str) or ap["min_impact_tier"].strip().lower() not in VALID_IMPACT_TIERS):
                amb_errors.append(f"ambition_policy.min_impact_tier must be one of {VALID_IMPACT_TIERS}")
            if "min_blast_radius" in ap and (not isinstance(ap["min_blast_radius"], str) or ap["min_blast_radius"].strip().lower() not in VALID_BLAST_RADII):
                amb_errors.append(f"ambition_policy.min_blast_radius must be one of {VALID_BLAST_RADII}")
    path_policy_count = 0
    if "path_policies" in parsed_cfg:
        pp = parsed_cfg["path_policies"]
        if not isinstance(pp, dict):
            amb_errors.append("path_policies must be a JSON object mapping path patterns to policy dicts")
        else:
            path_policy_count = len(pp)
            for pat, ov in pp.items():
                if not isinstance(pat, str) or not pat.strip() or not isinstance(ov, dict):
                    amb_errors.append(f"path_policies[{pat!r}] must map a non-empty pattern to a JSON object")
                    continue
                if "tier" in ov and (not isinstance(ov["tier"], str) or ov["tier"].strip().lower() not in VALID_AMBITIONS):
                    amb_errors.append(f"path_policies[{pat!r}].tier must be one of {VALID_AMBITIONS}")
                if "strategy" in ov and (not isinstance(ov["strategy"], str) or ov["strategy"].strip().lower() not in VALID_STRATEGIES):
                    amb_errors.append(f"path_policies[{pat!r}].strategy must be one of {VALID_STRATEGIES}")
                if "min_impact_tier" in ov and (not isinstance(ov["min_impact_tier"], str) or ov["min_impact_tier"].strip().lower() not in VALID_IMPACT_TIERS):
                    amb_errors.append(f"path_policies[{pat!r}].min_impact_tier must be one of {VALID_IMPACT_TIERS}")
                if "min_blast_radius" in ov and (not isinstance(ov["min_blast_radius"], str) or ov["min_blast_radius"].strip().lower() not in VALID_BLAST_RADII):
                    amb_errors.append(f"path_policies[{pat!r}].min_blast_radius must be one of {VALID_BLAST_RADII}")

    if amb_errors:
        overall_ok = False
        checks.append(
            {
                "name": "ambition_policy",
                "ok": False,
                "detail": "; ".join(amb_errors),
            }
        )
    else:
        explained = explain_ambition_policy(parsed_cfg)
        eff = explained["effective_policy"]
        checks.append(
            {
                "name": "ambition_policy",
                "ok": True,
                "detail": (
                    f"tier={eff['tier']}, strategy={eff['strategy']}, "
                    f"min_impact={eff['min_impact_tier']}, path_policies={path_policy_count}"
                ),
            }
        )

    # 5d. Control Plane v2: contract_dependencies validation
    if "contract_dependencies" in parsed_cfg and parsed_cfg["contract_dependencies"] is not None:
        raw_deps = parsed_cfg["contract_dependencies"]
        dep_errors: list[str] = []
        if not isinstance(raw_deps, list):
            dep_errors.append("contract_dependencies must be a list of rule objects")
        else:
            for idx, rule in enumerate(raw_deps):
                if not isinstance(rule, dict):
                    dep_errors.append(f"contract_dependencies[{idx}] must be a JSON object")
                    continue
                if "name" in rule and (not isinstance(rule["name"], str) or not rule["name"].strip()):
                    dep_errors.append(f"contract_dependencies[{idx}].name must be a non-empty string")
                contracts = rule.get("contracts")
                if not isinstance(contracts, list) or not contracts or not all(isinstance(c, str) and c.strip() for c in contracts):
                    dep_errors.append(f"contract_dependencies[{idx}].contracts must be a non-empty list of strings")
                dependents = rule.get("dependents")
                if not isinstance(dependents, list) or not dependents or not all(isinstance(d, str) and d.strip() for d in dependents):
                    dep_errors.append(f"contract_dependencies[{idx}].dependents must be a non-empty list of strings")
                if "lenses" in rule and rule["lenses"] is not None:
                    rl = rule["lenses"]
                    if not isinstance(rl, list) or not all(isinstance(x, str) and x.strip() for x in rl):
                        dep_errors.append(f"contract_dependencies[{idx}].lenses must be a list of non-empty strings")
        dep_ok = len(dep_errors) == 0
        if not dep_ok:
            overall_ok = False
        checks.append(
            {
                "name": "contract_dependencies",
                "ok": dep_ok,
                "detail": (
                    f"{len(raw_deps)} contract dependency rule(s) valid"
                    if dep_ok
                    else "; ".join(dep_errors)
                ),
            }
        )
    else:
        checks.append(
            {
                "name": "contract_dependencies",
                "ok": True,
                "detail": "not configured",
            }
        )

    # 5e. Control Plane v2: CODEOWNERS discovery (informational; never fails when absent)
    try:
        co_path, co_rules = load_codeowners(root)
        if co_path is None:
            co_detail = "not configured"
        else:
            try:
                co_rel = co_path.resolve().relative_to(root.resolve()).as_posix()
            except ValueError:
                co_rel = str(co_path)
            co_detail = f"{co_rel} ({len(co_rules)} rule(s))"
        checks.append({"name": "codeowners", "ok": True, "detail": co_detail})
    except OSError as exc:
        warnings.append(f"Failed to read CODEOWNERS: {exc}")
        checks.append({"name": "codeowners", "ok": True, "detail": f"unreadable ({exc})"})

    # 6. Active verifier locks integrity check (with optional strict & required lock enforcement)
    lock_report = check_all_locks(
        repo=root,
        state_dir=resolved_state,
        required_locks=required_locks,
        strict=strict_locks,
    )
    active_locks = int(lock_report.get("checked_count", 0))
    missing_locks: list[str] = list(lock_report.get("missing_locks", []))
    broken_locks: list[str] = []
    for res in lock_report.get("results", []):
        if not res.get("ok", False):
            lf_name = Path(str(res.get("lockfile", "unknown"))).name
            reasons = ", ".join(
                str(v.get("reason") or v.get("error") or "violation")
                for v in res.get("violations", [])
            ) or "violation"
            broken_locks.append(f"{lf_name}: {reasons}")

    locks_ok = bool(lock_report.get("ok", False))
    if not locks_ok:
        overall_ok = False
        detail_parts: list[str] = []
        if missing_locks:
            detail_parts.append(f"missing required lock(s): {', '.join(missing_locks)}")
        if broken_locks:
            detail_parts.append(f"{len(broken_locks)}/{active_locks} lockfile(s) failed: {'; '.join(broken_locks)}")
        if not detail_parts:
            detail_parts.append(
                f"strict lock enforcement failed ({lock_report.get('reason', 'no_locks_found')}): 0 active lockfiles found"
            )
        locks_detail = "; ".join(detail_parts)
    else:
        if active_locks == 0:
            locks_detail = "0 active lockfile(s) (UNVERIFIED — pass --strict-locks --require-lock <id> to enforce)"
        else:
            locks_detail = f"{active_locks} active lockfile(s), all intact"

    checks.append(
        {
            "name": "active_locks",
            "ok": locks_ok,
            "detail": locks_detail,
        }
    )

    # 6b. Executable procedural playbooks integrity check
    playbooks_dir = resolved_state / "playbooks"
    pb_files = sorted(playbooks_dir.glob("*.json")) if playbooks_dir.is_dir() else []
    if not pb_files:
        checks.append(
            {
                "name": "playbooks",
                "ok": True,
                "detail": "0 playbook(s)",
            }
        )
    else:
        pb_errors: list[str] = []
        pb_active = 0
        pb_retired = 0
        for pf in pb_files:
            try:
                raw_pb = json.loads(pf.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                pb_errors.append(f"{pf.name}: invalid JSON ({exc})")
                continue
            if not isinstance(raw_pb, dict):
                pb_errors.append(f"{pf.name}: expected JSON object")
                continue
            missing_fields = [
                fld
                for fld in ("playbook_id", "command")
                if not isinstance(raw_pb.get(fld), str) or not str(raw_pb.get(fld)).strip()
            ]
            if missing_fields:
                missing_str = ", ".join(missing_fields)
                pb_errors.append(f"{pf.name}: missing required field(s): {missing_str}")
                continue
            if str(raw_pb.get("status", "active")).strip().lower() == "retired":
                pb_retired += 1
            else:
                pb_active += 1
        pb_ok = len(pb_errors) == 0
        if not pb_ok:
            overall_ok = False
        checks.append(
            {
                "name": "playbooks",
                "ok": pb_ok,
                "detail": (
                    f"{pb_active} active, {pb_retired} retired playbook(s)"
                    if pb_ok
                    else "; ".join(pb_errors)
                ),
            }
        )

    # 7. Optional toolchains (informational)
    toolchains = {tool: (shutil.which(tool) is not None) for tool in OPTIONAL_TOOLCHAINS}

    return {
        "ok": overall_ok,
        "repo": str(root),
        "state_dir": str(resolved_state),
        "shallow_clone": is_shallow,
        "active_locks": active_locks,
        "broken_locks": broken_locks,
        "missing_locks": missing_locks,
        "corrupt_state_files": corrupt_state_files,
        "checks": checks,
        "warnings": warnings,
        "toolchains": toolchains,
    }
