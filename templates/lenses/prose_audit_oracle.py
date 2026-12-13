#!/usr/bin/env python3
"""Zero-dependency deterministic prose & documentation audit oracle (`prose-audit` lens).

Computes unweighted clarity metrics (never collapsing to a single opaque grade)
and verifies meaning preservation across before/after documentation edits.
"""

from __future__ import annotations

import argparse
from collections import Counter
import json
import re
import sys
from pathlib import Path
from typing import Any

DEFAULT_MAX_SENTENCE_WORDS = 28

_HEDGE_PHRASES = (
    "might possibly",
    "basically",
    "simply",
    "obviously",
    "just",
    "arguably",
    "sort of",
    "kind of",
)

_AMBIGUOUS_MODAL_PHRASES = (
    "should probably",
    "could maybe",
    "might want to",
    "may perhaps",
    "could possibly",
    "would likely",
)

_HEDGE_PATTERNS = tuple(
    (phrase, re.compile(rf"\b{re.escape(phrase)}\b", re.IGNORECASE))
    for phrase in _HEDGE_PHRASES
)
_MODAL_PATTERNS = tuple(
    (phrase, re.compile(rf"\b{re.escape(phrase)}\b", re.IGNORECASE))
    for phrase in _AMBIGUOUS_MODAL_PHRASES
)

_FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")
_URL_RE = re.compile(r"https?://[^\s)>\]\"']+")
_NUMBER_UNIT_RE = re.compile(r"(?:>=|<=|==|!=)?\b\d+(?:\.\d+)?(?:%|x|ms|s|kb|mb|gb|loc|px)?\b", re.IGNORECASE)
_NORMATIVE_KEYWORDS = frozenset({"MUST", "NEVER", "REQUIRED", "SHALL", "FORBIDDEN"})
_NORMATIVE_RE = re.compile(r"\b(?:MUST|NEVER|REQUIRED|SHALL|FORBIDDEN)\b")
_NEGATED_MODAL_RE = re.compile(
    r"\b(?:must\s+not|shall\s+not|should\s+not|may\s+not|do\s+not|cannot|never)\b",
    re.IGNORECASE,
)
_MEANING_PRESERVATION_NOTE = (
    "Token and negation preservation is a heuristic guard and does not prove full semantic equivalence."
)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")
_WORD_RE = re.compile(r"[A-Za-z0-9_'-]+")


def _strip_frontmatter_and_fences(text: str) -> tuple[list[tuple[int, str]], int]:
    """Return list of (1-based line_no, prose_line) outside frontmatter, code fences, and HTML comments, plus unbalanced fence count."""
    norm_text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = norm_text.splitlines()
    start_idx = 0
    if lines and lines[0].strip() == "---":
        for idx in range(1, len(lines)):
            if lines[idx].strip() == "---":
                start_idx = idx + 1
                break

    prose_lines: list[tuple[int, str]] = []
    in_fence = False
    fence_char = ""
    fence_len = 0
    in_html_comment = False

    for idx in range(start_idx, len(lines)):
        line = lines[idx]
        line_no = idx + 1
        m = _FENCE_RE.match(line)
        if m and not in_html_comment:
            marker = m.group(1)
            if not in_fence:
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
            elif marker[0] == fence_char and len(marker) >= fence_len and line.strip() == marker:
                in_fence = False
                fence_char = ""
                fence_len = 0
            continue
        if in_fence:
            continue

        # Strip single-line and multi-line HTML comments outside code fences
        cleaned_line = line
        while True:
            if in_html_comment:
                end_idx = cleaned_line.find("-->")
                if end_idx == -1:
                    cleaned_line = ""
                    break
                cleaned_line = cleaned_line[end_idx + 3 :]
                in_html_comment = False
            else:
                start_c = cleaned_line.find("<!--")
                if start_c == -1:
                    break
                end_c = cleaned_line.find("-->", start_c + 4)
                if end_c == -1:
                    cleaned_line = cleaned_line[:start_c]
                    in_html_comment = True
                    break
                cleaned_line = cleaned_line[:start_c] + " " + cleaned_line[end_c + 3 :]

        prose_lines.append((line_no, cleaned_line))

    unbalanced = 1 if in_fence else 0
    return prose_lines, unbalanced


def _is_structural_markdown_line(line: str) -> bool:
    stripped = line.strip()
    if not stripped:
        return True
    if stripped.startswith("#"):
        return True
    if re.fullmatch(r"[-*_]{3,}", stripped):
        return True
    if stripped.startswith("|") and stripped.endswith("|"):
        return True
    return False


def _clean_for_word_count(text: str) -> str:
    cleaned = _MD_LINK_RE.sub(r"\1", text)
    cleaned = re.sub(r"^\s*(?:[-*+]|\d+\.)\s+", "", cleaned)
    cleaned = re.sub(r"^\s*>\s*", "", cleaned)
    return cleaned.strip()


def analyze_prose_text(
    text: str,
    max_sentence_words: int = DEFAULT_MAX_SENTENCE_WORDS,
) -> dict[str, Any]:
    """Analyze Markdown/prose text and return unweighted named clarity metrics."""
    if max_sentence_words < 1:
        raise ValueError("max_sentence_words must be >= 1.")

    prose_lines, unbalanced_fences = _strip_frontmatter_and_fences(text)

    hedge_hits: list[dict[str, Any]] = []
    ambiguous_modal_hits: list[dict[str, Any]] = []

    # Group contiguous non-structural lines into paragraphs with starting line numbers
    paragraphs: list[tuple[int, str]] = []
    cur_start: int | None = None
    cur_parts: list[str] = []

    for line_no, raw_line in prose_lines:
        if _is_structural_markdown_line(raw_line):
            if cur_start is not None and cur_parts:
                paragraphs.append((cur_start, " ".join(cur_parts)))
            cur_start = None
            cur_parts = []
            continue

        # Strip inline code before scanning for prose hedges/ambiguous modals
        no_code_line = _INLINE_CODE_RE.sub(" ", raw_line)
        for phrase, pat in _HEDGE_PATTERNS:
            for _ in pat.finditer(no_code_line):
                hedge_hits.append({"line": line_no, "phrase": phrase})
        for phrase, pat in _MODAL_PATTERNS:
            for _ in pat.finditer(no_code_line):
                ambiguous_modal_hits.append({"line": line_no, "phrase": phrase})

        cleaned = _clean_for_word_count(raw_line)
        if not cleaned:
            continue
        # Treat bullet/numbered items as separate sentence-bearing blocks
        if re.match(r"^\s*(?:[-*+]|\d+\.)\s+", raw_line):
            if cur_start is not None and cur_parts:
                paragraphs.append((cur_start, " ".join(cur_parts)))
            paragraphs.append((line_no, cleaned))
            cur_start = None
            cur_parts = []
        else:
            if cur_start is None:
                cur_start = line_no
            cur_parts.append(cleaned)

    if cur_start is not None and cur_parts:
        paragraphs.append((cur_start, " ".join(cur_parts)))

    word_counts: list[int] = []
    over_limit_sentences: list[dict[str, Any]] = []

    for start_line, para in paragraphs:
        for sentence in _SENTENCE_SPLIT_RE.split(para):
            s = sentence.strip()
            if not s:
                continue
            words = _WORD_RE.findall(s)
            if not words:
                continue
            wc = len(words)
            word_counts.append(wc)
            if wc > max_sentence_words:
                excerpt = s if len(s) <= 100 else s[:97] + "..."
                over_limit_sentences.append(
                    {
                        "line": start_line,
                        "word_count": wc,
                        "limit": max_sentence_words,
                        "excerpt": excerpt,
                    }
                )

    sentence_count = len(word_counts)
    mean_words = round(sum(word_counts) / sentence_count, 2) if sentence_count else 0.0
    max_words = max(word_counts) if word_counts else 0

    return {
        "sentence_count": sentence_count,
        "mean_sentence_words": mean_words,
        "max_sentence_words": max_words,
        "max_sentence_words_limit": max_sentence_words,
        "over_limit_sentence_count": len(over_limit_sentences),
        "over_limit_sentences": over_limit_sentences,
        "hedge_hit_count": len(hedge_hits),
        "hedge_hits": hedge_hits,
        "ambiguous_modal_count": len(ambiguous_modal_hits),
        "ambiguous_modal_hits": ambiguous_modal_hits,
        "unbalanced_code_fences": unbalanced_fences,
    }


def _extract_anchor_tokens(text: str) -> set[str]:
    norm_text = text.replace("\r\n", "\n").replace("\r", "\n")
    tokens: set[str] = set()
    for m in _INLINE_CODE_RE.finditer(norm_text):
        tok = m.group(1).strip()
        if len(tok) >= 2:
            tokens.add(f"`{tok}`")
    for m in _URL_RE.finditer(norm_text):
        tokens.add(m.group(0).rstrip(".,;"))
    for m in _NORMATIVE_RE.finditer(norm_text):
        tokens.add(m.group(0))
    # Extract numbers/units from prose outside URLs to avoid URL path digits
    text_no_urls = _URL_RE.sub(" ", norm_text)
    for m in _NUMBER_UNIT_RE.finditer(text_no_urls):
        tokens.add(m.group(0))
    return tokens


def _extract_negated_modals(text: str) -> Counter[str]:
    """Count case-insensitive negated modal/requirement phrases in prose outside fenced code blocks.

    Joins soft line breaks within contiguous prose paragraphs while preserving paragraph
    boundaries (blank lines) and fenced code block boundaries.
    """
    prose_lines, _ = _strip_frontmatter_and_fences(text)
    paragraphs: list[str] = []
    buf: list[str] = []
    prev_lineno: int | None = None

    for lineno, raw_line in prose_lines:
        stripped = raw_line.strip()
        if not stripped:
            if buf:
                paragraphs.append(" ".join(buf))
                buf = []
            prev_lineno = None
            continue
        if prev_lineno is not None and lineno != prev_lineno + 1:
            # Fenced code block or frontmatter gap separated these lines
            if buf:
                paragraphs.append(" ".join(buf))
                buf = []
        buf.append(stripped)
        prev_lineno = lineno
    if buf:
        paragraphs.append(" ".join(buf))

    counts: Counter[str] = Counter()
    for para in paragraphs:
        no_code_para = _INLINE_CODE_RE.sub(" ", para)
        for m in _NEGATED_MODAL_RE.finditer(no_code_para):
            phrase = " ".join(m.group(0).lower().split())
            counts[phrase] += 1
    return counts


def check_meaning_preservation(
    before_text: str,
    after_text: str,
    min_retention_ratio: float = 0.95,
) -> dict[str, Any]:
    """Verify technical identifiers, numbers/units, URLs, normative keywords, and negation polarity."""
    before_tokens = _extract_anchor_tokens(before_text)
    after_tokens = _extract_anchor_tokens(after_text)
    dropped = sorted(before_tokens - after_tokens)
    retained_count = len(before_tokens) - len(dropped)
    retention_ratio = round(retained_count / len(before_tokens), 4) if before_tokens else 1.0
    dropped_normative = [t for t in dropped if t in _NORMATIVE_KEYWORDS]

    before_negs = _extract_negated_modals(before_text)
    after_negs = _extract_negated_modals(after_text)
    removed_negations: list[str] = []
    for phrase in sorted(before_negs):
        diff = before_negs[phrase] - after_negs.get(phrase, 0)
        if diff > 0:
            removed_negations.extend([phrase] * diff)

    added_negations: list[str] = []
    for phrase in sorted(after_negs):
        diff = after_negs[phrase] - before_negs.get(phrase, 0)
        if diff > 0:
            added_negations.extend([phrase] * diff)

    preserved = (
        (retention_ratio >= min_retention_ratio)
        and (len(dropped_normative) == 0)
        and (len(removed_negations) == 0)
        and (len(added_negations) == 0)
    )
    return {
        "preserved": preserved,
        "retention_ratio": retention_ratio,
        "min_retention_ratio": min_retention_ratio,
        "before_token_count": len(before_tokens),
        "retained_token_count": retained_count,
        "dropped_tokens": dropped,
        "removed_negations": removed_negations,
        "added_negations": added_negations,
        "note": _MEANING_PRESERVATION_NOTE,
    }


def analyze_prose_file(
    path: Path,
    max_sentence_words: int = DEFAULT_MAX_SENTENCE_WORDS,
) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    metrics = analyze_prose_text(text, max_sentence_words=max_sentence_words)
    return {"path": str(path), **metrics}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Deterministic unweighted prose & documentation clarity oracle."
    )
    parser.add_argument("paths", nargs="+", help="Markdown/prose file(s) to analyze.")
    parser.add_argument(
        "--max-sentence-words",
        type=int,
        default=DEFAULT_MAX_SENTENCE_WORDS,
        help=f"Word limit per sentence (default: {DEFAULT_MAX_SENTENCE_WORDS}).",
    )
    parser.add_argument(
        "--before",
        type=Path,
        default=None,
        help="Optional pre-edit file path to verify meaning preservation against the target file.",
    )
    parser.add_argument(
        "--min-retention-ratio",
        type=float,
        default=0.95,
        help="Minimum technical-token retention ratio for --before checks (default: 0.95).",
    )
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output.")
    parser.add_argument(
        "--fail-on-issues",
        action="store_true",
        help="Exit non-zero if unbalanced fences or over-limit/ambiguous-modal hits are present.",
    )
    args = parser.parse_args(argv)

    file_results: list[dict[str, Any]] = []
    for raw in args.paths:
        p = Path(raw)
        if not p.is_file():
            print(f"Error: file not found: {raw}", file=sys.stderr)
            return 2
        file_results.append(analyze_prose_file(p, max_sentence_words=args.max_sentence_words))

    meaning_res: dict[str, Any] | None = None
    if args.before is not None:
        if len(args.paths) != 1:
            print("Error: --before requires exactly one target file.", file=sys.stderr)
            return 2
        if not args.before.is_file():
            print(f"Error: --before file not found: {args.before}", file=sys.stderr)
            return 2
        meaning_res = check_meaning_preservation(
            args.before.read_text(encoding="utf-8"),
            Path(args.paths[0]).read_text(encoding="utf-8"),
            min_retention_ratio=args.min_retention_ratio,
        )

    payload: dict[str, Any] = {
        "files": file_results,
        "summary": {
            "file_count": len(file_results),
            "sentence_count": sum(r["sentence_count"] for r in file_results),
            "over_limit_sentence_count": sum(r["over_limit_sentence_count"] for r in file_results),
            "hedge_hit_count": sum(r["hedge_hit_count"] for r in file_results),
            "ambiguous_modal_count": sum(r["ambiguous_modal_count"] for r in file_results),
            "unbalanced_code_fences": sum(r["unbalanced_code_fences"] for r in file_results),
        },
    }
    if meaning_res is not None:
        payload["meaning_preservation"] = meaning_res

    if args.as_json:
        print(json.dumps(payload, indent=2))
    else:
        for r in file_results:
            print(
                f"{r['path']}: sentences={r['sentence_count']} mean_words={r['mean_sentence_words']} "
                f"over_limit={r['over_limit_sentence_count']} hedges={r['hedge_hit_count']} "
                f"ambiguous_modals={r['ambiguous_modal_count']} unbalanced_fences={r['unbalanced_code_fences']}"
            )
        if meaning_res is not None:
            print(
                f"meaning_preservation: preserved={meaning_res['preserved']} "
                f"retention_ratio={meaning_res['retention_ratio']} dropped={meaning_res['dropped_tokens']}"
            )

    if meaning_res is not None and not meaning_res["preserved"]:
        return 1
    if args.fail_on_issues:
        s = payload["summary"]
        if (
            s["unbalanced_code_fences"] > 0
            or s["over_limit_sentence_count"] > 0
            or s["ambiguous_modal_count"] > 0
        ):
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
