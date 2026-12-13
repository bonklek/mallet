"""Zero-dependency GitHub/GitLab CODEOWNERS parser and team-scope path resolver."""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

CODEOWNERS_CANDIDATES: tuple[str, ...] = (
    ".github/CODEOWNERS",
    "CODEOWNERS",
    "docs/CODEOWNERS",
    ".gitlab/CODEOWNERS",
)

_GITLAB_SECTION_RE = re.compile(r"^\^?\[[^\]]+\](?:\[\d+\])?(?:\s+(.*))?$")


@dataclass(frozen=True)
class CodeownersRule:
    """Single parsed CODEOWNERS ownership rule."""

    pattern: str
    owners: tuple[str, ...]
    line_number: int


def _normalize_rel_path(rel_path: str) -> str:
    norm = rel_path.replace("\\", "/").strip()
    while norm.startswith("./"):
        norm = norm[2:]
    return norm.lstrip("/")


def _split_rule_tokens(line: str) -> list[str]:
    """Split a CODEOWNERS line into tokens, preserving backslash-escaped spaces/# and stripping inline # comments."""
    tokens: list[str] = []
    buf: list[str] = []
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if ch == "\\" and i + 1 < n and line[i + 1] in (" ", "#"):
            buf.append(line[i + 1])
            i += 2
            continue
        if ch == "#":
            break
        if ch.isspace():
            if buf:
                tokens.append("".join(buf))
                buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    if buf:
        tokens.append("".join(buf))
    return tokens


def _glob_to_regex_str(pattern: str) -> str:
    """Convert a CODEOWNERS glob pattern into a regex body where '*' does not cross '/'."""
    out: list[str] = []
    i = 0
    n = len(pattern)
    while i < n:
        if pattern[i : i + 3] == "**/":
            out.append("(?:.+/)?")
            i += 3
            continue
        if pattern[i : i + 2] == "**":
            out.append(".*")
            i += 2
            continue
        ch = pattern[i]
        if ch == "*":
            out.append("[^/]*")
            i += 1
        elif ch == "?":
            out.append("[^/]")
            i += 1
        elif ch == "[":
            j = i + 1
            if j < n and pattern[j] in ("!", "^"):
                j += 1
            if j < n and pattern[j] == "]":
                j += 1
            while j < n and pattern[j] != "]":
                j += 1
            if j >= n:
                out.append(re.escape(ch))
                i += 1
            else:
                content = pattern[i + 1 : j]
                if content.startswith("!"):
                    content = "^" + content[1:]
                out.append(f"[{content}]")
                i = j + 1
        else:
            out.append(re.escape(ch))
            i += 1
    return "".join(out)


@lru_cache(maxsize=512)
def _compile_codeowners_pattern(pattern: str) -> re.Pattern[str] | None:
    raw = pattern.replace("\\", "/").strip()
    if not raw:
        return None
    if raw == "*":
        return re.compile(r"^.+$")

    anchored = raw.startswith("/")
    dir_only = raw.endswith("/")
    core = raw.lstrip("/").rstrip("/")
    if not core:
        return None

    # Standard .gitignore / CODEOWNERS rule: any non-trailing '/' anchors the pattern to repo root
    if "/" in core:
        anchored = True

    body = _glob_to_regex_str(core)
    has_wildcard = any(ch in core for ch in "*?[")

    if dir_only:
        regex_str = f"^{body}/.+$" if anchored else f"^(?:.+/)?{body}/.+$"
    elif anchored:
        regex_str = f"^{body}$" if has_wildcard else f"^{body}(?:/.*)?$"
    else:
        regex_str = f"^(?:.+/)?{body}$"

    try:
        return re.compile(regex_str)
    except re.error:
        return None


def match_codeowners_pattern(pattern: str, rel_path: str) -> bool:
    """Return True if repo-relative path matches a GitHub/GitLab CODEOWNERS pattern."""
    norm = _normalize_rel_path(rel_path)
    if not norm:
        return False
    compiled = _compile_codeowners_pattern(pattern)
    if compiled is None:
        return False
    return compiled.match(norm) is not None


def discover_codeowners(repo: Path) -> Path | None:
    """Locate the first contained CODEOWNERS file in standard GitHub/GitLab locations."""
    root = repo.resolve()
    for rel in CODEOWNERS_CANDIDATES:
        candidate = root / rel
        try:
            resolved = candidate.resolve(strict=True)
        except OSError:
            continue
        if not resolved.is_relative_to(root):
            continue
        if resolved.is_file():
            return candidate
    return None


def parse_codeowners(text: str) -> list[CodeownersRule]:
    """Parse CODEOWNERS text into ordered ownership rules (last-match-wins)."""
    rules: list[CodeownersRule] = []
    section_default_owners: tuple[str, ...] = ()

    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        sec_match = _GITLAB_SECTION_RE.match(stripped)
        if sec_match:
            tail = (sec_match.group(1) or "").strip()
            section_default_owners = tuple(_split_rule_tokens(tail)) if tail else ()
            continue

        tokens = _split_rule_tokens(stripped)
        if not tokens:
            continue

        pattern = tokens[0]
        owners_list = tokens[1:] if len(tokens) > 1 else list(section_default_owners)
        # Preserve order while deduplicating exact owner handles
        deduped_owners = tuple(dict.fromkeys(o for o in owners_list if o))
        rules.append(CodeownersRule(pattern=pattern, owners=deduped_owners, line_number=line_no))

    return rules


def load_codeowners(repo: Path) -> tuple[Path | None, list[CodeownersRule]]:
    """Discover and parse CODEOWNERS for a repository (tolerating UTF-8 BOM and non-UTF-8 bytes)."""
    path = discover_codeowners(repo)
    if path is None:
        return None, []
    try:
        raw_bytes = path.read_bytes()
    except OSError:
        return None, []
    text = raw_bytes.decode("utf-8-sig", errors="replace")
    return path, parse_codeowners(text)


def owners_for_file(rules: list[CodeownersRule], rel_path: str) -> list[str]:
    """Return the effective owners for rel_path using last-match-wins CODEOWNERS semantics."""
    norm = _normalize_rel_path(rel_path)
    if not norm or not rules:
        return []
    matched_owners: tuple[str, ...] = ()
    for rule in rules:
        if match_codeowners_pattern(rule.pattern, norm):
            matched_owners = rule.owners
    return list(matched_owners)


def resolve_owner_paths(repo: Path, owner: str, tracked_files: list[str]) -> list[str]:
    """Return tracked files owned by the given @org/team, @user, or email (case-insensitive)."""
    norm_owner = owner.strip().lower()
    if not norm_owner:
        raise ValueError("owner handle must be non-empty.")

    _, rules = load_codeowners(repo)
    if not rules:
        return []

    matched: list[str] = []
    for raw_path in tracked_files:
        file_owners = owners_for_file(rules, raw_path)
        if any(o.lower() == norm_owner for o in file_owners):
            matched.append(raw_path)
    return matched


def group_files_by_owner(rules: list[CodeownersRule], tracked_files: list[str]) -> dict[str, list[str]]:
    """Group tracked files by effective owner handle (unowned files omitted)."""
    clusters: dict[str, list[str]] = {}
    for raw_path in tracked_files:
        for owner in owners_for_file(rules, raw_path):
            clusters.setdefault(owner, []).append(raw_path)
    return dict(sorted(clusters.items()))


def resolve_owner_scope(
    repo: Path,
    owners: list[str],
    tracked_files: list[str],
) -> tuple[set[str], list[str], list[str]]:
    """Resolve multiple CODEOWNERS handles against tracked_files -> (matched_files, unmatched_owners, warnings)."""
    codeowners_path = discover_codeowners(repo)
    matched_files: set[str] = set()
    unmatched_owners: list[str] = []
    warnings: list[str] = []
    for owner in owners:
        matched = resolve_owner_paths(repo, owner, tracked_files)
        if not matched:
            unmatched_owners.append(owner)
        else:
            matched_files.update(matched)
    if unmatched_owners:
        if codeowners_path is None:
            warnings.append(
                f"No CODEOWNERS file found; no files matched owner(s): {', '.join(unmatched_owners)}"
            )
        else:
            warnings.append(f"No files matched owner(s): {', '.join(unmatched_owners)}")
    return matched_files, unmatched_owners, warnings
