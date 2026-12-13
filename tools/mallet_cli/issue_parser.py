"""Issue parsing, field extraction, claim-block serialization, PR/forge loading, and deterministic fingerprinting."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from .forge_sync import normalize_forge_issues, normalize_open_prs
from .git_audit import (
    _match_pattern,
    atomic_write_json,
    atomic_write_text,
)

REQUIRED_FIELDS: tuple[tuple[str, str], ...] = (
    ("lens", "Lens"),
    ("scope", "Scope"),
    ("evidence", "Evidence"),
    ("acceptance_criteria", "Acceptance Criteria"),
    ("verification_command", "Verification Command"),
    ("fingerprint", "Fingerprint"),
)

_CANONICAL_MAP: dict[str, str] = {
    "lens": "lens",
    "scope": "scope",
    "evidence": "evidence",
    "evidence type": "evidence_type",
    "evidence_type": "evidence_type",
    "acceptance criteria": "acceptance_criteria",
    "acceptance_criteria": "acceptance_criteria",
    "acceptance-criteria": "acceptance_criteria",
    "verification command": "verification_command",
    "verification_command": "verification_command",
    "verification-command": "verification_command",
    "fingerprint": "fingerprint",
    "status": "status",
    "priority": "priority",
    "title": "title",
    "impact tier": "impact_tier",
    "impact_tier": "impact_tier",
    "impact-tier": "impact_tier",
    "blast radius": "blast_radius",
    "blast_radius": "blast_radius",
    "blast-radius": "blast_radius",
    "expected reward": "expected_reward",
    "expected_reward": "expected_reward",
    "expected-reward": "expected_reward",
    "campaign id": "campaign_id",
    "campaign_id": "campaign_id",
    "campaign-id": "campaign_id",
}

VALID_IMPACT_TIERS: tuple[str, ...] = ("breakthrough", "major", "incremental")
VALID_BLAST_RADII: tuple[str, ...] = ("repo", "subsystem", "file")
_IMPACT_TIER_RANK: dict[str, int] = {"breakthrough": 3, "major": 2, "incremental": 1}
_IMPACT_TIER_ORDER: dict[str, int] = {"breakthrough": 0, "major": 1, "incremental": 2, "": 3}
CLOSED_ISSUE_STATUSES: frozenset[str] = frozenset({"closed", "resolved", "done"})
_PRIORITY_ORDER: dict[str, int] = {"p0": 0, "p1": 1, "p2": 2, "p3": 3}
_QUEUE_STATE_ORDER: dict[str, int] = {
    "unclaimed": 0,
    "lease_expired": 1,
    "lease_active": 2,
    "pr_linked": 3,
    "closed": 4,
}

_HEADING_RE = re.compile(r"^\s*#{1,6}\s+(.+?)\s*#*\s*$")
_INLINE_FIELD_RE = re.compile(
    r"^\s*(?:[-*]\s+)?(?:\*\*|__)?([A-Za-z][A-Za-z _-]{1,40})(?:\*\*|__)?\s*:\s*(.*)$"
)
_PATH_TOKEN_RE = re.compile(r"[A-Za-z0-9_./-]+\.[A-Za-z0-9_]+|[A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+")
_MD_CLAIM_RE = re.compile(r"<!--\s*mallet-claim:\s*(\{.*?\})\s*-->", re.DOTALL)


def _normalize_key(raw_key: str) -> str | None:
    cleaned = re.sub(r"[\s_-]+", " ", raw_key.strip().lower()).strip()
    return _CANONICAL_MAP.get(cleaned)


def _extract_from_json(data: dict[str, Any]) -> dict[str, Any]:
    extracted: dict[str, Any] = {}
    for k, v in data.items():
        canon = _normalize_key(str(k))
        if canon is not None:
            extracted[canon] = v
    return extracted


def _extract_from_markdown(text: str) -> dict[str, str]:
    extracted: dict[str, str] = {}
    lines = text.splitlines()

    idx = 0
    if lines and lines[0].strip() == "---":
        idx = 1
        while idx < len(lines) and lines[idx].strip() != "---":
            m = _INLINE_FIELD_RE.match(lines[idx])
            if m:
                canon = _normalize_key(m.group(1))
                if canon and m.group(2).strip():
                    extracted[canon] = m.group(2).strip().strip("\"'`")
            idx += 1
        idx += 1

    current_section: str | None = None
    section_buf: list[str] = []

    def flush_section() -> None:
        nonlocal current_section, section_buf
        if current_section is not None:
            content = "\n".join(section_buf).strip()
            if content or current_section not in extracted:
                extracted[current_section] = content
        current_section = None
        section_buf = []

    for line in lines[idx:]:
        heading_match = _HEADING_RE.match(line)
        if heading_match:
            flush_section()
            canon = _normalize_key(heading_match.group(1))
            if canon is not None:
                current_section = canon
                section_buf = []
            continue

        inline_match = _INLINE_FIELD_RE.match(line)
        if inline_match and current_section is None:
            canon = _normalize_key(inline_match.group(1))
            if canon is not None:
                val = inline_match.group(2).strip().strip("`")
                extracted[canon] = val
                continue

        if current_section is not None:
            section_buf.append(line)

    flush_section()
    return extracted


def _is_non_empty(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple)):
        return any(_is_non_empty(v) for v in value)
    if isinstance(value, dict):
        return len(value) > 0
    return True


def _extract_scalar_str(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    first_line = next((ln.strip() for ln in value.splitlines() if ln.strip()), "")
    return first_line.lstrip("-* ").strip().strip("`\"'")


def _normalize_scope_path(raw: str) -> str:
    s = raw.strip().strip("`\"'")
    while s.startswith("./"):
        s = s[2:]
    return s.rstrip("/")


def _is_unsafe_scope_path(raw: str) -> bool:
    """Return True if a scope path is absolute, contains NUL bytes, or uses '..' traversal."""
    s = raw.strip().strip("`\"'")
    if not s or "\x00" in s:
        return True
    norm = s.replace("\\", "/")
    if norm.startswith("/") or (len(norm) >= 2 and norm[1] == ":"):
        return True
    parts = [p for p in norm.split("/") if p]
    return any(p == ".." for p in parts)


def _extract_scope_files(value: Any) -> set[str]:
    items: list[str] = []
    if isinstance(value, str):
        for raw in re.split(r"[\n,;]+", value):
            cleaned = raw.strip().lstrip("-* ").strip().strip("`\"'")
            if not cleaned:
                continue
            matches = _PATH_TOKEN_RE.findall(cleaned)
            if matches:
                items.extend(matches)
            else:
                items.append(cleaned)
    elif isinstance(value, list):
        for elem in value:
            if isinstance(elem, str) and elem.strip():
                items.append(elem.strip().strip("`\"'"))
    return {norm for item in items if (norm := _normalize_scope_path(item))}


def parse_issue_file(path: Path) -> tuple[str, dict[str, Any]]:
    try:
        raw = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(f"Issue file is not valid UTF-8: {path}") from exc
    stripped = raw.lstrip()
    if path.suffix.lower() == ".json" or stripped.startswith("{"):
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("JSON issue file must contain a top-level object.")
        return "json", _extract_from_json(data)
    return "markdown", _extract_from_markdown(raw)


def _load_forge_issues(forge_json: Path) -> list[dict[str, Any]]:
    path = forge_json.resolve()
    if not path.is_file():
        raise FileNotFoundError(f"Forge JSON file not found: {forge_json}")
    raw = json.loads(path.read_text(encoding="utf-8"))
    try:
        return normalize_forge_issues(raw)
    except ValueError as exc:
        raise ValueError(
            f"Expected JSON list or tracker envelope (GitHub/GitLab/Linear/Jira) in {forge_json}: {exc}"
        ) from exc


def _load_prs_json(prs_json: Path) -> list[dict[str, Any]]:
    path = prs_json.resolve()
    if not path.is_file():
        raise FileNotFoundError(f"PRs JSON file not found: {prs_json}")
    raw = json.loads(path.read_text(encoding="utf-8"))
    try:
        return normalize_open_prs(raw)
    except ValueError as exc:
        raise ValueError(
            f"Expected JSON list of open PRs/MRs (e.g. from `gh pr list --json` or `glab mr list`) in {prs_json}: {exc}"
        ) from exc


def _extract_pr_files(pr_item: dict[str, Any]) -> set[str]:
    files_raw = pr_item.get("files") or []
    result: set[str] = set()
    if isinstance(files_raw, list):
        for f in files_raw:
            if isinstance(f, str):
                norm = _normalize_scope_path(f)
                if norm:
                    result.add(norm)
            elif isinstance(f, dict) and isinstance(f.get("path"), str):
                norm = _normalize_scope_path(f["path"])
                if norm:
                    result.add(norm)
    return result


def _find_pr_collisions_from_list(
    scope_files: set[str], prs: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    if not scope_files or not prs:
        return []
    collisions: list[dict[str, Any]] = []
    for pr in prs:
        pr_files = _extract_pr_files(pr)
        shared = sorted(scope_files & pr_files)
        if shared:
            collisions.append(
                {
                    "number": pr.get("number"),
                    "title": pr.get("title"),
                    "headRefName": pr.get("headRefName"),
                    "url": pr.get("url"),
                    "overlapping_files": shared,
                }
            )
    return collisions


def _find_pr_collisions(scope_files: set[str], prs_json: Path | None) -> list[dict[str, Any]]:
    if not scope_files or prs_json is None:
        return []
    return _find_pr_collisions_from_list(scope_files, _load_prs_json(prs_json))


def _extract_forge_issue_fields(item: dict[str, Any]) -> dict[str, Any]:
    body = str(item.get("body") or "")
    fields: dict[str, Any] = _extract_from_markdown(body) if body else {}

    if not fields.get("lens") and isinstance(item.get("labels"), list):
        for lbl in item["labels"]:
            name = lbl.get("name", "") if isinstance(lbl, dict) else str(lbl)
            low = name.strip().lower()
            for prefix in ("mallet:", "lens:"):
                if low.startswith(prefix) and len(low) > len(prefix):
                    fields["lens"] = low[len(prefix):]
                    break
            if fields.get("lens"):
                break

    if not fields.get("scope"):
        text = f"{item.get('title', '')}\n{body}"
        found_paths = _PATH_TOKEN_RE.findall(text)
        if found_paths:
            fields["scope"] = found_paths

    return fields


def _parse_iso_utc(raw: str | None) -> dt.datetime | None:
    if not raw:
        return None
    try:
        norm = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
        parsed = dt.datetime.fromisoformat(norm)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed
    except ValueError:
        return None


def _read_claim_and_scope(target: Path) -> tuple[str, Any, dict[str, Any] | None, set[str]]:
    """Return (fmt, raw_obj_or_text, existing_claim, scope_files) for JSON or Markdown issue."""
    try:
        raw = target.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(f"Issue file is not valid UTF-8: {target}") from exc
    stripped = raw.lstrip()
    if target.suffix.lower() == ".json" or stripped.startswith("{"):
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("Issue JSON must be a top-level object.")
        claim = data.get("claim") if isinstance(data.get("claim"), dict) else None
        return "json", data, claim, _extract_scope_files(data.get("scope"))

    fields = _extract_from_markdown(raw)
    claim: dict[str, Any] | None = None
    m = _MD_CLAIM_RE.search(raw)
    if m:
        try:
            parsed = json.loads(m.group(1))
            if isinstance(parsed, dict):
                claim = parsed
        except json.JSONDecodeError:
            claim = None
    return "markdown", raw, claim, _extract_scope_files(fields.get("scope"))


def _write_claim(target: Path, fmt: str, container: Any, new_claim: dict[str, Any]) -> None:
    if fmt == "json":
        container["claim"] = new_claim
        atomic_write_json(target, container)
        return
    block = f"<!-- mallet-claim: {json.dumps(new_claim, sort_keys=True)} -->"
    if _MD_CLAIM_RE.search(container):
        updated = _MD_CLAIM_RE.sub(lambda _m: block, container, count=1)
    else:
        sep = "\n" if container.endswith("\n") else "\n\n"
        updated = f"{container}{sep}{block}\n"
    atomic_write_text(target, updated)


def _classify_queue_state(
    raw_status: str | None,
    claim: dict[str, Any] | None,
    top_pr_url: str | None = None,
    now: dt.datetime | None = None,
) -> str:
    norm_status = (raw_status or "").strip().lower()
    if norm_status in CLOSED_ISSUE_STATUSES:
        return "closed"

    pr_url = ""
    if isinstance(claim, dict) and claim.get("pr_url"):
        pr_url = str(claim["pr_url"]).strip()
    elif top_pr_url:
        pr_url = str(top_pr_url).strip()
    if pr_url:
        return "pr_linked"

    if isinstance(claim, dict) and claim.get("claimed_by") and str(claim["claimed_by"]).strip():
        check_now = now or dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
        expires_dt = _parse_iso_utc(claim.get("lease_expires_at"))
        if expires_dt is not None and expires_dt > check_now:
            return "lease_active"
        return "lease_expired"

    return "unclaimed"


def _scope_matches_paths(scope_files: list[str], norm_paths: list[str]) -> bool:
    if not scope_files:
        return False
    for sf in scope_files:
        for pref in norm_paths:
            if sf == pref or sf.startswith(pref + "/") or _match_pattern(sf, pref):
                return True
    return False


def compute_fingerprint(lens: str, scope: list[str], title: str) -> str:
    """Compute a deterministic canonical issue fingerprint (<lens>-<sha256[:12]>)."""
    norm_lens = re.sub(r"[^a-z0-9-]+", "-", lens.strip().lower()).strip("-") or "issue"
    norm_scope = sorted({_normalize_scope_path(s) for s in scope if _normalize_scope_path(s)})
    norm_title = re.sub(r"\s+", " ", title.strip().lower())
    payload = f"{norm_lens}|{'|'.join(norm_scope)}|{norm_title}".encode("utf-8")
    digest = hashlib.sha256(payload).hexdigest()[:12]
    return f"{norm_lens}-{digest}"
