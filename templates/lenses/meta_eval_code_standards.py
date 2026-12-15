#!/usr/bin/env python3
"""Cross-domain Meta-Eval Pack #1: Code Standards (train/test split + blinded pack + lint)."""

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
from mallet_cli.eval_splits import create_eval_split  # noqa: E402

_NEGATIVE_CONTROLS: tuple[str, ...] = (
    "def doEverything(a,b,c,d):\n    if a:\n        if b:\n            if c:\n                if d:\n                    return a+b+c+d\n    return 0\n",
    "def handle(x):\n    res=[]\n    for i in range(len(x)):\n        for j in range(len(x)):\n            if i==j:\n                res.append(x[i])\n    return res\n",
)


def run_code_standards_meta_eval(
    repo: Path | str,
    input_patterns: list[str],
    output_dir: Path | str,
    candidate_dir: Optional[Path | str] = None,
    seed: int = 42,
    split_id: str = "code-standards",
    pack_id: str = "code-standards-blind",
    state_dir: Optional[Path] = None,
) -> dict[str, Any]:
    """Split repo modules into train exemplars & held-out gold test, build a blinded pack, and lint it."""
    root = Path(repo).resolve()
    out_abs = Path(output_dir).resolve()

    split_doc = create_eval_split(
        repo=root,
        split_id=split_id,
        input_paths=input_patterns,
        seed=seed,
        ratios=(60, 20, 20),
        state_dir=state_dir,
    )
    splits = split_doc.get("splits") or {}
    train_items = list(splits.get("train") or [])
    val_items = list(splits.get("val") or [])
    test_items = list(splits.get("test") or [])

    gold_entries: list[dict[str, str]] = []
    for idx, item in enumerate(test_items, start=1):
        rel = item["path"] if isinstance(item, dict) else str(item)
        src_path = root / rel
        if src_path.is_file():
            gold_entries.append({"id": f"gold-{idx}", "content": src_path.read_text(encoding="utf-8", errors="replace")})

    if not gold_entries:
        raise ValueError("No held-out test files available to construct a blinded code-standards pack.")

    cand_entries: list[dict[str, str]] = []
    if candidate_dir is not None:
        cdir = Path(candidate_dir).resolve()
        cfiles = [p for p in sorted(cdir.iterdir()) if p.is_file()]
        for idx, cp in enumerate(cfiles[: len(gold_entries)], start=1):
            cand_entries.append({"id": f"cand-{idx}", "content": cp.read_text(encoding="utf-8", errors="replace")})
    while len(cand_entries) < len(gold_entries):
        neg = _NEGATIVE_CONTROLS[len(cand_entries) % len(_NEGATIVE_CONTROLS)]
        cand_entries.append({"id": f"neg-{len(cand_entries) + 1}", "content": neg})

    with tempfile.TemporaryDirectory(prefix="mallet-cs-meta-") as td:
        gold_jsonl = Path(td) / "gold.jsonl"
        cand_jsonl = Path(td) / "cand.jsonl"
        gold_jsonl.write_text("\n".join(json.dumps(e) for e in gold_entries) + "\n", encoding="utf-8")
        cand_jsonl.write_text("\n".join(json.dumps(e) for e in cand_entries) + "\n", encoding="utf-8")

        pack_res = create_blind_pack(
            repo=root,
            gold_source=gold_jsonl,
            candidate_source=cand_jsonl,
            output_dir=out_abs,
            seed=seed,
            pack_id=pack_id,
            state_dir=state_dir,
        )
        lint_res = lint_blind_pack(out_abs)

    return {
        "repo": ".",
        "ok": bool(lint_res["ok"]),
        "split_id": split_id,
        "pack_id": pack_res["pack_id"],
        "train_count": len(train_items),
        "val_count": len(val_items),
        "test_count": len(test_items),
        "pair_count": pack_res["pair_count"],
        "lint_ok": lint_res["ok"],
        "lint_findings": lint_res["findings"],
    }


def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(description="Code Standards meta-eval pack (split + blind-pack + lint).")
    p.add_argument("--repo", type=Path, default=Path("."))
    p.add_argument("--inputs", nargs="+", required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--candidate-dir", type=Path, default=None)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--split-id", default="code-standards")
    p.add_argument("--pack-id", default="code-standards-blind")
    p.add_argument("--state-dir", type=Path, default=None)
    p.add_argument("--format", choices=("text", "json"), default="json")
    args = p.parse_args(argv)
    res = run_code_standards_meta_eval(
        repo=args.repo,
        input_patterns=args.inputs,
        output_dir=args.output,
        candidate_dir=args.candidate_dir,
        seed=args.seed,
        split_id=args.split_id,
        pack_id=args.pack_id,
        state_dir=args.state_dir,
    )
    if args.format == "json":
        print(json.dumps(res, indent=2))
    else:
        print(f"Code Standards Meta-Eval: ok={res['ok']} pairs={res['pair_count']} lint_ok={res['lint_ok']}")
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
