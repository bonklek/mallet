#!/usr/bin/env python3
"""Cross-platform (macOS/Linux/Windows) zero-dependency Ralph outer-loop runner for Mallet.

Runs preflight `mallet doctor`, then bounded fresh-context iterations:
  mallet next --format json -> render prompt -> agent command -> verify-lock check -> mallet status
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


SCRIPT_DIR = Path(__file__).resolve().parent
MALLET_ROOT = SCRIPT_DIR.parent.parent
DEFAULT_PROMPT_TEMPLATE = MALLET_ROOT / "integrations" / "prompts" / "iteration-prompt.md"


def resolve_mallet_cmd(explicit_bin: str | None) -> list[str]:
    """Resolve the mallet CLI invocation (explicit path -> PATH -> bundled tools/mallet.py)."""
    if explicit_bin:
        p = Path(explicit_bin)
        if not p.is_file():
            raise SystemExit(f"[mallet-loop] --mallet-bin not found: {p}")
        return [sys.executable, str(p)]

    env_bin = os.environ.get("MALLET_BIN", "").strip()
    if env_bin:
        p = Path(env_bin)
        if p.is_file():
            return [sys.executable, str(p)]

    on_path = shutil.which("mallet")
    if on_path:
        return [on_path]

    bundled = MALLET_ROOT / "tools" / "mallet.py"
    if bundled.is_file():
        return [sys.executable, str(bundled)]

    raise SystemExit(
        "[mallet-loop] mallet CLI not found (install mallet, or pass --mallet-bin /path/to/tools/mallet.py)."
    )


def render_prompt(
    template_path: Path,
    next_payload: dict,
    raw_next_json: str,
    *,
    target_repo: Path,
    state_root: Path,
    state_args_str: str,
    iter_num: int,
    max_iterations: int,
    worker_id: str,
) -> str:
    targets = next_payload.get("targets") or []
    targets_md = "\n".join(f"- `{t}`" for t in targets) if targets else "- (none)"

    replacements = {
        "{{MALLET_ROOT}}": str(MALLET_ROOT),
        "{{TARGET_REPO}}": str(target_repo),
        "{{STATE_DIR}}": str(state_root),
        "{{STATE_ARGS}}": state_args_str,
        "{{LENS}}": str(next_payload.get("lens", "")),
        "{{MODE}}": str(next_payload.get("mode", "")),
        "{{ACTION}}": str(next_payload.get("action", "stop")),
        "{{REASON}}": str(next_payload.get("reason", "")),
        "{{TARGETS}}": targets_md,
        "{{RECOMMENDED_COMMAND}}": str(next_payload.get("recommended_command", "")),
        "{{NEXT_JSON}}": raw_next_json.strip(),
        "{{ITERATION}}": str(iter_num),
        "{{MAX_ITERATIONS}}": str(max_iterations),
        "{{WORKER_ID}}": worker_id,
    }

    text = template_path.read_text(encoding="utf-8")
    for key, val in replacements.items():
        text = text.replace(key, val)
    return text


def verify_all_locks(
    mallet_cmd: list[str],
    target_repo: Path,
    state_root: Path,
    state_args: list[str],
) -> None:
    locks_dir = state_root / "locks"
    if not locks_dir.is_dir():
        print(f"[mallet-loop] No locks directory at {locks_dir} (skipping verify-lock check).")
        return

    lockfiles = sorted(locks_dir.glob("*.lock.json"))
    if not lockfiles:
        print(f"[mallet-loop] No lockfiles under {locks_dir} (skipping verify-lock check).")
        return

    for lockfile in lockfiles:
        print(f"[mallet-loop] Verifying lock: {lockfile}")
        cmd = [
            *mallet_cmd,
            "verify-lock",
            "check",
            str(lockfile),
            "--repo",
            str(target_repo),
            *state_args,
        ]
        res = subprocess.run(cmd)
        if res.returncode != 0:
            raise SystemExit(res.returncode)


def build_agent_command(agent_cmd_str: str, prompt_file: Path) -> tuple[list[str], bool]:
    """Parse --agent-cmd. If `{prompt_file}` is present, substitute it; otherwise pipe prompt on stdin."""
    use_stdin = "{prompt_file}" not in agent_cmd_str
    parts = shlex.split(agent_cmd_str, posix=(os.name != "nt"))
    resolved = [part.replace("{prompt_file}", str(prompt_file)) for part in parts]
    return resolved, use_stdin


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Cross-platform Python 3 Ralph outer-loop runner for Mallet "
            "(macOS, Linux, and Windows — no bash required)."
        )
    )
    parser.add_argument(
        "--repo",
        default=os.environ.get("TARGET_REPO", os.getcwd()),
        help="Target repository path (default: cwd or $TARGET_REPO).",
    )
    parser.add_argument(
        "--lens",
        default=os.environ.get("LENS", "").strip() or os.environ.get("MALLET_LENS", "").strip() or None,
        help="Mallet audit lens (default: strategy default when --strategy is set, else bug-audit).",
    )
    parser.add_argument(
        "--lenses",
        default=os.environ.get("LENSES", ""),
        help="Comma-separated lens rotation queue (forwarded to mallet next --lenses).",
    )
    parser.add_argument(
        "--mode",
        choices=("hybrid", "pr", "issue-only"),
        default=os.environ.get("MODE", "hybrid"),
        help="Routing mode: hybrid | pr | issue-only (default: hybrid).",
    )
    parser.add_argument(
        "--min-lens-version",
        type=int,
        default=None,
        help="Minimum lens_version required (forwarded to mallet next).",
    )
    parser.add_argument(
        "--ambition",
        choices=("conservative", "standard", "high", "moonshot"),
        default=os.environ.get("MALLET_AMBITION", "").strip() or None,
        help="Routing ambition tier: conservative | standard | high | moonshot (default: $MALLET_AMBITION).",
    )
    parser.add_argument(
        "--strategy",
        choices=("balanced", "speed", "hardening", "modernize", "cost"),
        default=os.environ.get("MALLET_STRATEGY", "").strip() or None,
        help="Orthogonal strategy profile: balanced | speed | hardening | modernize | cost (default: $MALLET_STRATEGY).",
    )
    parser.add_argument(
        "--path",
        dest="paths",
        action="append",
        default=[],
        help="Restrict scope to a subtree prefix or glob (repeatable).",
    )
    parser.add_argument(
        "--owner",
        dest="owners",
        action="append",
        default=[],
        help="CODEOWNERS handle (e.g. @org/team) to scope files (repeatable; default: $MALLET_OWNER).",
    )
    parser.add_argument(
        "--state-dir",
        default=os.environ.get("MALLET_STATE_DIR", ""),
        help="External mallet state directory for Zero-Pollution mode (default: $MALLET_STATE_DIR).",
    )
    parser.add_argument(
        "--forge-json",
        default=os.environ.get("FORGE_JSON", ""),
        help="JSON snapshot of live forge issues (forwarded to mallet next).",
    )
    parser.add_argument(
        "--prs-json",
        default=os.environ.get("PRS_JSON", ""),
        help="JSON snapshot of live open PRs (forwarded to mallet next).",
    )
    parser.add_argument(
        "--max-iterations",
        type=int,
        default=int(os.environ.get("MAX_ITERATIONS", "10")),
        help="Maximum fresh-context iterations (default: 10).",
    )
    parser.add_argument(
        "--max-consecutive-failures",
        type=int,
        default=int(os.environ.get("MAX_CONSECUTIVE_FAILURES", "3")),
        help="Abort after N consecutive transient agent failures (default: 3).",
    )
    parser.add_argument(
        "--worker-id",
        default=os.environ.get("WORKER_ID", "ralph-generic"),
        help="Worker label injected into prompt (default: ralph-generic).",
    )
    parser.add_argument(
        "--prompt-template",
        default=os.environ.get("PROMPT_TEMPLATE", str(DEFAULT_PROMPT_TEMPLATE)),
        help="Prompt template path (default: integrations/prompts/iteration-prompt.md).",
    )
    parser.add_argument(
        "--agent-cmd",
        default=os.environ.get("AGENT_CMD", ""),
        help=(
            "Agent CLI command to run per iteration (e.g. 'claude -p' or 'my-agent --prompt {prompt_file}'). "
            "If '{prompt_file}' is omitted, the rendered prompt is piped via stdin."
        ),
    )
    parser.add_argument(
        "--mallet-bin",
        default=os.environ.get("MALLET_BIN", ""),
        help="Explicit path to tools/mallet.py.",
    )
    parser.add_argument(
        "--fast-verify",
        action="store_true",
        help="Run 'mallet verify --changed' as a fast shift-left inner-loop check after each iteration.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run mallet doctor + next + render prompt + check locks without invoking --agent-cmd.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if args.max_iterations < 1:
        print(f"[mallet-loop] --max-iterations must be >= 1 (got: {args.max_iterations}).", file=sys.stderr)
        return 2
    if args.max_consecutive_failures < 1:
        print(
            f"[mallet-loop] --max-consecutive-failures must be >= 1 (got: {args.max_consecutive_failures}).",
            file=sys.stderr,
        )
        return 2
    if args.min_lens_version is not None and args.min_lens_version < 1:
        print(
            f"[mallet-loop] --min-lens-version must be >= 1 (got: {args.min_lens_version}).",
            file=sys.stderr,
        )
        return 2

    template_path = Path(args.prompt_template)
    if not template_path.is_file():
        print(f"[mallet-loop] Prompt template not found: {template_path}", file=sys.stderr)
        return 1

    if not args.dry_run and not args.agent_cmd.strip():
        print(
            "[mallet-loop] --agent-cmd is required for live runs (or pass --dry-run to smoke-test).",
            file=sys.stderr,
        )
        return 2

    mallet_cmd = resolve_mallet_cmd(args.mallet_bin or None)
    target_repo = Path(args.repo).resolve()

    state_args: list[str] = []
    state_args_str = ""
    state_root = target_repo / ".mallet"
    if args.state_dir:
        state_args = ["--state-dir", args.state_dir]
        state_args_str = f"--state-dir {args.state_dir}"
        state_root = Path(args.state_dir)

    owners = list(args.owners)
    if not owners:
        env_owner = os.environ.get("MALLET_OWNER", "").strip()
        if env_owner:
            owners = [o.strip() for o in env_owner.split(",") if o.strip()]

    next_extra_args: list[str] = []
    if args.lenses:
        next_extra_args.extend(["--lenses", args.lenses])
    elif args.lens:
        next_extra_args.extend(["--lens", args.lens])
    elif not args.strategy:
        next_extra_args.extend(["--lens", "bug-audit"])
    if args.min_lens_version is not None:
        next_extra_args.extend(["--min-lens-version", str(args.min_lens_version)])
    if args.ambition:
        next_extra_args.extend(["--ambition", args.ambition])
    if args.strategy:
        next_extra_args.extend(["--strategy", args.strategy])
    for p in args.paths:
        next_extra_args.extend(["--path", p])
    for owner in owners:
        next_extra_args.extend(["--owner", owner])
    if args.forge_json:
        next_extra_args.extend(["--forge-json", args.forge_json])
    if args.prs_json:
        next_extra_args.extend(["--prs-json", args.prs_json])

    # Preflight environment & repository readiness check
    print(f"=== [mallet-loop] Preflight: mallet doctor (repo={target_repo}) ===")
    doctor_res = subprocess.run([*mallet_cmd, "doctor", "--repo", str(target_repo), *state_args])
    if doctor_res.returncode != 0:
        print(f"[mallet-loop] mallet doctor failed with exit code {doctor_res.returncode}.", file=sys.stderr)
        return doctor_res.returncode

    active_lens_label = (
        args.lenses
        or args.lens
        or (f"strategy:{args.strategy}" if args.strategy else "bug-audit")
    )
    consecutive_failures = 0

    with tempfile.TemporaryDirectory(prefix="mallet-loop-") as tmp_dir_str:
        tmp_dir = Path(tmp_dir_str)
        for iter_num in range(1, args.max_iterations + 1):
            print(
                f"=== [mallet-loop] Iteration {iter_num} / {args.max_iterations} "
                f"(lens={active_lens_label}, mode={args.mode}, worker={args.worker_id}) ==="
            )

            next_cmd = [
                *mallet_cmd,
                "next",
                "--mode",
                args.mode,
                "--repo",
                str(target_repo),
                *state_args,
                *next_extra_args,
                "--format",
                "json",
            ]
            next_proc = subprocess.run(next_cmd, capture_output=True, text=True)
            if next_proc.returncode != 0:
                if next_proc.stderr:
                    print(next_proc.stderr, file=sys.stderr, end="")
                print(f"[mallet-loop] mallet next failed with exit code {next_proc.returncode}.", file=sys.stderr)
                return next_proc.returncode

            raw_next_json = next_proc.stdout
            payload = json.loads(raw_next_json)
            action = str(payload.get("action", "stop"))
            selected_lens = str(payload.get("lens", active_lens_label))
            reason = str(payload.get("reason", ""))
            print(f"[mallet-loop] mallet next -> action={action}, lens={selected_lens} ({reason})")

            if action in ("stop", "done"):
                print("[mallet-loop] Stop condition reached. Exiting cleanly.")
                break

            if action == "issue_cap_reached":
                print(f"[mallet-loop] Open issue cap reached in mode={args.mode}. Halting work-generation cleanly.")
                break

            prompt_file = tmp_dir / f"prompt-{iter_num}.md"
            rendered = render_prompt(
                template_path,
                payload,
                raw_next_json,
                target_repo=target_repo,
                state_root=state_root,
                state_args_str=state_args_str,
                iter_num=iter_num,
                max_iterations=args.max_iterations,
                worker_id=args.worker_id,
            )
            prompt_file.write_text(rendered, encoding="utf-8")

            if args.dry_run:
                print("[mallet-loop] --dry-run enabled; skipping live agent invocation.")
                print(
                    "[mallet-loop] Control Plane v2 settings: "
                    f"ambition={args.ambition or 'default'}, "
                    f"strategy={args.strategy or 'default'}, "
                    f"owners={','.join(owners) if owners else 'all'}"
                )
                if args.agent_cmd.strip():
                    agent_argv, use_stdin = build_agent_command(args.agent_cmd, prompt_file)
                    stdin_note = f" < {prompt_file}" if use_stdin else ""
                    print(f"[mallet-loop] Would execute in {target_repo}: {' '.join(agent_argv)}{stdin_note}")
                else:
                    print(f"[mallet-loop] Rendered prompt saved to {prompt_file} (no --agent-cmd provided).")
                print("[mallet-loop] Rendered prompt preview (first 30 lines):")
                for line in rendered.splitlines()[:30]:
                    print(line)
                verify_all_locks(mallet_cmd, target_repo, state_root, state_args)
                if args.fast_verify:
                    fv_cmd = [*mallet_cmd, "verify", "--changed", "--repo", str(target_repo), *state_args]
                    print(f"[mallet-loop] --fast-verify enabled; would run: {' '.join(fv_cmd)}")
                subprocess.run([*mallet_cmd, "status", "--repo", str(target_repo), *state_args], check=True)
                print("[mallet-loop] Dry-run complete.")
                break

            agent_argv, use_stdin = build_agent_command(args.agent_cmd, prompt_file)
            print(f"[mallet-loop] Dispatching fresh-context agent iteration: {' '.join(agent_argv)}")
            if use_stdin:
                with prompt_file.open("rb") as fh:
                    agent_proc = subprocess.run(agent_argv, cwd=str(target_repo), stdin=fh)
            else:
                agent_proc = subprocess.run(agent_argv, cwd=str(target_repo))

            if agent_proc.returncode != 0:
                consecutive_failures += 1
                print(
                    f"[mallet-loop] Agent exited with code {agent_proc.returncode} "
                    f"(consecutive failures: {consecutive_failures} / {args.max_consecutive_failures}).",
                    file=sys.stderr,
                )
                verify_all_locks(mallet_cmd, target_repo, state_root, state_args)
                if consecutive_failures >= args.max_consecutive_failures:
                    print(
                        f"[mallet-loop] Reached --max-consecutive-failures={args.max_consecutive_failures}. Aborting.",
                        file=sys.stderr,
                    )
                    return agent_proc.returncode
                continue

            consecutive_failures = 0

            # Fail-closed verifier lock check after every iteration
            verify_all_locks(mallet_cmd, target_repo, state_root, state_args)

            # Optional fast shift-left inner-loop verification on changed files
            if args.fast_verify:
                print("[mallet-loop] Running fast shift-left verification (mallet verify --changed)...")
                fv_res = subprocess.run(
                    [*mallet_cmd, "verify", "--changed", "--repo", str(target_repo), *state_args]
                )
                if fv_res.returncode != 0:
                    print(
                        f"[mallet-loop] mallet verify --changed failed with exit code {fv_res.returncode}.",
                        file=sys.stderr,
                    )
                    return fv_res.returncode

            # Cross-lens health snapshot
            subprocess.run([*mallet_cmd, "status", "--repo", str(target_repo), *state_args], check=True)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
