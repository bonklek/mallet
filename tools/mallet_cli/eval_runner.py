"""Executable eval suite runner (`mallet eval run`) with timeout, filtering, redaction, and JSONL recording."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import time
from pathlib import Path
from typing import Any, Optional

from .eval_registry import EVAL_CATEGORIES, EVAL_KINDS, list_eval_suites
from .git_audit import ensure_contained_path, validate_run_id
from .verifier_lock_check import check_lock
from .git_audit import resolve_repo_root, resolve_state_dir, state_lock, utc_now_iso
from .redact import redact_text

_TAIL_CHARS = 400


def _suite_lock_snapshot(root: Path, state: Path, lock_id: str) -> bytes:
    """Check the referenced lock using the existing verifier implementation."""
    lock_dir = state / "locks"
    lock_path = ensure_contained_path(lock_dir, lock_dir / f"{validate_run_id(lock_id)}.lock.json")
    snapshot = lock_path.read_bytes()
    if not check_lock(lock_path, repo=root)["ok"]:
        raise ValueError("verifier lock check failed")
    if lock_path.read_bytes() != snapshot:
        raise ValueError("verifier lock changed during check")
    return snapshot


def _sanitize_output(raw: str | bytes | None, root: Path) -> str:
    if raw is None:
        return ""
    text = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else str(raw)
    root_res = str(root.resolve())
    root_raw = str(root)
    home_str = str(Path.home())
    cleaned = text.replace(root_res, ".").replace(root_raw, ".").replace(home_str, "~").strip()
    # Redact before taking a tail so a truncated token cannot evade detection.
    cleaned, _ = redact_text(cleaned)
    if len(cleaned) > _TAIL_CHARS:
        return cleaned[-_TAIL_CHARS:]
    return cleaned


def _run_eval_command(
    cmd: str, *, timeout: int, capture_output: bool, **kwargs: Any
) -> subprocess.CompletedProcess:
    """Terminate the shell's POSIX process group when an eval times out."""
    if os.name != "posix":
        return subprocess.run(cmd, capture_output=capture_output, timeout=timeout, **kwargs)
    stream = subprocess.PIPE if capture_output else None
    with subprocess.Popen(
        cmd, stdout=stream, stderr=stream, start_new_session=True, **kwargs
    ) as proc:
        try:
            stdout, stderr = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            # Killing only the shell leaves its children able to mutate artifacts
            # after the suite has already been reported as timed out.
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
            raise
        return subprocess.CompletedProcess(cmd, proc.returncode, stdout, stderr)


def _append_run_record(resolved_state: Path, payload: dict[str, Any]) -> None:
    runs_path = resolved_state / "evals" / "runs.jsonl"
    with state_lock(resolved_state, "eval-runs"):
        runs_path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(payload, sort_keys=True) + "\n"
        with runs_path.open("a", encoding="utf-8") as fh:
            fh.write(line)
            fh.flush()
            os.fsync(fh.fileno())


def run_eval_suites(
    repo_root: Path | str | None = None,
    state_dir: Optional[Path] = None,
    *,
    suite_ids: Optional[list[str]] = None,
    run_all: bool = False,
    category: Optional[str] = None,
    kind: Optional[str] = None,
    timeout_sec: int = 120,
    record: bool = False,
) -> dict[str, Any]:
    """Execute selected registered eval suites, redact local paths, and optionally append to runs.jsonl."""
    if isinstance(timeout_sec, bool) or not isinstance(timeout_sec, int) or timeout_sec < 1:
        raise ValueError(f"timeout_sec must be an integer >= 1, got {timeout_sec!r}")

    clean_ids = [s.strip() for s in (suite_ids or []) if isinstance(s, str) and s.strip()]
    clean_cat = str(category or "").strip()
    clean_kind = str(kind or "").strip()
    if clean_cat and clean_cat not in EVAL_CATEGORIES:
        raise ValueError(f"Unsupported eval category {category!r}; expected one of {tuple(EVAL_CATEGORIES)}")
    if clean_kind and clean_kind not in EVAL_KINDS:
        raise ValueError(f"Unsupported eval kind {kind!r}; expected one of {tuple(EVAL_KINDS)}")
    if not clean_ids and not run_all and not clean_cat and not clean_kind:
        raise ValueError("Specify --all, --suite ID, --category, or --kind to select eval suites to run.")

    root = resolve_repo_root(Path(repo_root) if repo_root is not None else Path("."), require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)

    all_suites = list_eval_suites(repo=root, state_dir=resolved_state)["suites"]
    by_id = {str(s["eval_id"]): s for s in all_suites if isinstance(s, dict) and s.get("eval_id")}

    if clean_ids:
        unknown = [sid for sid in clean_ids if sid not in by_id]
        if unknown:
            raise ValueError(f"Unknown eval suite(s): {', '.join(unknown)}")
        selected = [by_id[sid] for sid in dict.fromkeys(clean_ids)]
    else:
        selected = list(all_suites)

    if clean_cat:
        selected = [s for s in selected if s.get("category") == clean_cat]
    if clean_kind:
        selected = [s for s in selected if s.get("kind") == clean_kind]

    if not selected:
        raise ValueError("No registered eval suites matched the selection.")

    results: list[dict[str, Any]] = []
    passed_count = 0
    failed_count = 0
    t_start = time.monotonic()

    for suite in selected:
        sid = str(suite["eval_id"])
        cmd = str(suite.get("command") or suite.get("cmd") or "").strip()
        s_start = time.monotonic()
        timed_out = False
        lock_id = str(suite.get("lock_id") or "").strip()
        lock_snapshot = None
        lock_failed = False
        if lock_id:
            try:
                lock_snapshot = _suite_lock_snapshot(root, resolved_state, lock_id)
            except Exception:
                lock_failed = True
        if lock_failed:
            rc = 2
            ok = False
            stdout_tail = ""
            stderr_tail = "Verifier lock failed before execution; suite was not run."
        elif not cmd:
            rc = 2
            ok = False
            stdout_tail = ""
            stderr_tail = "Suite has no executable command configured."
        else:
            try:
                proc = _run_eval_command(
                    cmd,
                    shell=True,
                    cwd=str(root),
                    capture_output=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=timeout_sec,
                )
                rc = int(proc.returncode)
                ok = rc == 0
                stdout_tail = _sanitize_output(proc.stdout, root)
                stderr_tail = _sanitize_output(proc.stderr, root)
            except subprocess.TimeoutExpired as exc:
                timed_out = True
                rc = 124
                ok = False
                stdout_tail = _sanitize_output(exc.stdout, root)
                stderr_tail = _sanitize_output(exc.stderr, root) or f"Timed out after {timeout_sec}s"

        if lock_snapshot is not None and cmd:
            try:
                if _suite_lock_snapshot(root, resolved_state, lock_id) != lock_snapshot:
                    raise ValueError("verifier lock changed during execution")
            except Exception:
                ok = False
                if rc == 0:
                    rc = 2
                stderr_tail = _sanitize_output(
                    stderr_tail + "\nVerifier lock failed after execution; suite result is invalid.", root
                )

        dur = round(time.monotonic() - s_start, 4)
        if ok:
            passed_count += 1
        else:
            failed_count += 1
        results.append(
            {
                "suite_id": sid,
                "category": str(suite.get("category") or ""),
                "kind": str(suite.get("kind") or ""),
                "passed": ok,
                "returncode": rc,
                "duration_sec": dur,
                "timed_out": timed_out,
                "stdout_tail": stdout_tail,
                "stderr_tail": stderr_tail,
            }
        )

    total = len(results)
    payload: dict[str, Any] = {
        "repo": ".",
        "recorded_at": utc_now_iso(),
        "passed": failed_count == 0 and total > 0,
        "total": total,
        "passed_count": passed_count,
        "failed_count": failed_count,
        "duration_sec": round(time.monotonic() - t_start, 4),
        "recorded": bool(record),
        "results": results,
    }
    if record:
        _append_run_record(resolved_state, payload)
    return payload


def render_eval_run_text(result: dict[str, Any]) -> str:
    """Render a compact human-readable report for `mallet eval run`."""
    st = "PASS" if result.get("passed") else "FAIL"
    lines = [
        f"Mallet Eval Run [{st}]: {result.get('passed_count', 0)}/{result.get('total', 0)} passed, "
        f"{result.get('failed_count', 0)} failed ({result.get('duration_sec', 0.0)}s)"
    ]
    for item in result.get("results") or []:
        mark = "OK" if item.get("passed") else ("TIMEOUT" if item.get("timed_out") else "FAIL")
        lines.append(
            f"  - [{mark}] {item.get('suite_id')} ({item.get('kind')} / {item.get('category')}) "
            f"rc={item.get('returncode')} ({item.get('duration_sec')}s)"
        )
    return "\n".join(lines)
