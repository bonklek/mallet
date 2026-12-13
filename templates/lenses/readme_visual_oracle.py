#!/usr/bin/env python3
"""Zero-dependency visual-first README & documentation oracle (`reliability` / `prose-audit`).

Audits Markdown files for visual-first documentation ergonomics:
1. `visual_count` (Mermaid blocks + Markdown images + HTML `<img>`) -> `MISSING_VISUAL_DIAGRAM`
2. `broken_local_links` (relative image/doc links) -> `BROKEN_LOCAL_LINK`
3. `has_quickstart_above_fold` (Quickstart/Getting Started/Install heading + code block in first 120 lines) -> `MISSING_QUICKSTART_ABOVE_FOLD`
4. `uncollapsed_large_code_blocks` (fenced code blocks > N lines outside `<details>`) -> `UNCOLLAPSED_LARGE_CODE_BLOCK`
5. `wall_of_text_paragraphs` (unbroken prose paragraphs > 120 words) -> `WALL_OF_TEXT_PARAGRAPH`
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any
from urllib.parse import unquote

DEFAULT_MIN_VISUALS = 1
DEFAULT_MAX_UNCOLLAPSED_CODE_LINES = 35
ABOVE_FOLD_LINE_LIMIT = 120
MAX_PARAGRAPH_WORDS = 120

_FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})(.*)$")
_MD_IMAGE_RE = re.compile(r"!\[[^\]]*\]\(([^)\s]+)(?:\s+[\"'][^\"']*[\"'])?\)")
_MD_LINK_RE = re.compile(r"(?<!!)\[[^\]]+\]\(([^)\s]+)(?:\s+[\"'][^\"']*[\"'])?\)")
_HTML_IMG_RE = re.compile(r"<img\b[^>]*\bsrc\s*=\s*[\"']([^\"']+)[\"'][^>]*>", re.IGNORECASE)
_HTML_A_RE = re.compile(r"<a\b[^>]*\bhref\s*=\s*[\"']([^\"']+)[\"'][^>]*>", re.IGNORECASE)
_DETAILS_OPEN_RE = re.compile(r"<details\b", re.IGNORECASE)
_DETAILS_CLOSE_RE = re.compile(r"</details\s*>", re.IGNORECASE)
_QUICKSTART_HEADING_RE = re.compile(
    r"^\s{0,3}#{1,6}\s+.*\b(?:quick\s*start|getting\s+started|install(?:ation)?)\b",
    re.IGNORECASE,
)
_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+")
_LIST_ITEM_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
_HR_RE = re.compile(r"^\s*(?:[-*_]\s*){3,}$")
_HTML_BLOCK_LINE_RE = re.compile(r"^\s*</?[A-Za-z][^>]*>\s*$")
_WORD_RE = re.compile(r"[A-Za-z0-9_'-]+")

_SKIP_SCHEMES = ("http://", "https://", "mailto:", "file://", "data:", "tel:")


def _is_skippable_target(target: str) -> bool:
    t = target.strip()
    if not t or t.startswith("#"):
        return True
    low = t.lower()
    return any(low.startswith(scheme) for scheme in _SKIP_SCHEMES)


def _strip_target_suffixes(target: str) -> str:
    t = target.strip().strip("<>")
    t = t.split("#", 1)[0]
    t = t.split("?", 1)[0]
    return unquote(t.strip())


def _resolve_local_link(target: str, md_path: Path, repo_root: Path | None) -> bool:
    cleaned = _strip_target_suffixes(target)
    if not cleaned:
        return True
    candidate = (md_path.parent / cleaned).resolve()
    if candidate.exists():
        return True
    if repo_root is not None:
        alt = (repo_root / cleaned.lstrip("/")).resolve()
        if alt.exists():
            return True
    return False


def _strip_inline_code(line: str) -> str:
    return re.sub(r"`[^`\n]*`", "", line)


def audit_markdown_file(
    md_path: Path,
    *,
    repo_root: Path | None = None,
    min_visuals: int = DEFAULT_MIN_VISUALS,
    max_uncollapsed_code_lines: int = DEFAULT_MAX_UNCOLLAPSED_CODE_LINES,
    require_quickstart: bool = False,
) -> dict[str, Any]:
    """Run all visual-first README checks on a single Markdown file."""
    resolved = md_path.resolve()
    if not resolved.is_file():
        return {
            "path": str(md_path),
            "ok": False,
            "visual_count": 0,
            "broken_local_links": [],
            "has_quickstart_above_fold": False,
            "uncollapsed_large_code_blocks": [],
            "wall_of_text_paragraphs": [],
            "issue_count": 1,
            "issues": [{"code": "FILE_NOT_FOUND", "line": 1, "detail": f"File not found: {md_path}"}],
        }

    raw = resolved.read_text(encoding="utf-8", errors="replace")
    lines = raw.replace("\r\n", "\n").replace("\r", "\n").splitlines()

    # Skip YAML frontmatter if present at the top of the file.
    start_idx = 0
    if lines and lines[0].strip() == "---":
        for idx in range(1, len(lines)):
            if lines[idx].strip() == "---":
                start_idx = idx + 1
                break

    visual_count = 0
    broken_local_links: list[dict[str, Any]] = []
    uncollapsed_large_code_blocks: list[dict[str, Any]] = []
    wall_of_text_paragraphs: list[dict[str, Any]] = []

    in_fence = False
    fence_char = ""
    fence_len = 0
    fence_start_line = 0
    fence_body_lines = 0
    fence_in_details = False
    fence_lang = ""

    details_depth = 0
    in_html_comment = False

    quickstart_heading_line: int | None = None
    quickstart_code_line: int | None = None

    para_start_line: int | None = None
    para_words = 0

    def flush_paragraph() -> None:
        nonlocal para_start_line, para_words
        if para_start_line is not None and para_words > MAX_PARAGRAPH_WORDS:
            wall_of_text_paragraphs.append(
                {
                    "line": para_start_line,
                    "word_count": para_words,
                    "max_words": MAX_PARAGRAPH_WORDS,
                }
            )
        para_start_line = None
        para_words = 0

    for idx in range(start_idx, len(lines)):
        line = lines[idx]
        lineno = idx + 1

        # Handle HTML comments outside fences.
        if not in_fence:
            if in_html_comment:
                if "-->" in line:
                    in_html_comment = False
                flush_paragraph()
                continue
            if "<!--" in line:
                flush_paragraph()
                if "-->" not in line[line.index("<!--") + 4 :]:
                    in_html_comment = True
                continue

        fence_match = _FENCE_RE.match(line)
        if fence_match:
            marker = fence_match.group(1)
            info = fence_match.group(2).strip()
            if not in_fence:
                flush_paragraph()
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
                fence_start_line = lineno
                fence_body_lines = 0
                fence_in_details = details_depth > 0
                fence_lang = info.split()[0].lower() if info else ""
                if fence_lang == "mermaid":
                    visual_count += 1
                if (
                    quickstart_heading_line is not None
                    and quickstart_code_line is None
                    and lineno <= ABOVE_FOLD_LINE_LIMIT
                ):
                    quickstart_code_line = lineno
                continue
            if marker[0] == fence_char and len(marker) >= fence_len and not info:
                if (
                    fence_lang != "mermaid"
                    and not fence_in_details
                    and fence_body_lines > max_uncollapsed_code_lines
                ):
                    uncollapsed_large_code_blocks.append(
                        {
                            "line": fence_start_line,
                            "line_count": fence_body_lines,
                            "max_lines": max_uncollapsed_code_lines,
                        }
                    )
                in_fence = False
                fence_char = ""
                fence_len = 0
                fence_body_lines = 0
                fence_lang = ""
                continue

        if in_fence:
            fence_body_lines += 1
            continue

        # Track <details> open/close depth outside code fences.
        opens = len(_DETAILS_OPEN_RE.findall(line))
        closes = len(_DETAILS_CLOSE_RE.findall(line))
        if opens or closes:
            flush_paragraph()
            details_depth = max(0, details_depth + opens - closes)

        # Quickstart heading detection within the first 120 lines.
        if lineno <= ABOVE_FOLD_LINE_LIMIT and quickstart_heading_line is None:
            if _QUICKSTART_HEADING_RE.match(line):
                quickstart_heading_line = lineno

        # Visuals & links outside inline code spans.
        no_inline = _strip_inline_code(line)
        for img_match in _MD_IMAGE_RE.finditer(no_inline):
            visual_count += 1
            target = img_match.group(1)
            if not _is_skippable_target(target) and not _resolve_local_link(target, resolved, repo_root):
                broken_local_links.append({"line": lineno, "target": target, "kind": "image"})

        for html_img in _HTML_IMG_RE.finditer(no_inline):
            visual_count += 1
            target = html_img.group(1)
            if not _is_skippable_target(target) and not _resolve_local_link(target, resolved, repo_root):
                broken_local_links.append({"line": lineno, "target": target, "kind": "html_img"})

        for link_match in _MD_LINK_RE.finditer(no_inline):
            target = link_match.group(1)
            if not _is_skippable_target(target) and not _resolve_local_link(target, resolved, repo_root):
                broken_local_links.append({"line": lineno, "target": target, "kind": "link"})

        for html_a in _HTML_A_RE.finditer(no_inline):
            target = html_a.group(1)
            if not _is_skippable_target(target) and not _resolve_local_link(target, resolved, repo_root):
                broken_local_links.append({"line": lineno, "target": target, "kind": "html_link"})

        # Wall-of-text paragraph tracking (skip blank lines, headings, tables, lists, blockquotes, HTML blocks).
        stripped = line.strip()
        is_structural = (
            not stripped
            or bool(_HEADING_RE.match(line))
            or stripped.startswith("|")
            or stripped.startswith(">")
            or bool(_LIST_ITEM_RE.match(line))
            or bool(_HR_RE.match(line))
            or bool(_HTML_BLOCK_LINE_RE.match(line))
            or stripped.startswith("<details")
            or stripped.startswith("</details")
            or stripped.startswith("<summary")
            or stripped.startswith("</summary")
        )
        if is_structural:
            flush_paragraph()
        else:
            if para_start_line is None:
                para_start_line = lineno
            para_words += len(_WORD_RE.findall(stripped))

    flush_paragraph()

    has_quickstart_above_fold = quickstart_heading_line is not None and quickstart_code_line is not None

    issues: list[dict[str, Any]] = []
    if visual_count < min_visuals:
        issues.append(
            {
                "code": "MISSING_VISUAL_DIAGRAM",
                "line": 1,
                "detail": f"Found {visual_count} visual(s); require at least {min_visuals} (Mermaid diagram, Markdown image, or <img>).",
            }
        )
    for broken in broken_local_links:
        issues.append(
            {
                "code": "BROKEN_LOCAL_LINK",
                "line": broken["line"],
                "detail": f"Broken relative {broken['kind']} target: {broken['target']}",
            }
        )
    if require_quickstart and not has_quickstart_above_fold:
        issues.append(
            {
                "code": "MISSING_QUICKSTART_ABOVE_FOLD",
                "line": 1,
                "detail": f"No Quickstart/Getting Started/Install heading with a fenced code block found in the first {ABOVE_FOLD_LINE_LIMIT} lines.",
            }
        )
    for block in uncollapsed_large_code_blocks:
        issues.append(
            {
                "code": "UNCOLLAPSED_LARGE_CODE_BLOCK",
                "line": block["line"],
                "detail": f"Uncollapsed fenced code block has {block['line_count']} lines (max {block['max_lines']} outside <details>).",
            }
        )
    for wall in wall_of_text_paragraphs:
        issues.append(
            {
                "code": "WALL_OF_TEXT_PARAGRAPH",
                "line": wall["line"],
                "detail": f"Unbroken prose paragraph has {wall['word_count']} words (max {wall['max_words']}).",
            }
        )

    return {
        "path": str(md_path),
        "ok": len(issues) == 0,
        "visual_count": visual_count,
        "broken_local_links": broken_local_links,
        "has_quickstart_above_fold": has_quickstart_above_fold,
        "uncollapsed_large_code_blocks": uncollapsed_large_code_blocks,
        "wall_of_text_paragraphs": wall_of_text_paragraphs,
        "issue_count": len(issues),
        "issues": issues,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="readme_visual_oracle",
        description="Deterministic visual-first README & Markdown documentation oracle.",
    )
    parser.add_argument("markdown_files", nargs="+", help="Markdown file path(s) to audit.")
    parser.add_argument("--repo", default=None, help="Optional repository root for resolving root-relative links.")
    parser.add_argument(
        "--min-visuals",
        type=int,
        default=DEFAULT_MIN_VISUALS,
        help=f"Minimum required visuals per file (default: {DEFAULT_MIN_VISUALS}).",
    )
    parser.add_argument(
        "--max-uncollapsed-code-lines",
        type=int,
        default=DEFAULT_MAX_UNCOLLAPSED_CODE_LINES,
        help=f"Max lines in a fenced code block outside <details> (default: {DEFAULT_MAX_UNCOLLAPSED_CODE_LINES}).",
    )
    parser.add_argument(
        "--require-quickstart",
        action="store_true",
        help=f"Require a Quickstart/Getting Started/Install heading + code block in the first {ABOVE_FOLD_LINE_LIMIT} lines.",
    )
    parser.add_argument(
        "--fail-on-issues",
        action="store_true",
        help="Exit with code 1 when any issue is detected.",
    )
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON output.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    repo_root = Path(args.repo).resolve() if args.repo else None
    results = [
        audit_markdown_file(
            Path(f),
            repo_root=repo_root,
            min_visuals=args.min_visuals,
            max_uncollapsed_code_lines=args.max_uncollapsed_code_lines,
            require_quickstart=args.require_quickstart,
        )
        for f in args.markdown_files
    ]
    total_issues = sum(item["issue_count"] for item in results)
    payload = {
        "ok": total_issues == 0,
        "files_checked": len(results),
        "total_issues": total_issues,
        "options": {
            "min_visuals": args.min_visuals,
            "max_uncollapsed_code_lines": args.max_uncollapsed_code_lines,
            "require_quickstart": args.require_quickstart,
        },
        "files": results,
    }
    if args.json:
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        status = "OK" if payload["ok"] else "ISSUES"
        print(
            f"README visual oracle: {status} "
            f"({total_issues} issue(s) across {len(results)} file(s))"
        )
        for item in results:
            print(
                f"  {item['path']}: visuals={item['visual_count']}, "
                f"quickstart={item['has_quickstart_above_fold']}, issues={item['issue_count']}"
            )
            for issue in item["issues"]:
                print(f"    [{issue['code']}] line {issue['line']}: {issue['detail']}")
    if args.fail_on_issues and total_issues > 0:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
