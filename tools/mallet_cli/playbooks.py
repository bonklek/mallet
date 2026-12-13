"""Executable procedural playbooks, GSE anti-bloat pruning, and zero-dep oracle factory (`mallet playbook`)."""

from __future__ import annotations

import datetime as dt
import fnmatch
import json
import math
import os
import re
import shlex
import subprocess
import time
from pathlib import Path
from typing import Any

from . import MALLET_VERSION
from .git_audit import (
    atomic_write_json,
    atomic_write_text,
    ensure_contained_path,
    resolve_repo_root,
    resolve_state_dir,
    state_lock,
    utc_now_iso,
)
from .issue_parser import _parse_iso_utc

VALID_PLAYBOOK_STATUSES: tuple[str, ...] = ("active", "retired")
_PLAYBOOK_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,63}$")


def _validate_playbook_id(playbook_id: str) -> str:
    if not isinstance(playbook_id, str) or not playbook_id.strip():
        raise ValueError("playbook_id must be a non-empty string.")
    clean = playbook_id.strip()
    if ".." in clean or "/" in clean or "\\" in clean or "\x00" in clean or not _PLAYBOOK_ID_RE.match(clean):
        raise ValueError(
            f"Invalid playbook_id {playbook_id!r}: must match ^[a-z0-9][a-z0-9_-]{{1,63}}$."
        )
    return clean


def _playbooks_dir(resolved_state: Path) -> Path:
    return resolved_state / "playbooks"


def _playbook_path(resolved_state: Path, playbook_id: str) -> Path:
    clean_id = _validate_playbook_id(playbook_id)
    pdir = _playbooks_dir(resolved_state)
    return ensure_contained_path(pdir, pdir / f"{clean_id}.json")


def _matches_applies_to(rel_path: str, patterns: list[str]) -> bool:
    norm = rel_path.strip().replace("\\", "/").lstrip("./")
    if not norm:
        return False
    for raw_pat in patterns:
        pat = raw_pat.strip().replace("\\", "/").lstrip("./")
        if not pat:
            continue
        if fnmatch.fnmatch(norm, pat):
            return True
        if pat.endswith("/**"):
            prefix = pat[:-3].rstrip("/")
            if norm == prefix or norm.startswith(prefix + "/"):
                return True
        if pat.startswith("**/") and fnmatch.fnmatch(norm, pat[3:]):
            return True
    return False


def _load_playbook_doc(path: Path, clean_id: str) -> dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(f"Playbook not found: {clean_id}")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, OSError) as exc:
        raise ValueError(f"Corrupted playbook '{clean_id}': {exc}") from exc
    if not isinstance(raw, dict):
        raise ValueError(f"Corrupted playbook '{clean_id}': expected JSON object.")
    return raw


def add_playbook(
    repo: Path | None = None,
    *,
    playbook_id: str,
    title: str,
    command: str,
    applies_to: list[str] | None = None,
    composes: list[str] | None = None,
    description: str = "",
    self_test_cmd: str | None = None,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    """Register a new active executable playbook under <state_dir>/playbooks/<playbook_id>.json."""
    clean_id = _validate_playbook_id(playbook_id)
    if not isinstance(title, str) or not title.strip():
        raise ValueError("Playbook title must be a non-empty string.")
    if not isinstance(command, str) or not command.strip():
        raise ValueError("Playbook command must be a non-empty string.")
    if not isinstance(description, str):
        raise ValueError("Playbook description must be a string.")
    if self_test_cmd is not None and not isinstance(self_test_cmd, str):
        raise ValueError("Playbook self_test_cmd must be a string or None.")

    if applies_to is not None and not isinstance(applies_to, list):
        raise ValueError("applies_to must be a list of glob strings or None.")
    clean_applies = list(
        dict.fromkeys(p.strip() for p in (applies_to or []) if isinstance(p, str) and p.strip())
    )

    if composes is not None and not isinstance(composes, list):
        raise ValueError("composes must be a list of playbook IDs or None.")
    clean_composes: list[str] = []
    for dep in composes or []:
        dep_id = _validate_playbook_id(dep)
        if dep_id == clean_id:
            raise ValueError(f"Playbook '{clean_id}' cannot compose itself.")
        if dep_id not in clean_composes:
            clean_composes.append(dep_id)

    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    path = _playbook_path(resolved_state, clean_id)

    with state_lock(resolved_state, "playbooks"):
        if path.is_file():
            raise ValueError(f"Playbook already exists for playbook_id '{clean_id}': {path}")
        now = utc_now_iso()
        doc: dict[str, Any] = {
            "version": MALLET_VERSION,
            "playbook_id": clean_id,
            "title": title.strip(),
            "description": description.strip(),
            "command": command.strip(),
            "self_test_cmd": self_test_cmd.strip() if (self_test_cmd and self_test_cmd.strip()) else None,
            "applies_to": clean_applies,
            "composes": clean_composes,
            "status": "active",
            "stats": {
                "uses": 0,
                "passes": 0,
                "failures": 0,
                "last_used_at": None,
            },
            "created_at": now,
            "updated_at": now,
        }
        atomic_write_json(path, doc)

    return doc


def list_playbooks(
    repo: Path | None = None,
    *,
    status: str | None = None,
    path: str | None = None,
    state_dir: Path | None = None,
) -> list[dict[str, Any]]:
    """List playbooks filtered by optional status and/or fnmatch path against applies_to."""
    if status is not None and status not in VALID_PLAYBOOK_STATUSES:
        raise ValueError(f"status must be one of {VALID_PLAYBOOK_STATUSES}, got {status!r}")
    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    pdir = _playbooks_dir(resolved_state)
    if not pdir.is_dir():
        return []

    results: list[dict[str, Any]] = []
    for item_path in sorted(pdir.glob("*.json")):
        try:
            doc = json.loads(item_path.read_text(encoding="utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError, OSError):
            continue
        if not isinstance(doc, dict) or not isinstance(doc.get("playbook_id"), str):
            continue
        if status is not None and doc.get("status", "active") != status:
            continue
        if path is not None:
            applies = doc.get("applies_to") or []
            if not isinstance(applies, list) or not _matches_applies_to(path, applies):
                continue
        results.append(doc)
    return results


def _exec_shell_cmd(command: str, cwd: Path, timeout: int) -> tuple[bool, int, float, str, str]:
    t0 = time.monotonic()
    try:
        proc = subprocess.run(
            command,
            shell=True,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        dur = round(time.monotonic() - t0, 4)
        return proc.returncode == 0, proc.returncode, dur, proc.stdout, proc.stderr
    except subprocess.TimeoutExpired as exc:
        dur = round(time.monotonic() - t0, 4)
        out = exc.stdout if isinstance(exc.stdout, str) else ""
        err = (exc.stderr if isinstance(exc.stderr, str) else "") + f"\nTimed out after {timeout}s."
        return False, 124, dur, out, err.strip()


def run_playbook(
    repo: Path | None = None,
    *,
    playbook_id: str,
    timeout: int = 120,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    """Execute a playbook's command in repo and atomically update its uses/passes/failures stats."""
    clean_id = _validate_playbook_id(playbook_id)
    if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout < 1:
        raise ValueError(f"timeout must be an integer >= 1, got {timeout!r}")

    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    path = _playbook_path(resolved_state, clean_id)
    doc = _load_playbook_doc(path, clean_id)

    ok, rc, dur, stdout, stderr = _exec_shell_cmd(str(doc["command"]), root, timeout)

    with state_lock(resolved_state, "playbooks"):
        latest = _load_playbook_doc(path, clean_id)
        stats = latest.setdefault("stats", {"uses": 0, "passes": 0, "failures": 0, "last_used_at": None})
        stats["uses"] = int(stats.get("uses", 0)) + 1
        if ok:
            stats["passes"] = int(stats.get("passes", 0)) + 1
        else:
            stats["failures"] = int(stats.get("failures", 0)) + 1
        now = utc_now_iso()
        stats["last_used_at"] = now
        latest["updated_at"] = now
        atomic_write_json(path, latest)
        updated_stats = dict(stats)

    return {
        "playbook_id": clean_id,
        "ok": ok,
        "returncode": rc,
        "duration_sec": dur,
        "stdout": stdout,
        "stderr": stderr,
        "stats": updated_stats,
    }


def _resolve_execution_order(
    target_ids: list[str],
    by_id: dict[str, dict[str, Any]],
) -> tuple[list[str], list[dict[str, Any]]]:
    order: list[str] = []
    seen: set[str] = set()
    visiting: list[str] = []
    errors: list[dict[str, Any]] = []

    def _visit(pid: str) -> None:
        if pid in seen:
            return
        if pid in visiting:
            cycle_start = visiting.index(pid)
            cycle_chain = " -> ".join([*visiting[cycle_start:], pid])
            errors.append(
                {
                    "playbook_id": pid,
                    "ok": False,
                    "returncode": -1,
                    "duration_sec": 0.0,
                    "error": f"PLAYBOOK_CYCLE: cyclic composes dependency detected ({cycle_chain})",
                }
            )
            return
        if pid not in by_id:
            errors.append(
                {
                    "playbook_id": pid,
                    "ok": False,
                    "returncode": -1,
                    "duration_sec": 0.0,
                    "error": f"MISSING_COMPOSED_PLAYBOOK: '{pid}' not found",
                }
            )
            return
        visiting.append(pid)
        for dep in by_id[pid].get("composes") or []:
            if isinstance(dep, str) and dep:
                _visit(dep)
        visiting.pop()
        seen.add(pid)
        order.append(pid)

    for pid in target_ids:
        _visit(pid)
    return order, errors


def verify_playbooks(
    repo: Path | None = None,
    *,
    playbook_id: str | None = None,
    timeout: int = 120,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    """Verify one or all active playbooks (resolving composes[] with cycle detection)."""
    if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout < 1:
        raise ValueError(f"timeout must be an integer >= 1, got {timeout!r}")

    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)

    all_pbs = list_playbooks(root, state_dir=resolved_state)
    by_id = {pb["playbook_id"]: pb for pb in all_pbs}

    if playbook_id is not None:
        clean_id = _validate_playbook_id(playbook_id)
        if clean_id not in by_id:
            raise FileNotFoundError(f"Playbook not found: {clean_id}")
        target_ids = [clean_id]
    else:
        target_ids = [pb["playbook_id"] for pb in all_pbs if pb.get("status", "active") == "active"]

    exec_order, graph_errors = _resolve_execution_order(target_ids, by_id)
    results: list[dict[str, Any]] = list(graph_errors)

    for pid in exec_order:
        pb = by_id[pid]
        cmd = str(pb.get("self_test_cmd") or pb["command"])
        ok, rc, dur, stdout, stderr = _exec_shell_cmd(cmd, root, timeout)
        results.append(
            {
                "playbook_id": pid,
                "ok": ok,
                "returncode": rc,
                "duration_sec": dur,
                "stdout": stdout,
                "stderr": stderr,
            }
        )

    passed = sum(1 for r in results if r["ok"])
    failed = len(results) - passed
    return {
        "ok": failed == 0,
        "total": len(results),
        "passed": passed,
        "failed": failed,
        "results": results,
    }


def prune_playbooks(
    repo: Path | None = None,
    *,
    max_failure_rate: float = 0.5,
    min_uses_for_rate: int = 3,
    stale_days: int = 90,
    dry_run: bool = True,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    """GSE anti-bloat pruning: flag/retire high-failure-rate, duplicate, or stale unused playbooks."""
    if (
        isinstance(max_failure_rate, bool)
        or not isinstance(max_failure_rate, (int, float))
        or not math.isfinite(max_failure_rate)
        or max_failure_rate < 0.0
        or max_failure_rate > 1.0
    ):
        raise ValueError(f"max_failure_rate must be in [0.0, 1.0], got {max_failure_rate!r}")
    if isinstance(min_uses_for_rate, bool) or not isinstance(min_uses_for_rate, int) or min_uses_for_rate < 1:
        raise ValueError(f"min_uses_for_rate must be an integer >= 1, got {min_uses_for_rate!r}")
    if isinstance(stale_days, bool) or not isinstance(stale_days, int) or stale_days < 0:
        raise ValueError(f"stale_days must be an integer >= 0, got {stale_days!r}")
    if not isinstance(dry_run, bool):
        raise ValueError(f"dry_run must be a boolean, got {dry_run!r}")

    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    active = list_playbooks(root, status="active", state_dir=resolved_state)

    now_dt = dt.datetime.now(dt.timezone.utc)
    seen_sigs: dict[tuple[str, tuple[str, ...]], str] = {}
    flagged: list[dict[str, Any]] = []

    for pb in active:
        pid = pb["playbook_id"]
        stats = pb.get("stats") or {}
        uses = int(stats.get("uses", 0))
        failures = int(stats.get("failures", 0))
        reasons: list[str] = []

        if uses >= min_uses_for_rate and (failures / uses) >= max_failure_rate:
            reasons.append(f"high_failure_rate ({failures}/{uses} = {round(failures / uses, 2)})")

        sig = (str(pb.get("command", "")).strip(), tuple(sorted(pb.get("applies_to") or [])))
        if sig in seen_sigs:
            reasons.append(f"duplicate_of:{seen_sigs[sig]}")
        else:
            seen_sigs[sig] = pid

        ref_ts_str = stats.get("last_used_at") or pb.get("created_at")
        ref_dt = _parse_iso_utc(ref_ts_str) if isinstance(ref_ts_str, str) else None
        if ref_dt is not None and stale_days > 0:
            age_days = (now_dt - ref_dt).total_seconds() / 86400.0
            if age_days >= stale_days:
                reasons.append(f"stale ({int(age_days)}d >= {stale_days}d)")

        if reasons:
            flagged.append({"playbook_id": pid, "reasons": reasons})

    if not dry_run and flagged:
        flagged_ids = {item["playbook_id"] for item in flagged}
        with state_lock(resolved_state, "playbooks"):
            now_iso = utc_now_iso()
            for pid in sorted(flagged_ids):
                p = _playbook_path(resolved_state, pid)
                if not p.is_file():
                    continue
                doc = _load_playbook_doc(p, pid)
                doc["status"] = "retired"
                doc["updated_at"] = now_iso
                atomic_write_json(p, doc)

    return {
        "dry_run": dry_run,
        "pruned_count": len(flagged),
        "pruned": flagged,
        "active_remaining": len(active) - (len(flagged) if not dry_run else 0),
    }


def _render_oracle_script(oracle_id: str, title: str, pattern: str, applies_to: list[str], message: str) -> str:
    cfg_json = json.dumps(
        {
            "oracle_id": oracle_id,
            "title": title,
            "pattern": pattern,
            "applies_to": applies_to,
            "message": message or f"Forbidden pattern matched ({oracle_id})",
        },
        indent=2,
    )
    return (
        "#!/usr/bin/env python3\n"
        f'"""Auto-scaffolded zero-dependency Mallet oracle: {oracle_id}."""\n\n'
        "from __future__ import annotations\n\n"
        "import argparse\n"
        "import fnmatch\n"
        "import json\n"
        "import re\n"
        "import sys\n"
        "from pathlib import Path\n\n"
        f"CONFIG = {cfg_json}\n"
        'SKIP_DIRS = frozenset({".git", ".mallet", "__pycache__", "node_modules", ".venv", "venv"})\n\n\n'
        "def _matches(rel: str, patterns: list[str]) -> bool:\n"
        "    for pat in patterns:\n"
        "        if fnmatch.fnmatch(rel, pat):\n"
        "            return True\n"
        '        if pat.startswith("**/") and fnmatch.fnmatch(rel, pat[3:]):\n'
        "            return True\n"
        "    return False\n\n\n"
        "def main() -> int:\n"
        "    ap = argparse.ArgumentParser(description=CONFIG['title'])\n"
        '    ap.add_argument("--repo", type=Path, default=Path("."))\n'
        '    ap.add_argument("--json", dest="as_json", action="store_true")\n'
        "    args = ap.parse_args()\n"
        "    root = args.repo.resolve()\n"
        "    rx = re.compile(CONFIG['pattern'])\n"
        "    findings = []\n"
        '    for path in sorted(root.rglob("*")):\n'
        "        if not path.is_file():\n"
        "            continue\n"
        "        parts = path.relative_to(root).parts\n"
        "        if any(p in SKIP_DIRS for p in parts):\n"
        "            continue\n"
        "        rel = path.relative_to(root).as_posix()\n"
        "        if not _matches(rel, CONFIG['applies_to']):\n"
        "            continue\n"
        "        try:\n"
        '            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()\n'
        "        except OSError:\n"
        "            continue\n"
        "        for idx, line in enumerate(lines, 1):\n"
        "            if rx.search(line):\n"
        '                findings.append({"path": rel, "line": idx, "message": CONFIG["message"]})\n'
        "    if args.as_json:\n"
        '        print(json.dumps({"oracle_id": CONFIG["oracle_id"], "ok": not findings, "findings": findings}, indent=2))\n'
        "    elif findings:\n"
        "        for item in findings:\n"
        '            print(f"{item[\'path\']}:{item[\'line\']}: {item[\'message\']}")\n'
        "    return 1 if findings else 0\n\n\n"
        'if __name__ == "__main__":\n'
        "    raise SystemExit(main())\n"
    )


def scaffold_oracle(
    repo: Path | None = None,
    *,
    oracle_id: str,
    title: str,
    pattern: str,
    applies_to: list[str],
    message: str = "",
    state_dir: Path | None = None,
) -> dict[str, Any]:
    """Generate a zero-dep Python regex oracle under <state_dir>/playbooks/oracles/ and register it."""
    clean_id = _validate_playbook_id(oracle_id)
    if not isinstance(title, str) or not title.strip():
        raise ValueError("Oracle title must be a non-empty string.")
    if not isinstance(pattern, str) or not pattern:
        raise ValueError("Oracle pattern must be a non-empty regex string.")
    try:
        re.compile(pattern)
    except re.error as exc:
        raise ValueError(f"Invalid regex pattern {pattern!r}: {exc}") from exc
    if not isinstance(applies_to, list) or not applies_to or not all(isinstance(p, str) and p.strip() for p in applies_to):
        raise ValueError("applies_to must be a non-empty list of glob patterns.")

    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    oracles_dir = _playbooks_dir(resolved_state) / "oracles"
    oracle_path = ensure_contained_path(oracles_dir, oracles_dir / f"{clean_id}.py")

    script_text = _render_oracle_script(clean_id, title.strip(), pattern, applies_to, message.strip())
    with state_lock(resolved_state, "playbooks"):
        atomic_write_text(oracle_path, script_text)
        try:
            os.chmod(oracle_path, 0o755)
        except OSError:
            pass

    cmd = f"python3 {shlex.quote(str(oracle_path))} --repo ."
    pb = add_playbook(
        root,
        playbook_id=clean_id,
        title=title.strip(),
        command=cmd,
        applies_to=applies_to,
        description=message.strip() or f"Scaffolded regex oracle: {title.strip()}",
        state_dir=resolved_state,
    )
    return {
        "oracle_id": clean_id,
        "oracle_path": str(oracle_path),
        "playbook": pb,
    }
