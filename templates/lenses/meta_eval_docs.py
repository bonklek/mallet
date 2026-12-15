#!/usr/bin/env python3
"""Cross-domain Meta-Eval Pack #2: Docs & Prose Oracles (positive/negative controls + blinded doc pairing)."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any, Optional

_REPO_ROOT = Path(__file__).resolve().parents[2]
_TOOLS_DIR = _REPO_ROOT / "tools"
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

from mallet_cli.eval_blind import create_blind_pack, lint_blind_pack  # noqa: E402
from mallet_cli.eval_meta import run_meta_eval_controls  # noqa: E402

_PROSE_ORACLE = _REPO_ROOT / "templates" / "lenses" / "prose_audit_oracle.py"
_VISUAL_ORACLE = _REPO_ROOT / "templates" / "lenses" / "readme_visual_oracle.py"

_POSITIVE_DOCS: tuple[str, ...] = (
    "# Fast Guide\n\nRun the CLI to verify builds.\n\n```mermaid\nflowchart LR\n  A[Edit] --> B[Verify]\n```\n\n## Quickstart\n\nRun `mallet doctor --repo .`.\n",
    "# Architecture Overview\n\nEach module owns one bounded responsibility.\n\n```mermaid\nflowchart TD\n  CLI --> Engine\n```\n\n## Quickstart\n\nExecute `python3 tools/mallet.py status`.\n",
)

_NEGATIVE_DOCS: tuple[str, ...] = (
    "# Wall of Text\n\nIn general, you should probably consider perhaps basically maybe running this very long and unnecessarily convoluted sentence that keeps going on and on without ever stopping to give the reader a clear breath or concrete actionable command to execute right now in production.\n",
    "# Missing Visuals and Hedging\n\nBasically this document might possibly maybe explain something eventually if someone perhaps reads through a very long rambling paragraph that exceeds every reasonable word limit and never includes a diagram or quickstart command for anyone.\n",
)


def pair_blind_docs(
    repo: Path | str,
    output_dir: Path | str,
    gold_docs: Optional[list[str]] = None,
    candidate_docs: Optional[list[str]] = None,
    seed: int = 42,
    pack_id: str = "docs-blind",
    state_dir: Optional[Path] = None,
) -> dict[str, Any]:
    """Build and lint a blinded A/B doc comparison bundle."""
    g_list = list(gold_docs or _POSITIVE_DOCS)
    c_list = list(candidate_docs or _NEGATIVE_DOCS)
    with tempfile.TemporaryDirectory(prefix="mallet-doc-pair-") as td:
        g_path = Path(td) / "gold.jsonl"
        c_path = Path(td) / "cand.jsonl"
        g_path.write_text("\n".join(json.dumps({"id": f"g{i}", "content": s}) for i, s in enumerate(g_list)) + "\n", encoding="utf-8")
        c_path.write_text("\n".join(json.dumps({"id": f"c{i}", "content": s}) for i, s in enumerate(c_list)) + "\n", encoding="utf-8")
        pack = create_blind_pack(repo, g_path, c_path, output_dir, seed=seed, pack_id=pack_id, state_dir=state_dir)
        lint = lint_blind_pack(output_dir)
    return {"repo": ".", "ok": bool(lint["ok"]), "pack": pack, "lint": lint}


def run_docs_meta_eval(
    repo: Optional[Path | str] = None,
    min_tpr: float = 0.9,
    min_tnr: float = 0.9,
) -> dict[str, Any]:
    """Validate prose_audit_oracle.py and readme_visual_oracle.py against synthetic positive/negative doc controls."""
    root = Path(repo).resolve() if repo is not None else _REPO_ROOT
    with tempfile.TemporaryDirectory(prefix="mallet-docs-meta-") as td:
        controls_path = Path(td) / "controls.jsonl"
        rows = [
            {"id": f"pos-{i}", "expected": True, "input": doc}
            for i, doc in enumerate(_POSITIVE_DOCS, start=1)
        ] + [
            {"id": f"neg-{i}", "expected": False, "input": doc}
            for i, doc in enumerate(_NEGATIVE_DOCS, start=1)
        ]
        controls_path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

        prose_res = run_meta_eval_controls(
            eval_cmd=f"{sys.executable} {Path(__file__).resolve()} --dispatch-oracle prose {{input_file}}",
            controls_path=controls_path,
            min_kappa=0.8,
            min_tpr=min_tpr,
            min_tnr=min_tnr,
            repo=root,
        )
        visual_res = run_meta_eval_controls(
            eval_cmd=f"{sys.executable} {Path(__file__).resolve()} --dispatch-oracle visual {{input_file}}",
            controls_path=controls_path,
            min_kappa=0.8,
            min_tpr=min_tpr,
            min_tnr=min_tnr,
            repo=root,
        )

    ok = bool(prose_res["ok"] and visual_res["ok"])
    return {
        "repo": ".",
        "ok": ok,
        "prose_oracle": prose_res,
        "visual_oracle": visual_res,
    }


def _dispatch_oracle_on_control(kind: str, control_json: Path) -> int:
    import subprocess

    obj = json.loads(control_json.read_text(encoding="utf-8"))
    md_text = str(obj.get("input", ""))
    with tempfile.TemporaryDirectory(prefix="mallet-doc-ctrl-") as td:
        md_file = Path(td) / "sample.md"
        md_file.write_text(md_text, encoding="utf-8")
        if kind == "prose":
            cmd = [sys.executable, str(_PROSE_ORACLE), str(md_file), "--fail-on-issues"]
        else:
            cmd = [sys.executable, str(_VISUAL_ORACLE), str(md_file), "--min-visuals", "1", "--fail-on-issues"]
        return subprocess.run(cmd, capture_output=True, text=True).returncode


def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(description="Docs & Prose meta-eval pack.")
    p.add_argument("--dispatch-oracle", nargs=2, metavar=("KIND", "CONTROL_JSON"), default=None)
    p.add_argument("--repo", type=Path, default=_REPO_ROOT)
    p.add_argument("--min-tpr", type=float, default=0.9)
    p.add_argument("--min-tnr", type=float, default=0.9)
    p.add_argument("--format", choices=("text", "json"), default="json")
    args = p.parse_args(argv)
    if args.dispatch_oracle is not None:
        return _dispatch_oracle_on_control(args.dispatch_oracle[0], Path(args.dispatch_oracle[1]))
    res = run_docs_meta_eval(repo=args.repo, min_tpr=args.min_tpr, min_tnr=args.min_tnr)
    if args.format == "json":
        print(json.dumps(res, indent=2))
    else:
        print(
            f"Docs Meta-Eval: ok={res['ok']} "
            f"prose(tpr={res['prose_oracle']['tpr']}, tnr={res['prose_oracle']['tnr']}) "
            f"visual(tpr={res['visual_oracle']['tpr']}, tnr={res['visual_oracle']['tnr']})"
        )
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
