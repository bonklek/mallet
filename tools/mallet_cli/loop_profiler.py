"""Inner-loop verification latency profiler and graph-impact changed-file verifier (`mallet loop`, `mallet verify`)."""

from __future__ import annotations

import concurrent.futures
import fnmatch
import math
import os
import shlex
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from .autocritique import _is_test_file
from .git_audit import (
    is_ignored,
    load_ignore_patterns,
    resolve_repo_root,
    resolve_state_dir,
    run_git,
)
from .playbooks import _exec_shell_cmd, _matches_applies_to, list_playbooks, run_playbook
from .repo_graph import _base_stem, _load_or_build_graph, _norm_rel, compute_graph_impact
from .verifier_guard import check_all_locks


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = min(len(sorted_vals) - 1, max(0, math.ceil((pct / 100.0) * len(sorted_vals)) - 1))
    return sorted_vals[idx]


def _auto_detect_commands(root: Path, resolved_state: Path) -> list[str]:
    cmds: list[str] = []
    for pb in list_playbooks(root, status="active", state_dir=resolved_state):
        cmd = str(pb.get("command", "")).strip()
        if cmd and cmd not in cmds:
            cmds.append(cmd)
    locks_dir = resolved_state / "locks"
    if locks_dir.is_dir() and any(locks_dir.glob("*.lock.json")):
        mallet_py = Path(__file__).resolve().parent.parent / "mallet.py"
        if mallet_py.is_file():
            cmds.append(
                f"{shlex.quote(sys.executable)} {shlex.quote(str(mallet_py))} verify-lock check-all "
                f"--repo {shlex.quote(str(root))} --state-dir {shlex.quote(str(resolved_state))}"
            )
    return cmds


def profile_loop(
    repo: Path | None = None,
    *,
    commands: list[str] | None = None,
    runs: int = 3,
    timeout: int = 120,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    """Profile verification commands over N runs to compute p50/p95 latency and bottleneck share."""
    if isinstance(runs, bool) or not isinstance(runs, int) or runs < 1:
        raise ValueError(f"runs must be an integer >= 1, got {runs!r}")
    if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout < 1:
        raise ValueError(f"timeout must be an integer >= 1, got {timeout!r}")

    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)

    if commands is None:
        target_cmds = _auto_detect_commands(root, resolved_state)
    else:
        if not isinstance(commands, list) or not all(isinstance(c, str) and c.strip() for c in commands):
            raise ValueError("commands must be a list of non-empty command strings or None.")
        target_cmds = [c.strip() for c in commands]

    results: list[dict[str, Any]] = []
    for cmd in target_cmds:
        durations: list[float] = []
        ok_count = 0
        last_rc = 0
        for _ in range(runs):
            ok, rc, dur, _out, _err = _exec_shell_cmd(cmd, root, timeout)
            durations.append(dur)
            last_rc = rc
            if ok:
                ok_count += 1
        ordered = sorted(durations)
        results.append(
            {
                "command": cmd,
                "runs": runs,
                "p50_sec": round(statistics.median(ordered), 4),
                "p95_sec": round(_percentile(ordered, 95.0), 4),
                "min_sec": round(ordered[0], 4),
                "max_sec": round(ordered[-1], 4),
                "ok_rate": round(ok_count / runs, 4),
                "last_returncode": last_rc,
            }
        )

    total_p50_sec = round(sum(r["p50_sec"] for r in results), 4)
    if results:
        slowest = max(results, key=lambda r: (r["p50_sec"], r["p95_sec"]))
        bottleneck_command: str | None = slowest["command"]
        bottleneck_share_pct = round((slowest["p50_sec"] / total_p50_sec) * 100.0, 2) if total_p50_sec > 0 else 0.0
    else:
        bottleneck_command = None
        bottleneck_share_pct = 0.0

    return {
        "repo": str(root),
        "state_dir": str(resolved_state),
        "runs": runs,
        "timeout": timeout,
        "command_count": len(results),
        "total_p50_sec": total_p50_sec,
        "bottleneck_command": bottleneck_command,
        "bottleneck_share_pct": bottleneck_share_pct,
        "commands": results,
    }


def _detect_changed_files(root: Path, base_ref: str, ignore_patterns: list[str]) -> list[str]:
    changed: list[str] = []
    seen: set[str] = set()

    def _add(raw: str) -> None:
        rel = _norm_rel(raw)
        if rel and rel not in seen and not is_ignored(rel, ignore_patterns):
            seen.add(rel)
            changed.append(rel)

    diff_proc = run_git(root, ["diff", "--name-only", base_ref], check=False)
    if diff_proc.returncode == 0:
        for line in diff_proc.stdout.splitlines():
            _add(line)

    untracked_proc = run_git(root, ["ls-files", "--others", "--exclude-standard"], check=False)
    if untracked_proc.returncode == 0:
        for line in untracked_proc.stdout.splitlines():
            _add(line)

    return sorted(changed)


def _matches_changed_glob(rel_path: str, patterns: list[str]) -> bool:
    if _matches_applies_to(rel_path, patterns):
        return True
    norm = _norm_rel(rel_path)
    for raw_pat in patterns:
        pat = _norm_rel(raw_pat)
        if "/**/" in pat and fnmatch.fnmatch(norm, pat.replace("/**/", "/")):
            return True
    return False


def _run_unittest_targets(root: Path, selected_tests: list[str], timeout: int) -> dict[str, Any]:
    t0 = time.monotonic()

    def _run_one(test_file: str) -> tuple[str, int, str, str]:
        env = dict(os.environ)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        try:
            proc = subprocess.run(
                [sys.executable, "-m", "unittest", test_file],
                cwd=str(root),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                env=env,
            )
            return test_file, proc.returncode, proc.stdout, proc.stderr
        except subprocess.TimeoutExpired:
            return test_file, 124, "", f"Timed out after {timeout}s."

    if len(selected_tests) == 1:
        outcomes = [_run_one(selected_tests[0])]
    else:
        max_workers = min(len(selected_tests), max(1, os.cpu_count() or 4))
        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
            outcomes = list(pool.map(_run_one, selected_tests))

    dur = round(time.monotonic() - t0, 4)
    failed = [o for o in outcomes if o[1] != 0]
    rc = failed[0][1] if failed else 0
    stdout_joined = "\n".join(o[2] for o in outcomes if o[2])[-2000:]
    stderr_joined = "\n".join(o[3] for o in outcomes if o[3])[-2000:]
    return {
        "name": "unittest",
        "ok": len(failed) == 0,
        "returncode": rc,
        "tests": selected_tests,
        "duration_sec": dur,
        "stdout": stdout_joined,
        "stderr": stderr_joined,
    }
def _select_unittest_files(
    root: Path,
    changed_files: list[str],
    impacted_tests: list[str],
    nodes: dict[str, dict[str, Any]],
    max_tests: int | None = 6,
) -> list[str]:
    changed_stems = {_base_stem(f) for f in changed_files if _base_stem(f)}
    direct_importers: set[str] = set()
    for f in changed_files:
        for imp in nodes.get(f, {}).get("imported_by", []):
            direct_importers.add(imp)

    seen: set[str] = set()
    scored: list[tuple[int, str]] = []
    candidates = [*impacted_tests, *[f for f in changed_files if _is_test_file(f)]]
    for rel in candidates:
        norm = _norm_rel(rel)
        if not norm.endswith(".py") or norm in seen or not (root / norm).is_file():
            continue
        seen.add(norm)
        stem = _base_stem(norm)
        if stem in changed_stems or any(s in Path(norm).stem.lower() for s in changed_stems if len(s) >= 4):
            rank = 0
        elif norm in direct_importers:
            rank = 1
        else:
            rank = 2
        scored.append((rank, norm))

    scored.sort(key=lambda pair: (pair[0], pair[1]))
    chosen = scored[:max_tests] if (max_tests is not None and max_tests > 0) else scored
    return sorted(path for _rank, path in chosen)


def verify_changed(
    repo: Path | None = None,
    *,
    files: list[str] | None = None,
    base_ref: str = "HEAD",
    max_depth: int = 3,
    run_playbooks: bool = True,
    check_locks: bool = True,
    dry_run: bool = False,
    timeout: int = 120,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    """Run fast shift-left verification (locks + matching playbooks + graph-impacted unittest files)."""
    if isinstance(max_depth, bool) or not isinstance(max_depth, int) or max_depth < 1:
        raise ValueError(f"max_depth must be an integer >= 1, got {max_depth!r}")
    if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout < 1:
        raise ValueError(f"timeout must be an integer >= 1, got {timeout!r}")
    if not isinstance(base_ref, str) or not base_ref.strip() or base_ref.strip().startswith("-"):
        raise ValueError(f"Invalid base_ref: {base_ref!r}")
    for flag_name, flag_val in (
        ("run_playbooks", run_playbooks),
        ("check_locks", check_locks),
        ("dry_run", dry_run),
    ):
        if not isinstance(flag_val, bool):
            raise ValueError(f"{flag_name} must be a boolean, got {flag_val!r}")

    t_start = time.monotonic()
    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    ignore_patterns = load_ignore_patterns(root, state_dir=resolved_state)

    if files is not None:
        if not isinstance(files, list) or not all(isinstance(f, str) and f.strip() for f in files):
            raise ValueError("files must be a list of non-empty path strings or None.")
        changed_files = list(dict.fromkeys(_norm_rel(f) for f in files))
    else:
        changed_files = _detect_changed_files(root, base_ref.strip(), ignore_patterns)

    impacted_tests: list[str] = []
    nodes: dict[str, dict[str, Any]] = {}
    if changed_files:
        impact = compute_graph_impact(
            root, files=changed_files, max_depth=max_depth, state_dir=resolved_state
        )
        impacted_tests = list(impact.get("impacted_tests", []))
        nodes = _load_or_build_graph(root, resolved_state).get("nodes", {})

    selected_tests = _select_unittest_files(root, changed_files, impacted_tests, nodes)

    selected_playbooks: list[str] = []
    if run_playbooks and changed_files:
        for pb in list_playbooks(root, status="active", state_dir=resolved_state):
            applies = pb.get("applies_to") or []
            if isinstance(applies, list) and applies:
                if any(_matches_changed_glob(f, applies) for f in changed_files):
                    selected_playbooks.append(pb["playbook_id"])
    selected_playbooks.sort()

    locks_dir = resolved_state / "locks"
    has_locks = locks_dir.is_dir() and any(locks_dir.glob("*.lock.json"))

    steps: list[dict[str, Any]] = []
    locks_checked = False

    if not dry_run:
        # 1. Verifier locks
        if check_locks and has_locks:
            t0 = time.monotonic()
            lock_res = check_all_locks(repo=root, state_dir=resolved_state)
            locks_checked = True
            steps.append(
                {
                    "name": "verify_locks",
                    "ok": bool(lock_res.get("ok")),
                    "duration_sec": round(time.monotonic() - t0, 4),
                    "reason": lock_res.get("reason"),
                    "checked_count": lock_res.get("checked_count", 0),
                }
            )

        # 2. Matching playbooks
        for pid in selected_playbooks:
            pb_res = run_playbook(root, playbook_id=pid, timeout=timeout, state_dir=resolved_state)
            steps.append(
                {
                    "name": f"playbook:{pid}",
                    "ok": bool(pb_res["ok"]),
                    "returncode": pb_res["returncode"],
                    "duration_sec": pb_res["duration_sec"],
                }
            )

        # 3. Targeted unittest execution (parallelized when >1 test file selected)
        if selected_tests:
            steps.append(_run_unittest_targets(root, selected_tests, timeout))

    overall_ok = True if dry_run else all(step["ok"] for step in steps)
    return {
        "ok": overall_ok,
        "changed_files": changed_files,
        "selected_tests": selected_tests,
        "selected_playbooks": selected_playbooks,
        "locks_checked": locks_checked,
        "steps": steps,
        "duration_sec": round(time.monotonic() - t_start, 4),
        "dry_run": dry_run,
    }
