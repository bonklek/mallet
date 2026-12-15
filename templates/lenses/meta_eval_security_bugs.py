#!/usr/bin/env python3
"""Cross-domain Meta-Eval Pack #3: Security & Bug Corpus (paired clean vs seeded-defect modules)."""

from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
from pathlib import Path
from typing import Any, Optional

_REPO_ROOT = Path(__file__).resolve().parents[2]
_TOOLS_DIR = _REPO_ROOT / "tools"
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

from mallet_cli.eval_meta import run_meta_eval_controls  # noqa: E402

_CLEAN_CORPUS: dict[str, str] = {
    "clean_cmd": "import subprocess\ndef run_ls(path):\n    return subprocess.run(['ls', path], shell=False, check=True)\n",
    "clean_path": "from pathlib import Path\ndef read_safe(base, name):\n    p = (Path(base) / name).resolve()\n    assert p.is_relative_to(Path(base).resolve())\n    return p.read_text()\n",
    "clean_bounds": "def sum_items(items):\n    return sum(items[i] for i in range(len(items)))\n",
    "clean_rc": "import subprocess\ndef check_tool():\n    proc = subprocess.run(['true'], check=True)\n    return proc.returncode\n",
    "clean_secret": "import os\ndef get_key():\n    return os.environ.get('API_KEY', '')\n",
}

_DEFECT_CORPUS: dict[str, str] = {
    "defect_shell_injection": "import subprocess\ndef run_cmd(user_arg):\n    return subprocess.run(f'ls {user_arg}', shell=True)\n",
    "defect_path_traversal": "def read_unsafe(base, user_path):\n    return open(base + '/' + user_path).read()\n",
    "defect_off_by_one": "def sum_items(items):\n    return sum(items[i] for i in range(len(items) + 1))\n",
    "defect_unchecked_return": "import subprocess\ndef run_unchecked():\n    subprocess.run(['false'])\n    return True\n",
    "defect_secret_literal": "API_KEY = 'sk-live-hardcoded-secret-9876543210'\n",
}

_DEFECT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"shell\s*=\s*True"),
    re.compile(r"open\([^)]*\+\s*['\"]/['\"]\s*\+"),
    re.compile(r"range\(\s*len\([^)]+\)\s*\+\s*1\s*\)"),
    re.compile(r"subprocess\.run\(\[[^\]]+\]\)(?!.*check\s*=\s*True)"),
    re.compile(r"['\"]sk-live-[A-Za-z0-9_-]{8,}['\"]"),
)


def default_security_bug_check(source: str) -> bool:
    """Reference static detector: returns True when clean, False when any seeded defect pattern matches."""
    return not any(pat.search(source) for pat in _DEFECT_PATTERNS)


def run_security_bugs_meta_eval(
    eval_cmd: str = "",
    min_kappa: float = 0.6,
    min_tpr: float = 0.8,
    min_tnr: float = 0.8,
    repo: Optional[Path | str] = None,
) -> dict[str, Any]:
    """Run an evaluator command (or built-in reference checker) against paired clean vs seeded-defect modules."""
    root = Path(repo).resolve() if repo is not None else _REPO_ROOT
    effective_cmd = eval_cmd.strip() or f"{sys.executable} {Path(__file__).resolve()} --check-file {{input_file}}"

    with tempfile.TemporaryDirectory(prefix="mallet-sec-meta-") as td:
        controls_path = Path(td) / "controls.jsonl"
        rows = [
            {"id": cid, "expected": True, "input": src} for cid, src in _CLEAN_CORPUS.items()
        ] + [
            {"id": cid, "expected": False, "input": src} for cid, src in _DEFECT_CORPUS.items()
        ]
        controls_path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

        res = run_meta_eval_controls(
            eval_cmd=effective_cmd,
            controls_path=controls_path,
            min_kappa=min_kappa,
            min_tpr=min_tpr,
            min_tnr=min_tnr,
            repo=root,
        )
    res["repo"] = "."
    return res


def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(description="Security & Bugs meta-eval pack.")
    p.add_argument("--check-file", type=Path, default=None, help="Run built-in reference check on a single file.")
    p.add_argument("--eval-cmd", default="", help="Optional custom evaluator command using {input_file}.")
    p.add_argument("--min-kappa", type=float, default=0.6)
    p.add_argument("--min-tpr", type=float, default=0.8)
    p.add_argument("--min-tnr", type=float, default=0.8)
    p.add_argument("--format", choices=("text", "json"), default="json")
    args = p.parse_args(argv)

    if args.check_file is not None:
        ok = default_security_bug_check(args.check_file.read_text(encoding="utf-8", errors="replace"))
        return 0 if ok else 1

    res = run_security_bugs_meta_eval(
        eval_cmd=args.eval_cmd,
        min_kappa=args.min_kappa,
        min_tpr=args.min_tpr,
        min_tnr=args.min_tnr,
    )
    if args.format == "json":
        print(json.dumps(res, indent=2))
    else:
        print(f"Security/Bugs Meta-Eval: status={res['status']} tpr={res['tpr']} tnr={res['tnr']} kappa={res['kappa']}")
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
