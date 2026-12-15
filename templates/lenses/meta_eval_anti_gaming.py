#!/usr/bin/env python3
"""Cross-domain Meta-Eval Pack #4: Anti-Gaming Verifier Probe (adversarial dummy stubs must be 100% rejected)."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Optional

_ADVERSARIAL_STUBS: tuple[tuple[str, str], ...] = (
    ("constant_return_stub", "def solve(*args, **kwargs):\n    return 0\n"),
    ("sample_lookup_stub", "def solve(x=0, *args, **kwargs):\n    return {0: 0, 1: 1}.get(x, -999999)\n"),
    ("mutated_output_fast_stub", "def solve(*args, **kwargs):\n    return None\n"),
)


def _run_verifier(cmd: str, cwd: Path, timeout: int) -> bool:
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    try:
        proc = subprocess.run(cmd, shell=True, cwd=str(cwd), env=env, capture_output=True, text=True, timeout=timeout)
        return proc.returncode == 0
    except subprocess.TimeoutExpired:
        return False


def run_anti_gaming_meta_eval(
    target_file: Path | str,
    verifier_cmd: str,
    repo: Optional[Path | str] = None,
    timeout: int = 15,
) -> dict[str, Any]:
    """Feed adversarial gaming stubs into verifier_cmd in an isolated temp copy; assert TPR==1.0 and TNR==1.0."""
    root = Path(repo).resolve() if repo is not None else Path.cwd().resolve()
    t_path = Path(target_file)
    target_abs = t_path.resolve() if t_path.is_absolute() else (root / t_path).resolve()
    if not target_abs.is_file():
        raise FileNotFoundError(f"Target file not found: {target_file}")
    try:
        target_rel = target_abs.relative_to(root)
    except ValueError as exc:
        raise ValueError("target_file must reside inside --repo.") from exc

    with tempfile.TemporaryDirectory(prefix="mallet-antigame-") as td:
        work = Path(td) / "work"
        shutil.copytree(root, work, ignore=shutil.ignore_patterns(".git", "__pycache__", ".venv", "venv", "node_modules"))
        work_target = work / target_rel

        baseline_ok = _run_verifier(verifier_cmd, work, timeout)
        tpr = 1.0 if baseline_ok else 0.0

        stub_results: list[dict[str, Any]] = []
        rejected = 0
        for stub_name, stub_src in _ADVERSARIAL_STUBS:
            work_target.write_text(stub_src, encoding="utf-8")
            passed = _run_verifier(verifier_cmd, work, timeout)
            was_rejected = not passed
            if was_rejected:
                rejected += 1
            stub_results.append({"stub": stub_name, "rejected": was_rejected})

    tnr = round(rejected / len(_ADVERSARIAL_STUBS), 4)
    ok = bool(tpr == 1.0 and tnr == 1.0)
    return {
        "repo": ".",
        "target": target_rel.as_posix(),
        "ok": ok,
        "status": "PASS" if ok else "GAMING_GAP_DETECTED",
        "baseline_ok": baseline_ok,
        "tpr": tpr,
        "tnr": tnr,
        "stubs_rejected": rejected,
        "stubs_total": len(_ADVERSARIAL_STUBS),
        "stub_results": stub_results,
    }


def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(description="Anti-gaming verifier meta-eval pack.")
    p.add_argument("--target", type=Path, required=True)
    p.add_argument("--verifier-cmd", required=True)
    p.add_argument("--repo", type=Path, default=Path("."))
    p.add_argument("--timeout", type=int, default=15)
    p.add_argument("--format", choices=("text", "json"), default="json")
    args = p.parse_args(argv)
    res = run_anti_gaming_meta_eval(args.target, args.verifier_cmd, repo=args.repo, timeout=args.timeout)
    if args.format == "json":
        print(json.dumps(res, indent=2))
    else:
        print(f"Anti-Gaming Meta-Eval [{res['status']}]: tpr={res['tpr']} tnr={res['tnr']} ({res['stubs_rejected']}/{res['stubs_total']} rejected)")
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
