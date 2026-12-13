"""Auto-detecting normalizer for GitHub, GitLab, Linear, and Jira issue & PR/MR JSON snapshots."""

from __future__ import annotations

from typing import Any

_CLOSED_STATES = frozenset(
    {
        "closed",
        "close",
        "done",
        "resolved",
        "completed",
        "complete",
        "canceled",
        "cancelled",
        "merged",
        "wontfix",
        "won't fix",
        "duplicate",
    }
)

_JIRA_PRIORITY_MAP: dict[str, str] = {
    "highest": "P0",
    "blocker": "P0",
    "critical": "P0",
    "p0": "P0",
    "high": "P1",
    "major": "P1",
    "p1": "P1",
    "medium": "P2",
    "normal": "P2",
    "p2": "P2",
    "low": "P3",
    "lowest": "P3",
    "minor": "P3",
    "trivial": "P3",
    "p3": "P3",
}

_LINEAR_PRIORITY_MAP: dict[int, str] = {
    1: "P0",  # Urgent
    2: "P1",  # High
    3: "P2",  # Medium
    4: "P3",  # Low
}


def _extract_adf_text(node: Any, _depth: int = 0, _max_depth: int = 64) -> str:
    """Flatten Atlassian Document Format (Jira v3 ADF) dicts/lists into plain text."""
    if node is None or _depth > _max_depth:
        return ""
    if isinstance(node, str):
        return node
    if isinstance(node, list):
        return "\n".join(
            part for item in node if (part := _extract_adf_text(item, _depth + 1, _max_depth))
        )
    if isinstance(node, dict):
        if isinstance(node.get("text"), str):
            return node["text"]
        content = node.get("content")
        if isinstance(content, list):
            parts = [_extract_adf_text(child, _depth + 1, _max_depth) for child in content]
            sep = "\n" if node.get("type") in ("doc", "paragraph", "bulletList", "orderedList", "listItem", "heading", "codeBlock") else ""
            return sep.join(p for p in parts if p)
    return ""


def _clean_str(val: Any) -> str:
    return val.strip() if isinstance(val, str) else ""


def _clean_optional_url(val: Any) -> str | None:
    if isinstance(val, str):
        stripped = val.strip()
        return stripped or None
    return None


def _sanitize_repo_rel_path(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    norm = raw.strip().replace("\\", "/")
    if not norm or "\x00" in norm:
        return None
    while norm.startswith("./"):
        norm = norm[2:]
    if not norm or norm.startswith("/") or (len(norm) >= 2 and norm[1] == ":"):
        return None
    parts = [p for p in norm.split("/") if p]
    if not parts or any(p in (".", "..") for p in parts):
        return None
    return "/".join(parts)


def _normalize_labels(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, dict) and isinstance(raw.get("nodes"), list):
        raw = raw["nodes"]
    if not isinstance(raw, list):
        return []
    labels: list[str] = []
    for item in raw:
        if isinstance(item, str) and item.strip():
            labels.append(item.strip())
        elif isinstance(item, dict) and isinstance(item.get("name"), str) and item["name"].strip():
            labels.append(item["name"].strip())
    return labels


def _normalize_state(raw_state: Any, *, state_type: str | None = None, category_key: str | None = None) -> str:
    if state_type and state_type.strip().lower() in ("completed", "canceled", "cancelled"):
        return "CLOSED"
    if category_key and category_key.strip().lower() == "done":
        return "CLOSED"
    s = str(raw_state or "open").strip().lower()
    if s in _CLOSED_STATES:
        return "CLOSED"
    return "OPEN"


def detect_issue_tracker(item: dict[str, Any]) -> str:
    """Auto-detect tracker type from an issue or PR/MR JSON object."""
    if not isinstance(item, dict):
        return "unknown"
    if isinstance(item.get("fields"), dict) and ("key" in item or "summary" in item["fields"]):
        return "jira"
    if "identifier" in item or (isinstance(item.get("state"), dict) and "name" in item["state"]):
        return "linear"
    if "iid" in item or "web_url" in item or "source_branch" in item:
        return "gitlab"
    if "number" in item or "headRefName" in item or "html_url" in item or "body" in item:
        return "github"
    return "unknown"


def normalize_forge_issue(item: dict[str, Any]) -> dict[str, Any]:
    """Normalize a GitHub, GitLab, Linear, or Jira issue object into Mallet's canonical schema."""
    if not isinstance(item, dict):
        raise ValueError(f"Expected issue JSON object (dict), got {type(item).__name__}.")
    tracker = detect_issue_tracker(item)

    def _build_record(
        trk: str,
        num: Any,
        ttl: str,
        bdy: str,
        u: str,
        st: str,
        lbls: list[str],
        prio: str | None,
        pr: Any,
    ) -> dict[str, Any]:
        return {
            "tracker": trk,
            "number": num,
            "title": ttl,
            "body": bdy,
            "url": u,
            "state": st,
            "labels": lbls,
            "priority": prio,
            "pr_url": _clean_optional_url(pr),
            "claim": item.get("claim") if isinstance(item.get("claim"), dict) else None,
        }

    if tracker == "jira":
        fields = item.get("fields") if isinstance(item.get("fields"), dict) else {}
        key = item.get("key") or item.get("id") or "?"
        title = _clean_str(fields.get("summary")) or _clean_str(item.get("title")) or str(key)
        body = _extract_adf_text(fields.get("description"))
        status_obj = fields.get("status")
        if isinstance(status_obj, dict):
            raw_status = status_obj.get("name")
            cat = status_obj.get("statusCategory")
            cat_key = cat.get("key") if isinstance(cat, dict) else None
        else:
            raw_status = status_obj or item.get("status")
            cat_key = None
        state = _normalize_state(raw_status, category_key=str(cat_key) if cat_key else None)
        labels = _normalize_labels(fields.get("labels"))
        url = _clean_optional_url(item.get("url")) or _clean_optional_url(item.get("browse_url")) or _clean_optional_url(item.get("self")) or f"jira:{key}"
        prio_obj = fields.get("priority")
        prio_name = _clean_str(prio_obj.get("name")) if isinstance(prio_obj, dict) else _clean_str(prio_obj)
        priority = _JIRA_PRIORITY_MAP.get(prio_name.lower())
        pr_url = item.get("pr_url") or fields.get("pr_url")
        return _build_record("jira", key, title, body, url, state, labels, priority, pr_url)

    if tracker == "linear":
        identifier = item.get("identifier") or item.get("id") or "?"
        title = _clean_str(item.get("title")) or str(identifier)
        raw_desc = item.get("description") if isinstance(item.get("description"), str) else item.get("body")
        body = raw_desc if isinstance(raw_desc, str) else ""
        state_obj = item.get("state")
        if isinstance(state_obj, dict):
            raw_status = state_obj.get("name")
            st_type = state_obj.get("type")
        else:
            raw_status = state_obj
            st_type = None
        state = _normalize_state(raw_status, state_type=str(st_type) if st_type else None)
        labels = _normalize_labels(item.get("labels"))
        url = _clean_optional_url(item.get("url")) or f"linear:{identifier}"
        raw_prio = item.get("priority")
        priority: str | None = None
        if isinstance(raw_prio, int) and not isinstance(raw_prio, bool) and raw_prio in _LINEAR_PRIORITY_MAP:
            priority = _LINEAR_PRIORITY_MAP[raw_prio]
        elif isinstance(raw_prio, str) and raw_prio.strip().upper() in ("P0", "P1", "P2", "P3"):
            priority = raw_prio.strip().upper()
        return _build_record("linear", identifier, title, body, url, state, labels, priority, item.get("pr_url"))

    if tracker == "gitlab":
        iid = item.get("iid") if item.get("iid") is not None else item.get("id", "?")
        title = _clean_str(item.get("title")) or f"gitlab#{iid}"
        raw_desc = item.get("description") if isinstance(item.get("description"), str) else item.get("body")
        body = raw_desc if isinstance(raw_desc, str) else ""
        state = _normalize_state(item.get("state"))
        labels = _normalize_labels(item.get("labels"))
        url = _clean_optional_url(item.get("web_url")) or _clean_optional_url(item.get("url")) or f"gitlab#{iid}"
        prio = item.get("priority").strip() if isinstance(item.get("priority"), str) and item.get("priority").strip() else None
        return _build_record("gitlab", iid, title, body, url, state, labels, prio, item.get("pr_url") or item.get("mr_url"))

    # Default / GitHub
    number = item.get("number") if item.get("number") is not None else item.get("id", "?")
    title = _clean_str(item.get("title")) or f"forge#{number}"
    raw_body = item.get("body") if isinstance(item.get("body"), str) else item.get("description")
    body = raw_body if isinstance(raw_body, str) else ""
    state = _normalize_state(item.get("state") or item.get("status"))
    labels = _normalize_labels(item.get("labels"))
    url = _clean_optional_url(item.get("url")) or _clean_optional_url(item.get("html_url")) or f"forge#{number}"
    prio = item.get("priority").strip() if isinstance(item.get("priority"), str) and item.get("priority").strip() else None
    return _build_record(tracker if tracker != "unknown" else "github", number, title, body, url, state, labels, prio, item.get("pr_url"))


def _unwrap_issue_list(raw: Any) -> list[dict[str, Any]]:
    if isinstance(raw, list):
        return [item for item in raw if isinstance(item, dict)]
    if isinstance(raw, dict):
        if isinstance(raw.get("issues"), list):
            return [item for item in raw["issues"] if isinstance(item, dict)]
        if isinstance(raw.get("nodes"), list):
            return [item for item in raw["nodes"] if isinstance(item, dict)]
        data = raw.get("data")
        if isinstance(data, dict):
            issues = data.get("issues")
            if isinstance(issues, dict) and isinstance(issues.get("nodes"), list):
                return [item for item in issues["nodes"] if isinstance(item, dict)]
            if isinstance(issues, list):
                return [item for item in issues if isinstance(item, dict)]
    raise ValueError(
        "Expected JSON list or tracker envelope (GitHub/GitLab/Linear/Jira) of issues."
    )


def normalize_forge_issues(raw: Any) -> list[dict[str, Any]]:
    """Auto-detect and normalize an issue snapshot from GitHub, GitLab, Linear, or Jira."""
    return [normalize_forge_issue(item) for item in _unwrap_issue_list(raw)]


def _extract_raw_pr_paths(item: dict[str, Any]) -> list[str]:
    paths: list[str] = []

    def _add(val: Any) -> None:
        cleaned = _sanitize_repo_rel_path(val)
        if cleaned is not None:
            paths.append(cleaned)

    # GitHub `files`: list[str | {"path": str}]
    files_raw = item.get("files")
    if isinstance(files_raw, list):
        for f in files_raw:
            if isinstance(f, str):
                _add(f)
            elif isinstance(f, dict):
                for key in ("path", "filename", "new_path", "old_path"):
                    _add(f.get(key))
    # GitLab MR `changes`: list[{"new_path": str, "old_path": str}]
    changes_raw = item.get("changes")
    if isinstance(changes_raw, list):
        for ch in changes_raw:
            if isinstance(ch, dict):
                for key in ("new_path", "old_path", "path"):
                    _add(ch.get(key))
            elif isinstance(ch, str):
                _add(ch)
    # Generic fallback `modified_files` / `paths`
    for alt in ("modified_files", "paths"):
        alt_raw = item.get(alt)
        if isinstance(alt_raw, list):
            for f in alt_raw:
                _add(f)
    return list(dict.fromkeys(paths))


def normalize_open_pr(item: dict[str, Any]) -> dict[str, Any]:
    """Normalize a GitHub PR or GitLab MR JSON object into Mallet's canonical PR schema."""
    if not isinstance(item, dict):
        raise ValueError(f"Expected PR JSON object (dict), got {type(item).__name__}.")
    tracker = detect_issue_tracker(item)
    files = _extract_raw_pr_paths(item)

    if tracker == "gitlab":
        iid = item.get("iid") if item.get("iid") is not None else item.get("number")
        return {
            "tracker": "gitlab",
            "number": iid,
            "title": item.get("title"),
            "headRefName": item.get("source_branch") or item.get("headRefName"),
            "url": item.get("web_url") or item.get("url"),
            "state": _normalize_state(item.get("state")),
            "files": files,
        }

    head = item.get("head")
    head_ref = item.get("headRefName") or (head.get("ref") if isinstance(head, dict) else None)
    return {
        "tracker": tracker if tracker != "unknown" else "github",
        "number": item.get("number") if item.get("number") is not None else item.get("iid"),
        "title": item.get("title"),
        "headRefName": head_ref,
        "url": item.get("url") or item.get("html_url") or item.get("web_url"),
        "state": _normalize_state(item.get("state")),
        "files": files,
    }


def _unwrap_pr_list(raw: Any) -> list[dict[str, Any]]:
    if isinstance(raw, list):
        return [item for item in raw if isinstance(item, dict)]
    if isinstance(raw, dict):
        for key in ("prs", "pull_requests", "merge_requests", "nodes"):
            if isinstance(raw.get(key), list):
                return [item for item in raw[key] if isinstance(item, dict)]
    raise ValueError(
        "Expected JSON list or envelope of open PRs/MRs (e.g. from `gh pr list --json` or `glab mr list`)."
    )


def normalize_open_prs(raw: Any) -> list[dict[str, Any]]:
    """Auto-detect and normalize an open PR/MR snapshot from GitHub or GitLab (excluding closed/merged)."""
    normalized = [normalize_open_pr(item) for item in _unwrap_pr_list(raw)]
    return [pr for pr in normalized if pr.get("state") != "CLOSED"]
