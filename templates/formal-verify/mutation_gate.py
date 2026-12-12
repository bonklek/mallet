#!/usr/bin/env python3
"""Mallet Stage 4 (Anti-Vacuity) Spec Mutation Gate Runner.

Proves that a formal verifier or invariant checker is NON-VACUOUS by:
  1. Running `--verifier-cmd` on the unmodified `--target` (must exit 0).
  2. Injecting a deliberate fault (`--search`/`--replace` or `--mutant-cmd`)
     inside a `try ... finally` block that ALWAYS restores the original bytes.
  3. Confirming `--verifier-cmd` FAILS (non-zero exit) on the mutant.
  4. Restoring `--target` and confirming `--verifier-cmd` returns to exit 0.

Usage:
  python3 mutation_gate.py \
    --target src/escrow.py \
    --search "self.released += self.escrow" \
    --replace "self.released += self.escrow + 1" \
    --verifier-cmd "python3 specs/check_invariants.py"

Exit codes:
  0 -> STAGE4_PASS (baseline passed, mutant killed, restore passed).
  1 -> Failure (baseline failed, mutation no-op, mutant survived / vacuous spec,
       or post-restore check failed).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _tail(text: str, max_chars: int = 400) -> str:
    text = text.strip()
    if len(text) <= max_chars:
        return text
    return text[-max_chars:]


def _run_shell(cmd: str, cwd: Path | None, timeout: int) -> tuple[int, str, str, bool]:
    try:
        proc = subprocess.run(
            cmd,
            shell=True,
            cwd=str(cwd) if cwd else None,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return proc.returncode, proc.stdout, proc.stderr, False
    except subprocess.TimeoutExpired as exc:
        return (
            124,
            (exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")),
            f"command timed out after {timeout}s",
            True,
        )


def run_mutation_gate(
    target: Path,
    verifier_cmd: str,
    *,
    search: str | None = None,
    replace: str | None = None,
    count: int = 1,
    mutant_cmd: str | None = None,
    syntax_check_cmd: str | None = None,
    expect_fail_regex: str | None = None,
    cwd: Path | None = None,
    timeout: int = 120,
) -> dict[str, Any]:
    errors: list[str] = []
    if not target.is_file():
        return {
            "ok": False,
            "verdict": "TARGET_NOT_FOUND",
            "target": str(target),
            "errors": [f"target file not found: {target}"],
        }

    compiled_fail_re: re.Pattern[str] | None = None
    if expect_fail_regex is not None:
        try:
            compiled_fail_re = re.compile(expect_fail_regex)
        except re.error as exc:
            return {
                "ok": False,
                "verdict": "INVALID_ARGS",
                "target": str(target),
                "errors": [f"invalid --expect-fail-regex: {exc}"],
            }

    original_bytes = target.read_bytes()
    original_mode = target.stat().st_mode
    original_sha = _sha256(original_bytes)

    # 1. Baseline verification (must PASS)
    base_rc, base_out, base_err, base_timed_out = _run_shell(verifier_cmd, cwd=cwd, timeout=timeout)
    if base_rc != 0 or base_timed_out:
        return {
            "ok": False,
            "verdict": "BASELINE_FAILED",
            "target": str(target),
            "baseline_exit_code": base_rc,
            "baseline_stdout_tail": _tail(base_out),
            "baseline_stderr_tail": _tail(base_err),
            "mutant_killed": False,
            "restored_cleanly": True,
            "errors": [f"baseline verifier failed with exit code {base_rc}"],
        }

    # 2 & 3. Inject fault, optional syntax check, and run verifier (always restore in finally)
    mut_rc: int | None = None
    mut_out = ""
    mut_err = ""
    mut_timed_out = False
    syntax_failed = False
    syntax_rc: int | None = None
    syntax_err = ""
    mutation_applied = False
    restored_cleanly = False

    try:
        if mutant_cmd is not None:
            m_rc, m_out, m_err, m_to = _run_shell(mutant_cmd, cwd=cwd, timeout=timeout)
            if m_rc != 0 or m_to:
                errors.append(f"mutant command failed with exit code {m_rc}: {_tail(m_err or m_out)}")
            else:
                if not target.is_file():
                    errors.append("mutant command deleted or replaced target file (no valid mutated file)")
                else:
                    try:
                        mutated_bytes = target.read_bytes()
                    except OSError as exc:
                        errors.append(f"failed to read mutated target file: {exc}")
                    else:
                        if _sha256(mutated_bytes) == original_sha:
                            errors.append("mutant command produced no byte change in target (no-op mutation)")
                        else:
                            mutation_applied = True
        else:
            assert search is not None and replace is not None
            try:
                text = original_bytes.decode("utf-8")
            except UnicodeDecodeError as exc:
                errors.append(f"target file is not valid UTF-8 for --search/--replace: {exc}")
            else:
                if search not in text:
                    errors.append("search pattern not found in target file (no-op mutation)")
                else:
                    mutated_text = text.replace(search, replace, count)
                    if mutated_text == text:
                        errors.append("search/replace produced no change in target file (no-op mutation)")
                    else:
                        target.write_text(mutated_text, encoding="utf-8")
                        mutation_applied = True

        if mutation_applied and syntax_check_cmd is not None:
            s_rc, s_out, s_err, s_to = _run_shell(syntax_check_cmd, cwd=cwd, timeout=timeout)
            syntax_rc = s_rc
            if s_rc != 0 or s_to:
                syntax_failed = True
                syntax_err = _tail(s_err or s_out)
                errors.append(
                    f"mutated target failed --syntax-check-cmd (exit {s_rc}): {syntax_err}"
                )

        if mutation_applied and not syntax_failed:
            mut_rc, mut_out, mut_err, mut_timed_out = _run_shell(verifier_cmd, cwd=cwd, timeout=timeout)
    finally:
        target.write_bytes(original_bytes)
        try:
            target.chmod(original_mode)
        except OSError:
            pass
        restored_cleanly = _sha256(target.read_bytes()) == original_sha

    if not restored_cleanly:
        errors.append("failed to restore original target file bytes")

    if not mutation_applied:
        return {
            "ok": False,
            "verdict": "MUTATION_NOOP",
            "target": str(target),
            "baseline_exit_code": base_rc,
            "mutant_exit_code": mut_rc,
            "mutant_killed": False,
            "restored_cleanly": restored_cleanly,
            "errors": errors,
        }

    if syntax_failed:
        return {
            "ok": False,
            "verdict": "MUTANT_INVALID_SYNTAX",
            "target": str(target),
            "baseline_exit_code": base_rc,
            "syntax_check_exit_code": syntax_rc,
            "syntax_check_stderr_tail": syntax_err,
            "mutant_exit_code": None,
            "mutant_killed": False,
            "restored_cleanly": restored_cleanly,
            "errors": errors,
        }

    # Reject timeouts (explicit TimeoutExpired OR exit 124) — NEVER treat as STAGE4_PASS
    if mut_timed_out or mut_rc == 124:
        errors.append(f"mutant verifier timed out (exit {mut_rc}); timeouts do not prove invariant sensitivity")
        return {
            "ok": False,
            "verdict": "MUTANT_TIMEOUT",
            "target": str(target),
            "baseline_exit_code": base_rc,
            "mutant_exit_code": mut_rc,
            "mutant_timed_out": True,
            "mutant_killed": False,
            "restored_cleanly": restored_cleanly,
            "mutant_stdout_tail": _tail(mut_out),
            "mutant_stderr_tail": _tail(mut_err),
            "errors": errors,
        }

    mutant_killed = (mut_rc is not None and mut_rc != 0)
    unexpected_error = False
    if not mutant_killed:
        errors.append("VACUOUS SPEC: verifier still exited 0 on mutated target")
    elif compiled_fail_re is not None:
        combined = f"{mut_out}\n{mut_err}"
        if not compiled_fail_re.search(combined):
            mutant_killed = False
            unexpected_error = True
            errors.append(
                f"mutant failure output did not match --expect-fail-regex {expect_fail_regex!r}"
            )

    # 4. Post-restore verification (must PASS)
    post_rc, post_out, post_err, post_timed_out = _run_shell(verifier_cmd, cwd=cwd, timeout=timeout)
    if post_rc != 0 or post_timed_out:
        errors.append(f"post-restore verifier failed with exit code {post_rc}")

    ok = len(errors) == 0 and mutant_killed and restored_cleanly and post_rc == 0
    if ok:
        verdict = "STAGE4_PASS"
    elif unexpected_error:
        verdict = "MUTANT_UNEXPECTED_ERROR"
    elif not mutant_killed:
        verdict = "VACUOUS_SPEC_MUTANT_SURVIVED"
    else:
        verdict = "POST_RESTORE_FAILED"

    return {
        "ok": ok,
        "verdict": verdict,
        "target": str(target),
        "baseline_exit_code": base_rc,
        "mutant_exit_code": mut_rc,
        "post_restore_exit_code": post_rc,
        "mutant_killed": mutant_killed,
        "restored_cleanly": restored_cleanly,
        "mutant_stdout_tail": _tail(mut_out),
        "mutant_stderr_tail": _tail(mut_err),
        "errors": errors,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Stage 4 Anti-Vacuity Spec Mutation Gate runner."
    )
    parser.add_argument("--target", required=True, help="Target file to mutate and restore.")
    parser.add_argument(
        "--verifier-cmd",
        required=True,
        help="Shell command for the verifier (must exit 0 on clean, non-zero on mutant).",
    )
    parser.add_argument("--search", help="Exact substring to replace in --target.")
    parser.add_argument("--replace", help="Replacement substring for --search.")
    parser.add_argument(
        "--count",
        type=int,
        default=1,
        help="Max replacements for --search/--replace (default: 1).",
    )
    parser.add_argument(
        "--mutant-cmd",
        help="Alternative shell command that mutates --target in place (mutually exclusive with --search/--replace).",
    )
    parser.add_argument(
        "--syntax-check-cmd",
        help="Optional command run after injecting the mutation and before --verifier-cmd (fails with MUTANT_INVALID_SYNTAX if non-zero).",
    )
    parser.add_argument(
        "--expect-fail-regex",
        help="Optional regex that must match mutant verifier stdout/stderr to confirm an actual invariant violation (fails with MUTANT_UNEXPECTED_ERROR if unmatched).",
    )
    parser.add_argument("--cwd", help="Optional working directory for verifier/mutant commands.")
    parser.add_argument(
        "--timeout",
        type=int,
        default=120,
        help="Per-command timeout in seconds (default: 120).",
    )
    args = parser.parse_args()

    using_sr = args.search is not None or args.replace is not None
    if using_sr and args.mutant_cmd is not None:
        print(
            json.dumps({"ok": False, "verdict": "INVALID_ARGS", "errors": ["use either --search/--replace or --mutant-cmd, not both"]}, indent=2)
        )
        return 1
    if not using_sr and args.mutant_cmd is None:
        print(
            json.dumps({"ok": False, "verdict": "INVALID_ARGS", "errors": ["must specify --search/--replace or --mutant-cmd"]}, indent=2)
        )
        return 1
    if using_sr and (args.search is None or args.replace is None):
        print(
            json.dumps({"ok": False, "verdict": "INVALID_ARGS", "errors": ["both --search and --replace are required together"]}, indent=2)
        )
        return 1

    report = run_mutation_gate(
        Path(args.target),
        args.verifier_cmd,
        search=args.search,
        replace=args.replace,
        count=args.count,
        mutant_cmd=args.mutant_cmd,
        syntax_check_cmd=args.syntax_check_cmd,
        expect_fail_regex=args.expect_fail_regex,
        cwd=Path(args.cwd) if args.cwd else None,
        timeout=args.timeout,
    )
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
