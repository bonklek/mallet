"""Multiplayer issue validator, semantic overlap detector, forge/PR bridge, claim-lease manager, and issue-cap gate."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from .forge_sync import normalize_forge_issues, normalize_open_prs
from .ambition_policy import (
    meets_blast_radius_floor,
    resolve_ambition_policy,
)
from .git_audit import (
    _match_pattern,
    atomic_write_json,
    atomic_write_text,
    load_config,
    resolve_repo_root,
    resolve_state_dir,
    state_lock,
    utc_now_iso,
)
from .redact import redact_text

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
    raw = path.read_text(encoding="utf-8")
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


def _scan_existing_issues(
    fingerprint: str,
    lens: str,
    scope_files: set[str],
    target_path: Path,
    search_dirs: list[Path],
    forge_json: Path | None = None,
) -> tuple[list[str], list[dict[str, Any]]]:
    duplicates: list[str] = []
    semantic_overlaps: list[dict[str, Any]] = []
    target_resolved = target_path.resolve()
    seen_files: set[Path] = set()
    norm_lens = lens.strip().lower()

    for directory in search_dirs:
        if not directory.is_dir():
            continue
        for candidate in sorted(directory.rglob("*")):
            if not candidate.is_file():
                continue
            if candidate.suffix.lower() not in (".md", ".markdown", ".json"):
                continue
            cand_resolved = candidate.resolve()
            if cand_resolved == target_resolved or cand_resolved in seen_files:
                continue
            seen_files.add(cand_resolved)
            try:
                fmt, container, claim, _ = _read_claim_and_scope(candidate)
                if fmt == "json" and isinstance(container, dict):
                    fields = _extract_from_json(container)
                    raw_status = str(container.get("status") or fields.get("status") or "open").strip().lower()
                    top_pr_url = str(container.get("pr_url") or "").strip() or None
                elif fmt == "markdown" and isinstance(container, str):
                    fields = _extract_from_markdown(container)
                    raw_status = _extract_scalar_str(fields.get("status")).lower() or "open"
                    top_pr_url = None
                else:
                    _, fields = parse_issue_file(candidate)
                    raw_status = "open"
                    top_pr_url = None
            except Exception:
                continue

            other_fp = _extract_scalar_str(fields.get("fingerprint"))
            if fingerprint and other_fp and other_fp.lower() == fingerprint.lower():
                duplicates.append(str(candidate))
                continue

            queue_state = _classify_queue_state(raw_status, claim, top_pr_url=top_pr_url)
            if queue_state in ("closed", "pr_linked"):
                continue

            other_lens = _extract_scalar_str(fields.get("lens")).lower()
            other_scope = _extract_scope_files(fields.get("scope"))
            if norm_lens and other_lens == norm_lens and scope_files and other_scope:
                shared = sorted(scope_files & other_scope)
                if shared:
                    semantic_overlaps.append(
                        {
                            "source": "local",
                            "path": str(candidate),
                            "lens": other_lens,
                            "overlapping_scope": shared,
                            "other_fingerprint": other_fp,
                        }
                    )

    if forge_json is not None:
        for item in _load_forge_issues(forge_json):
            ref = str(item.get("url") or f"forge#{item.get('number', '?')}")
            fields = _extract_forge_issue_fields(item)
            other_fp = _extract_scalar_str(fields.get("fingerprint"))
            if fingerprint and other_fp and other_fp.lower() == fingerprint.lower():
                duplicates.append(ref)
                continue
            forge_claim: dict[str, Any] | None = item.get("claim") if isinstance(item.get("claim"), dict) else None
            if forge_claim is None and item.get("body"):
                m = _MD_CLAIM_RE.search(str(item["body"]))
                if m:
                    try:
                        parsed = json.loads(m.group(1))
                        if isinstance(parsed, dict):
                            forge_claim = parsed
                    except json.JSONDecodeError:
                        forge_claim = None
            forge_status = str(item.get("state") or item.get("status") or "open").strip().lower()
            forge_pr_url = str(item.get("pr_url") or "").strip() or None
            if _classify_queue_state(forge_status, forge_claim, top_pr_url=forge_pr_url) in ("closed", "pr_linked"):
                continue
            other_lens = _extract_scalar_str(fields.get("lens")).lower()
            other_scope = _extract_scope_files(fields.get("scope"))
            if norm_lens and other_lens == norm_lens and scope_files and other_scope:
                shared = sorted(scope_files & other_scope)
                if shared:
                    semantic_overlaps.append(
                        {
                            "source": "forge",
                            "path": ref,
                            "number": item.get("number"),
                            "title": item.get("title"),
                            "lens": other_lens,
                            "overlapping_scope": shared,
                            "other_fingerprint": other_fp,
                        }
                    )

    return duplicates, semantic_overlaps


def validate_issue(
    issue_file: Path,
    repo: Path | None = None,
    issues_dir: Path | None = None,
    state_dir: Path | None = None,
    forge_json: Path | None = None,
    prs_json: Path | None = None,
    min_impact_tier: str | None = None,
) -> dict[str, Any]:
    target = issue_file.resolve()
    if not target.is_file():
        raise FileNotFoundError(f"Issue file not found: {issue_file}")

    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    cfg = load_config(root, state_dir=resolved_state)

    try:
        fmt, fields = parse_issue_file(target)
    except Exception as exc:
        return {
            "valid": False,
            "path": str(target),
            "format": "unknown",
            "missing_fields": [label for _, label in REQUIRED_FIELDS],
            "empty_fields": [],
            "duplicate_fingerprints": [],
            "semantic_overlaps": [],
            "pr_collisions": [],
            "errors": [f"Failed to parse issue file: {exc}"],
        }

    missing_fields: list[str] = []
    empty_fields: list[str] = []
    errors: list[str] = []

    for canon_key, display_label in REQUIRED_FIELDS:
        if canon_key not in fields:
            missing_fields.append(display_label)
            errors.append(f"Missing required field: {display_label}")
        elif not _is_non_empty(fields[canon_key]):
            empty_fields.append(display_label)
            errors.append(f"Required field is empty: {display_label}")

    fingerprint = _extract_scalar_str(fields.get("fingerprint"))
    if "fingerprint" in fields and fingerprint and len(fingerprint) < 8:
        errors.append(f"Fingerprint must be at least 8 characters long, got {len(fingerprint)}.")

    lens = _extract_scalar_str(fields.get("lens"))
    scope_files = _extract_scope_files(fields.get("scope"))
    impact_tier = _extract_scalar_str(fields.get("impact_tier")).lower()
    blast_radius = _extract_scalar_str(fields.get("blast_radius")).lower()
    expected_reward = _extract_scalar_str(fields.get("expected_reward"))
    campaign_id = _extract_scalar_str(fields.get("campaign_id"))

    if impact_tier and impact_tier not in _IMPACT_TIER_RANK:
        errors.append(f"Invalid impact_tier {impact_tier!r}; expected one of {VALID_IMPACT_TIERS}.")
    if blast_radius and blast_radius not in VALID_BLAST_RADII:
        errors.append(f"Invalid blast_radius {blast_radius!r}; expected one of {VALID_BLAST_RADII}.")

    policy = resolve_ambition_policy(cfg, paths=scope_files or None)
    effective_min_impact = (
        min_impact_tier
        if min_impact_tier is not None
        else str(cfg.get("min_impact_tier") or policy["min_impact_tier"] or "incremental")
    ).strip().lower()
    if effective_min_impact not in _IMPACT_TIER_RANK:
        raise ValueError(
            f"Invalid min_impact_tier {effective_min_impact!r}; expected one of {VALID_IMPACT_TIERS}."
        )

    too_marginal = False
    effective_issue_tier = impact_tier or "incremental"
    if (
        effective_issue_tier in _IMPACT_TIER_RANK
        and _IMPACT_TIER_RANK[effective_issue_tier] < _IMPACT_TIER_RANK[effective_min_impact]
    ):
        too_marginal = True
        errors.append(
            f"ISSUE_TOO_MARGINAL: impact_tier '{effective_issue_tier}' is below floor "
            f"'{effective_min_impact}'. Consolidate related findings or escalate into a structural AREA "
            "via `skills/mallet-autocritique/SKILL.md` and `mallet campaign init`."
        )
    effective_issue_br = blast_radius or "file"
    if not meets_blast_radius_floor(effective_issue_br, policy["min_blast_radius"]):
        too_marginal = True
        errors.append(
            f"ISSUE_BLAST_RADIUS_TOO_NARROW: blast_radius '{effective_issue_br}' is below policy floor "
            f"'{policy['min_blast_radius']}' (tier={policy['tier']})."
        )

    search_dirs: list[Path] = []
    if issues_dir is not None:
        search_dirs.append(issues_dir.resolve())
    search_dirs.append(resolved_state / "issues")
    if target.parent not in search_dirs and target.parent.name == "issues":
        search_dirs.append(target.parent)

    duplicates, semantic_overlaps = _scan_existing_issues(
        fingerprint=fingerprint,
        lens=lens,
        scope_files=scope_files,
        target_path=target,
        search_dirs=search_dirs,
        forge_json=forge_json,
    )
    if duplicates:
        errors.append(
            f"Duplicate fingerprint '{fingerprint}' found in: {', '.join(duplicates)}"
        )
    if semantic_overlaps:
        for ov in semantic_overlaps:
            errors.append(
                f"Semantic overlap with {ov['path']}: same lens '{ov['lens']}' "
                f"and overlapping scope {ov['overlapping_scope']}"
            )

    pr_collisions = _find_pr_collisions(scope_files, prs_json)
    if pr_collisions:
        for col in pr_collisions:
            ref = col.get("url") or f"PR#{col.get('number')}"
            errors.append(
                f"OPEN_PR_COLLISION with {ref}: overlapping files {col['overlapping_files']}"
            )

    return {
        "valid": len(errors) == 0,
        "status": "ISSUE_TOO_MARGINAL" if too_marginal else ("OK" if len(errors) == 0 else "INVALID"),
        "too_marginal": too_marginal,
        "path": str(target),
        "format": fmt,
        "lens": lens,
        "impact_tier": impact_tier or None,
        "min_impact_tier": effective_min_impact,
        "blast_radius": blast_radius or None,
        "expected_reward": expected_reward or None,
        "campaign_id": campaign_id or None,
        "scope_files": sorted(scope_files),
        "fingerprint": fingerprint,
        "missing_fields": missing_fields,
        "empty_fields": empty_fields,
        "duplicate_fingerprints": duplicates,
        "semantic_overlaps": semantic_overlaps,
        "pr_collisions": pr_collisions,
        "errors": errors,
    }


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


_MD_CLAIM_RE = re.compile(r"<!--\s*mallet-claim:\s*(\{.*?\})\s*-->", re.DOTALL)


def _read_claim_and_scope(target: Path) -> tuple[str, Any, dict[str, Any] | None, set[str]]:
    """Return (fmt, raw_obj_or_text, existing_claim, scope_files) for JSON or Markdown issue."""
    raw = target.read_text(encoding="utf-8")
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


def claim_issue(
    issue_file: Path,
    worker: str,
    lease_minutes: int = 60,
    prs_json: Path | None = None,
    force_expired: bool = False,
    repo: Path | None = None,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    norm_worker = worker.strip()
    if not norm_worker:
        raise ValueError("--worker ID must be non-empty.")
    if lease_minutes < 1:
        raise ValueError("--lease-minutes must be >= 1.")

    target = issue_file.resolve()
    if not target.is_file():
        raise FileNotFoundError(f"Issue file not found: {issue_file}")

    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)

    with state_lock(resolved_state, "issues"):
        fmt, container, existing_claim, scope_files = _read_claim_and_scope(target)

        if fmt == "json" and isinstance(container, dict):
            raw_status = str(container.get("status") or "open").strip().lower()
            top_pr_url = str(container.get("pr_url") or "").strip() or None
        elif fmt == "markdown" and isinstance(container, str):
            md_fields = _extract_from_markdown(container)
            raw_status = _extract_scalar_str(md_fields.get("status")).lower() or "open"
            top_pr_url = None
        else:
            raw_status = "open"
            top_pr_url = None

        current_state = _classify_queue_state(raw_status, existing_claim, top_pr_url=top_pr_url)
        if current_state == "closed":
            return {
                "ok": False,
                "status": "ISSUE_CLOSED",
                "path": str(target),
                "worker": norm_worker,
                "claim": existing_claim,
            }
        if current_state == "pr_linked":
            return {
                "ok": False,
                "status": "ALREADY_PR_LINKED",
                "path": str(target),
                "worker": norm_worker,
                "claim": existing_claim,
            }

        pr_collisions = _find_pr_collisions(scope_files, prs_json)
        if pr_collisions:
            return {
                "ok": False,
                "status": "OPEN_PR_COLLISION",
                "path": str(target),
                "worker": norm_worker,
                "pr_collisions": pr_collisions,
            }

        now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
        history: list[dict[str, Any]] = []
        if isinstance(existing_claim, dict):
            if isinstance(existing_claim.get("claim_history"), list):
                history = list(existing_claim["claim_history"])
            if existing_claim.get("claimed_by"):
                holder = str(existing_claim["claimed_by"]).strip()
                expires_dt = _parse_iso_utc(existing_claim.get("lease_expires_at"))
                is_expired = expires_dt is None or expires_dt <= now
                # Active unexpired leases held by another worker ALWAYS fail with LEASE_HELD
                if holder != norm_worker and not is_expired:
                    return {
                        "ok": False,
                        "status": "LEASE_HELD",
                        "path": str(target),
                        "worker": norm_worker,
                        "claim": existing_claim,
                    }
                if holder != norm_worker and is_expired:
                    history.append(
                        {
                            "claimed_by": holder,
                            "claimed_at": existing_claim.get("claimed_at"),
                            "lease_expires_at": existing_claim.get("lease_expires_at"),
                            "expired_reclaimed_by": norm_worker,
                            "reclaimed_at": now.isoformat().replace("+00:00", "Z"),
                            "force_expired": bool(force_expired),
                        }
                    )

        expires_at = (now + dt.timedelta(minutes=lease_minutes)).isoformat().replace("+00:00", "Z")
        new_claim: dict[str, Any] = {
            "claimed_by": norm_worker,
            "claimed_at": now.isoformat().replace("+00:00", "Z"),
            "lease_expires_at": expires_at,
            "pr_url": None,
        }
        if history:
            new_claim["claim_history"] = history
        _write_claim(target, fmt, container, new_claim)

    return {
        "ok": True,
        "status": "CLAIMED",
        "format": fmt,
        "path": str(target),
        "worker": norm_worker,
        "claim": new_claim,
    }


def release_issue(
    issue_file: Path,
    worker: str,
    pr_url: str | None = None,
    repo: Path | None = None,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    norm_worker = worker.strip()
    if not norm_worker:
        raise ValueError("--worker ID must be non-empty.")

    norm_pr_url = pr_url.strip() if (pr_url and pr_url.strip()) else None

    target = issue_file.resolve()
    if not target.is_file():
        raise FileNotFoundError(f"Issue file not found: {issue_file}")

    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)

    with state_lock(resolved_state, "issues"):
        fmt, container, existing_claim, _ = _read_claim_and_scope(target)

        history: list[dict[str, Any]] = []
        prior_entry: dict[str, Any] | None = None
        if isinstance(existing_claim, dict):
            if isinstance(existing_claim.get("claim_history"), list):
                history = list(existing_claim["claim_history"])
            if existing_claim.get("claimed_by"):
                holder = str(existing_claim["claimed_by"]).strip()
                if holder != norm_worker:
                    return {
                        "ok": False,
                        "status": "LEASE_HELD_BY_OTHER",
                        "path": str(target),
                        "worker": norm_worker,
                        "claim": existing_claim,
                    }
                prior_entry = {
                    "claimed_by": holder,
                    "claimed_at": existing_claim.get("claimed_at"),
                    "lease_expires_at": existing_claim.get("lease_expires_at"),
                }

        released_at = utc_now_iso()
        if prior_entry is not None:
            prior_entry["released_at"] = released_at
            prior_entry["released_by"] = norm_worker
            if norm_pr_url:
                prior_entry["pr_url"] = norm_pr_url
            history.append(prior_entry)

        released_claim: dict[str, Any] = {
            "claimed_by": None,
            "claimed_at": None,
            "lease_expires_at": None,
            "released_by": norm_worker,
            "released_at": released_at,
            "pr_url": norm_pr_url,
            "claim_history": history,
        }
        _write_claim(target, fmt, container, released_claim)

    return {
        "ok": True,
        "status": "RELEASED",
        "format": fmt,
        "path": str(target),
        "worker": norm_worker,
        "pr_url": norm_pr_url,
        "released_at": released_at,
        "claim": released_claim,
    }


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


def _inspect_local_issue(
    path: Path,
    root: Path,
    prs: list[dict[str, Any]],
    now: dt.datetime,
) -> dict[str, Any]:
    try:
        fmt, container, claim, scope_files = _read_claim_and_scope(path)
    except Exception:
        fmt, container, claim, scope_files = "unknown", {}, None, set()

    if fmt == "json" and isinstance(container, dict):
        fields = _extract_from_json(container)
        raw_status = str(container.get("status") or fields.get("status") or "open").strip().lower()
        top_pr_url = str(container.get("pr_url") or "").strip() or None
        title = str(container.get("title") or fields.get("title") or path.stem)
        priority = str(container.get("priority") or fields.get("priority") or "").strip().upper()
    elif fmt == "markdown" and isinstance(container, str):
        fields = _extract_from_markdown(container)
        raw_status = _extract_scalar_str(fields.get("status")).lower() or "open"
        top_pr_url = None
        title = _extract_scalar_str(fields.get("title")) or path.stem
        priority = _extract_scalar_str(fields.get("priority")).upper()
    else:
        fields = {}
        raw_status = "open"
        top_pr_url = None
        title = path.stem
        priority = ""

    queue_state = _classify_queue_state(raw_status, claim, top_pr_url=top_pr_url, now=now)
    pr_collisions = _find_pr_collisions_from_list(scope_files, prs)
    open_pr_collision = bool(pr_collisions)
    claimable = queue_state in ("unclaimed", "lease_expired") and not open_pr_collision

    try:
        rel_path = path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        rel_path = str(path.resolve())

    claimed_by = (
        str(claim["claimed_by"]).strip()
        if isinstance(claim, dict) and claim.get("claimed_by") and str(claim["claimed_by"]).strip()
        else None
    )
    pr_url = (
        str(claim["pr_url"]).strip()
        if isinstance(claim, dict) and claim.get("pr_url") and str(claim["pr_url"]).strip()
        else top_pr_url
    )

    return {
        "source": "local",
        "path": rel_path,
        "abs_path": str(path.resolve()),
        "format": fmt,
        "title": title,
        "lens": _extract_scalar_str(fields.get("lens")),
        "priority": priority,
        "impact_tier": _extract_scalar_str(fields.get("impact_tier")).lower() or None,
        "blast_radius": _extract_scalar_str(fields.get("blast_radius")).lower() or None,
        "expected_reward": _extract_scalar_str(fields.get("expected_reward")) or None,
        "campaign_id": _extract_scalar_str(fields.get("campaign_id")) or None,
        "fingerprint": _extract_scalar_str(fields.get("fingerprint")),
        "scope_files": sorted(scope_files),
        "issue_status": raw_status,
        "queue_state": queue_state,
        "claimable": claimable,
        "open_pr_collision": open_pr_collision,
        "pr_collisions": pr_collisions,
        "claimed_by": claimed_by,
        "lease_expires_at": claim.get("lease_expires_at") if isinstance(claim, dict) else None,
        "pr_url": pr_url,
    }


def _inspect_forge_issue(
    item: dict[str, Any],
    prs: list[dict[str, Any]],
    now: dt.datetime,
) -> dict[str, Any]:
    ref = str(item.get("url") or f"forge#{item.get('number', '?')}")
    body = str(item.get("body") or "")
    fields = _extract_forge_issue_fields(item)
    scope_files = _extract_scope_files(fields.get("scope"))

    claim: dict[str, Any] | None = item.get("claim") if isinstance(item.get("claim"), dict) else None
    if claim is None and body:
        m = _MD_CLAIM_RE.search(body)
        if m:
            try:
                parsed = json.loads(m.group(1))
                if isinstance(parsed, dict):
                    claim = parsed
            except json.JSONDecodeError:
                claim = None

    raw_status = str(item.get("state") or item.get("status") or "open").strip().lower()
    top_pr_url = str(item.get("pr_url") or "").strip() or None
    queue_state = _classify_queue_state(raw_status, claim, top_pr_url=top_pr_url, now=now)
    pr_collisions = _find_pr_collisions_from_list(scope_files, prs)
    open_pr_collision = bool(pr_collisions)
    claimable = queue_state in ("unclaimed", "lease_expired") and not open_pr_collision

    claimed_by = (
        str(claim["claimed_by"]).strip()
        if isinstance(claim, dict) and claim.get("claimed_by") and str(claim["claimed_by"]).strip()
        else None
    )
    pr_url = (
        str(claim["pr_url"]).strip()
        if isinstance(claim, dict) and claim.get("pr_url") and str(claim["pr_url"]).strip()
        else top_pr_url
    )

    return {
        "source": "forge",
        "tracker": str(item.get("tracker") or "github"),
        "path": ref,
        "abs_path": None,
        "number": item.get("number"),
        "format": "forge",
        "title": str(item.get("title") or ref),
        "lens": _extract_scalar_str(fields.get("lens")),
        "priority": _extract_scalar_str(fields.get("priority")).upper()
        or str(item.get("priority") or "").strip().upper(),
        "impact_tier": _extract_scalar_str(fields.get("impact_tier")).lower()
        or str(item.get("impact_tier") or "").strip().lower()
        or None,
        "blast_radius": _extract_scalar_str(fields.get("blast_radius")).lower() or None,
        "expected_reward": _extract_scalar_str(fields.get("expected_reward")) or None,
        "campaign_id": _extract_scalar_str(fields.get("campaign_id")) or None,
        "fingerprint": _extract_scalar_str(fields.get("fingerprint")),
        "scope_files": sorted(scope_files),
        "issue_status": raw_status,
        "queue_state": queue_state,
        "claimable": claimable,
        "open_pr_collision": open_pr_collision,
        "pr_collisions": pr_collisions,
        "claimed_by": claimed_by,
        "lease_expires_at": claim.get("lease_expires_at") if isinstance(claim, dict) else None,
        "pr_url": pr_url,
    }


def _scope_matches_paths(scope_files: list[str], norm_paths: list[str]) -> bool:
    if not scope_files:
        return False
    for sf in scope_files:
        for pref in norm_paths:
            if sf == pref or sf.startswith(pref + "/") or _match_pattern(sf, pref):
                return True
    return False


def list_issues(
    repo: Path | None = None,
    state_dir: Path | None = None,
    forge_json: Path | None = None,
    prs_json: Path | None = None,
    paths: list[str] | None = None,
    issues_dir: Path | None = None,
) -> dict[str, Any]:
    """Classify local and forge issues into a deterministic claimable queue."""
    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    prs = _load_prs_json(prs_json) if prs_json is not None else []
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)

    items: list[dict[str, Any]] = []
    target_dir = issues_dir.resolve() if issues_dir is not None else (resolved_state / "issues")
    if target_dir.is_dir():
        for candidate in sorted(target_dir.rglob("*")):
            if not candidate.is_file() or candidate.suffix.lower() not in (".md", ".markdown", ".json"):
                continue
            items.append(_inspect_local_issue(candidate, root=root, prs=prs, now=now))

    if forge_json is not None:
        for forge_item in _load_forge_issues(forge_json):
            items.append(_inspect_forge_issue(forge_item, prs=prs, now=now))

    if paths:
        norm_paths = [p for raw in paths if (p := _normalize_scope_path(raw))]
        if norm_paths:
            items = [it for it in items if _scope_matches_paths(it.get("scope_files", []), norm_paths)]

    items.sort(
        key=lambda x: (
            0 if x["claimable"] else 1,
            _QUEUE_STATE_ORDER.get(x["queue_state"], 99),
            _IMPACT_TIER_ORDER.get(str(x.get("impact_tier") or "").lower(), 3),
            _PRIORITY_ORDER.get(x["priority"].lower(), 99),
            x["path"],
        )
    )

    counts = {state: 0 for state in _QUEUE_STATE_ORDER}
    for item in items:
        counts[item["queue_state"]] = counts.get(item["queue_state"], 0) + 1

    claimable = [item for item in items if item["claimable"]]
    open_count = sum(1 for item in items if item["queue_state"] not in ("closed", "pr_linked"))

    return {
        "repo": str(root),
        "total_count": len(items),
        "open_count": open_count,
        "claimable_count": len(claimable),
        "counts": counts,
        "claimable": claimable,
        "issues": items,
    }


def check_issue_budget(
    repo: Path | None = None,
    max_open: int | None = None,
    open_count: int | None = None,
    issues_dir: Path | None = None,
    state_dir: Path | None = None,
    forge_json: Path | None = None,
) -> dict[str, Any]:
    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    cfg = load_config(root, state_dir=resolved_state)

    resolved_max = max_open if max_open is not None else int(cfg.get("max_open_issues", 15))
    if resolved_max < 0:
        raise ValueError("max_open must be >= 0.")

    excluded_count = 0
    if open_count is not None:
        resolved_open = open_count
        source = "explicit"
    elif forge_json is not None:
        now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
        forge_items = _load_forge_issues(forge_json)
        inspected = [_inspect_forge_issue(it, prs=[], now=now) for it in forge_items]
        resolved_open = sum(1 for it in inspected if it["queue_state"] not in ("closed", "pr_linked"))
        excluded_count = len(inspected) - resolved_open
        source = f"forge_json:{forge_json.resolve()}"
    else:
        now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
        target_dir = issues_dir.resolve() if issues_dir is not None else (resolved_state / "issues")
        resolved_open = 0
        if target_dir.is_dir():
            for p in sorted(target_dir.rglob("*")):
                if not p.is_file() or p.suffix.lower() not in (".md", ".markdown", ".json"):
                    continue
                info = _inspect_local_issue(p, root=root, prs=[], now=now)
                if info["queue_state"] in ("closed", "pr_linked"):
                    excluded_count += 1
                else:
                    resolved_open += 1
        source = str(target_dir)

    cap_reached = resolved_open >= resolved_max
    return {
        "ok": not cap_reached,
        "status": "ISSUE_CAP_REACHED" if cap_reached else "OK",
        "open_count": resolved_open,
        "excluded_count": excluded_count,
        "max_open": resolved_max,
        "remaining": max(0, resolved_max - resolved_open),
        "source": source,
    }


def compute_fingerprint(lens: str, scope: list[str], title: str) -> str:
    """Compute a deterministic canonical issue fingerprint (<lens>-<sha256[:12]>)."""
    norm_lens = re.sub(r"[^a-z0-9-]+", "-", lens.strip().lower()).strip("-") or "issue"
    norm_scope = sorted({_normalize_scope_path(s) for s in scope if _normalize_scope_path(s)})
    norm_title = re.sub(r"\s+", " ", title.strip().lower())
    payload = f"{norm_lens}|{'|'.join(norm_scope)}|{norm_title}".encode("utf-8")
    digest = hashlib.sha256(payload).hexdigest()[:12]
    return f"{norm_lens}-{digest}"


def create_issue(
    lens: str,
    title: str,
    scope: list[str],
    evidence: str,
    acceptance_criteria: str | list[str],
    verification_command: str,
    priority: str = "P1",
    evidence_type: str = "repro_test",
    out_of_scope: str | None = None,
    output: Path | None = None,
    fmt: str = "json",
    repo: Path | None = None,
    state_dir: Path | None = None,
    forge_json: Path | None = None,
    prs_json: Path | None = None,
    ignore_budget: bool = False,
    impact_tier: str = "major",
    blast_radius: str | None = None,
    expected_reward: str | None = None,
    campaign_id: str | None = None,
    min_impact_tier: str | None = None,
) -> dict[str, Any]:
    """Deterministically scaffold a schema-valid issue with duplicate/overlap and impact-floor protection."""
    norm_lens = lens.strip()
    norm_title = title.strip()
    norm_scope = sorted({_normalize_scope_path(s) for s in scope if _normalize_scope_path(s)})
    norm_evidence = evidence.strip()
    norm_verify = verification_command.strip()
    norm_priority = priority.strip().upper()
    norm_fmt = fmt.strip().lower()
    norm_evidence_type = (evidence_type or "repro_test").strip()
    norm_impact_tier = (impact_tier or "major").strip().lower()
    norm_blast_radius = blast_radius.strip().lower() if (blast_radius and blast_radius.strip()) else None
    norm_expected_reward = expected_reward.strip() if (expected_reward and expected_reward.strip()) else None
    norm_campaign_id = campaign_id.strip() if (campaign_id and campaign_id.strip()) else None

    if not norm_lens:
        raise ValueError("lens must be non-empty.")
    if not norm_title:
        raise ValueError("title must be non-empty.")
    if not norm_scope:
        raise ValueError("scope must include at least one non-empty file or path.")
    if not norm_evidence:
        raise ValueError("evidence must be non-empty.")
    if not norm_verify:
        raise ValueError("verification_command must be non-empty.")
    if norm_priority not in ("P0", "P1", "P2", "P3"):
        raise ValueError(f"Invalid priority {priority!r}; expected one of P0, P1, P2, P3.")
    if norm_fmt not in ("json", "markdown"):
        raise ValueError(f"Invalid fmt {fmt!r}; expected 'json' or 'markdown'.")
    if norm_impact_tier not in _IMPACT_TIER_RANK:
        raise ValueError(f"Invalid impact_tier {impact_tier!r}; expected one of {VALID_IMPACT_TIERS}.")
    if norm_blast_radius is not None and norm_blast_radius not in VALID_BLAST_RADII:
        raise ValueError(f"Invalid blast_radius {blast_radius!r}; expected one of {VALID_BLAST_RADII}.")

    if isinstance(acceptance_criteria, list):
        norm_acceptance: str | list[str] = [a.strip() for a in acceptance_criteria if str(a).strip()]
        if not norm_acceptance:
            raise ValueError("acceptance_criteria must be non-empty.")
    else:
        norm_acceptance = str(acceptance_criteria).strip()
        if not norm_acceptance:
            raise ValueError("acceptance_criteria must be non-empty.")

    redaction_counts: dict[str, int] = {}

    def _scrub(text: str) -> str:
        cleaned, hits = redact_text(text)
        for item in hits:
            kind = str(item["kind"])
            redaction_counts[kind] = redaction_counts.get(kind, 0) + int(item["count"])
        return cleaned

    norm_evidence = _scrub(norm_evidence)
    if isinstance(norm_acceptance, list):
        norm_acceptance = [_scrub(a) for a in norm_acceptance]
    else:
        norm_acceptance = _scrub(norm_acceptance)
    norm_out_of_scope = _scrub(out_of_scope.strip()) if (out_of_scope and out_of_scope.strip()) else None
    redactions = [
        {"kind": kind, "count": count}
        for kind, count in sorted(redaction_counts.items())
        if count > 0
    ]

    fingerprint = compute_fingerprint(norm_lens, norm_scope, norm_title)
    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    cfg = load_config(root, state_dir=resolved_state)
    policy = resolve_ambition_policy(cfg, paths=norm_scope or None)
    effective_min_impact = (
        min_impact_tier
        if min_impact_tier is not None
        else str(cfg.get("min_impact_tier") or policy["min_impact_tier"] or "incremental")
    ).strip().lower()
    if effective_min_impact not in _IMPACT_TIER_RANK:
        raise ValueError(
            f"Invalid min_impact_tier {effective_min_impact!r}; expected one of {VALID_IMPACT_TIERS}."
        )

    if output is not None:
        target_path = output.resolve()
    else:
        ext = ".json" if norm_fmt == "json" else ".md"
        target_path = (resolved_state / "issues" / f"{fingerprint}{ext}").resolve()

    if _IMPACT_TIER_RANK[norm_impact_tier] < _IMPACT_TIER_RANK[effective_min_impact]:
        return {
            "ok": False,
            "status": "ISSUE_TOO_MARGINAL",
            "fingerprint": fingerprint,
            "path": str(target_path),
            "impact_tier": norm_impact_tier,
            "min_impact_tier": effective_min_impact,
            "errors": [
                f"ISSUE_TOO_MARGINAL: impact_tier '{norm_impact_tier}' is below floor "
                f"'{effective_min_impact}'. Consolidate related findings or escalate into a structural AREA "
                "via `skills/mallet-autocritique/SKILL.md` and `mallet campaign init`."
            ],
        }
    if not meets_blast_radius_floor(norm_blast_radius, policy["min_blast_radius"]):
        return {
            "ok": False,
            "status": "ISSUE_BLAST_RADIUS_TOO_NARROW",
            "fingerprint": fingerprint,
            "path": str(target_path),
            "blast_radius": norm_blast_radius,
            "min_blast_radius": policy["min_blast_radius"],
            "errors": [
                f"ISSUE_BLAST_RADIUS_TOO_NARROW: blast_radius '{norm_blast_radius}' is below policy floor "
                f"'{policy['min_blast_radius']}' (tier={policy['tier']})."
            ],
        }

    with state_lock(resolved_state, "issues"):
        if not ignore_budget:
            budget = check_issue_budget(
                repo=root,
                state_dir=resolved_state,
                forge_json=forge_json,
            )
            if not budget["ok"]:
                return {
                    "ok": False,
                    "status": "ISSUE_CAP_REACHED",
                    "fingerprint": fingerprint,
                    "path": str(target_path),
                    "budget": budget,
                    "errors": [
                        f"ISSUE_CAP_REACHED: {budget['open_count']}/{budget['max_open']} open issues. "
                        "Close/link existing issues or pass --ignore-budget to override."
                    ],
                }

        search_dirs = [resolved_state / "issues"]
        if target_path.parent not in search_dirs:
            search_dirs.append(target_path.parent)

        duplicates, semantic_overlaps = _scan_existing_issues(
            fingerprint=fingerprint,
            lens=norm_lens,
            scope_files=set(norm_scope),
            target_path=target_path,
            search_dirs=search_dirs,
            forge_json=forge_json,
        )
        if target_path.exists():
            duplicates = [str(target_path), *duplicates]

        pr_collisions = _find_pr_collisions(set(norm_scope), prs_json)
        errors: list[str] = []
        if duplicates:
            errors.append(f"Duplicate fingerprint '{fingerprint}' found in: {', '.join(duplicates)}")
        for ov in semantic_overlaps:
            errors.append(
                f"Semantic overlap with {ov['path']}: same lens '{ov['lens']}' "
                f"and overlapping scope {ov['overlapping_scope']}"
            )
        for col in pr_collisions:
            ref = col.get("url") or f"PR#{col.get('number')}"
            errors.append(f"OPEN_PR_COLLISION with {ref}: overlapping files {col['overlapping_files']}")

        if errors:
            return {
                "ok": False,
                "status": "DUPLICATE_OR_OVERLAP",
                "fingerprint": fingerprint,
                "path": str(target_path),
                "duplicate_fingerprints": duplicates,
                "semantic_overlaps": semantic_overlaps,
                "pr_collisions": pr_collisions,
                "errors": errors,
            }

        if norm_fmt == "json":
            doc: dict[str, Any] = {
                "version": 1,
                "title": norm_title,
                "lens": norm_lens,
                "priority": norm_priority,
                "impact_tier": norm_impact_tier,
                "status": "open",
                "scope": norm_scope,
                "evidence": norm_evidence,
                "evidence_type": norm_evidence_type,
                "acceptance_criteria": norm_acceptance,
                "verification_command": norm_verify,
                "fingerprint": fingerprint,
            }
            if norm_blast_radius is not None:
                doc["blast_radius"] = norm_blast_radius
            if norm_expected_reward is not None:
                doc["expected_reward"] = norm_expected_reward
            if norm_campaign_id is not None:
                doc["campaign_id"] = norm_campaign_id
            if norm_out_of_scope is not None:
                doc["out_of_scope"] = norm_out_of_scope
            atomic_write_json(target_path, doc)
        else:
            acc_lines = (
                "\n".join(f"- {item}" for item in norm_acceptance)
                if isinstance(norm_acceptance, list)
                else norm_acceptance
            )
            md_parts = [
                f"# {norm_title}",
                "",
                f"Title: {norm_title}",
                f"Lens: {norm_lens}",
                f"Priority: {norm_priority}",
                f"Impact Tier: {norm_impact_tier}",
                "Status: open",
                f"Evidence Type: {norm_evidence_type}",
                f"Fingerprint: {fingerprint}",
            ]
            if norm_blast_radius is not None:
                md_parts.append(f"Blast Radius: {norm_blast_radius}")
            if norm_expected_reward is not None:
                md_parts.append(f"Expected Reward: {norm_expected_reward}")
            if norm_campaign_id is not None:
                md_parts.append(f"Campaign ID: {norm_campaign_id}")
            md_parts.extend(
                [
                    "",
                    "## Scope",
                    "\n".join(f"- `{p}`" for p in norm_scope),
                    "",
                    "## Evidence",
                    norm_evidence,
                    "",
                    "## Acceptance Criteria",
                    acc_lines,
                    "",
                    "## Verification Command",
                    f"`{norm_verify}`",
                ]
            )
            if norm_out_of_scope is not None:
                md_parts.extend(["", "## Out of Scope", norm_out_of_scope])
            atomic_write_text(target_path, "\n".join(md_parts) + "\n")

    try:
        display_path = target_path.relative_to(root.resolve()).as_posix()
    except ValueError:
        display_path = str(target_path)

    result: dict[str, Any] = {
        "ok": True,
        "status": "CREATED",
        "format": norm_fmt,
        "fingerprint": fingerprint,
        "path": display_path,
        "abs_path": str(target_path),
        "lens": norm_lens,
        "title": norm_title,
        "priority": norm_priority,
        "impact_tier": norm_impact_tier,
        "blast_radius": norm_blast_radius,
        "expected_reward": norm_expected_reward,
        "campaign_id": norm_campaign_id,
        "scope": norm_scope,
    }
    if redactions:
        result["redactions"] = redactions
    return result
