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


def _extract_adf_text(node: Any) -> str:
    """Flatten Atlassian Document Format (Jira v3 ADF) dicts/lists into plain text."""
    if node is None:
        return ""
    if isinstance(node, str):
        return node
    if isinstance(node, list):
        return "\n".join(part for item in node if (part := _extract_adf_text(item)))
    if isinstance(node, dict):
        if isinstance(node.get("text"), str):
            return node["text"]
        content = node.get("content")
        if isinstance(content, list):
            parts = [_extract_adf_text(child) for child in content]
            sep = "\n" if node.get("type") in ("doc", "paragraph", "bulletList", "orderedList", "listItem", "heading", "codeBlock") else ""
            return sep.join(p for p in parts if p)
    return ""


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
    tracker = detect_issue_tracker(item)

    if tracker == "jira":
        fields = item.get("fields") if isinstance(item.get("fields"), dict) else {}
        key = item.get("key") or item.get("id") or "?"
        title = str(fields.get("summary") or item.get("title") or key)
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
        url = str(item.get("url") or item.get("browse_url") or item.get("self") or f"jira:{key}")
        prio_obj = fields.get("priority")
        prio_name = prio_obj.get("name", "") if isinstance(prio_obj, dict) else str(prio_obj or "")
        priority = _JIRA_PRIORITY_MAP.get(prio_name.strip().lower())
        pr_url = item.get("pr_url") or fields.get("pr_url")
        return {
            "tracker": "jira",
            "number": key,
            "title": title,
            "body": body,
            "url": url,
            "state": state,
            "labels": labels,
            "priority": priority,
            "pr_url": str(pr_url).strip() if pr_url else None,
            "claim": item.get("claim") if isinstance(item.get("claim"), dict) else None,
        }

    if tracker == "linear":
        identifier = item.get("identifier") or item.get("id") or "?"
        title = str(item.get("title") or identifier)
        body = str(item.get("description") or item.get("body") or "")
        state_obj = item.get("state")
        if isinstance(state_obj, dict):
            raw_status = state_obj.get("name")
            st_type = state_obj.get("type")
        else:
            raw_status = state_obj
            st_type = None
        state = _normalize_state(raw_status, state_type=str(st_type) if st_type else None)
        labels = _normalize_labels(item.get("labels"))
        url = str(item.get("url") or f"linear:{identifier}")
        raw_prio = item.get("priority")
        priority: str | None = None
        if isinstance(raw_prio, int) and raw_prio in _LINEAR_PRIORITY_MAP:
            priority = _LINEAR_PRIORITY_MAP[raw_prio]
        elif isinstance(raw_prio, str) and raw_prio.strip().upper() in ("P0", "P1", "P2", "P3"):
            priority = raw_prio.strip().upper()
        pr_url = item.get("pr_url")
        return {
            "tracker": "linear",
            "number": identifier,
            "title": title,
            "body": body,
            "url": url,
            "state": state,
            "labels": labels,
            "priority": priority,
            "pr_url": str(pr_url).strip() if pr_url else None,
            "claim": item.get("claim") if isinstance(item.get("claim"), dict) else None,
        }

    if tracker == "gitlab":
        iid = item.get("iid") if item.get("iid") is not None else item.get("id", "?")
        title = str(item.get("title") or f"gitlab#{iid}")
        body = str(item.get("description") or item.get("body") or "")
        state = _normalize_state(item.get("state"))
        labels = _normalize_labels(item.get("labels"))
        url = str(item.get("web_url") or item.get("url") or f"gitlab#{iid}")
        pr_url = item.get("pr_url") or item.get("mr_url")
        return {
            "tracker": "gitlab",
            "number": iid,
            "title": title,
            "body": body,
            "url": url,
            "state": state,
            "labels": labels,
            "priority": item.get("priority") if isinstance(item.get("priority"), str) else None,
            "pr_url": str(pr_url).strip() if pr_url else None,
            "claim": item.get("claim") if isinstance(item.get("claim"), dict) else None,
        }

    # Default / GitHub
    number = item.get("number") if item.get("number") is not None else item.get("id", "?")
    title = str(item.get("title") or f"forge#{number}")
    body = str(item.get("body") or item.get("description") or "")
    state = _normalize_state(item.get("state") or item.get("status"))
    labels = _normalize_labels(item.get("labels"))
    url = str(item.get("url") or item.get("html_url") or f"forge#{number}")
    pr_url = item.get("pr_url")
    return {
        "tracker": tracker if tracker != "unknown" else "github",
        "number": number,
        "title": title,
        "body": body,
        "url": url,
        "state": state,
        "labels": labels,
        "priority": item.get("priority") if isinstance(item.get("priority"), str) else None,
        "pr_url": str(pr_url).strip() if pr_url else None,
        "claim": item.get("claim") if isinstance(item.get("claim"), dict) else None,
    }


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
    # GitHub `files`: list[str | {"path": str}]
    files_raw = item.get("files")
    if isinstance(files_raw, list):
        for f in files_raw:
            if isinstance(f, str) and f.strip():
                paths.append(f.strip())
            elif isinstance(f, dict):
                for key in ("path", "filename", "new_path", "old_path"):
                    val = f.get(key)
                    if isinstance(val, str) and val.strip():
                        paths.append(val.strip())
    # GitLab MR `changes`: list[{"new_path": str, "old_path": str}]
    changes_raw = item.get("changes")
    if isinstance(changes_raw, list):
        for ch in changes_raw:
            if isinstance(ch, dict):
                for key in ("new_path", "old_path", "path"):
                    val = ch.get(key)
                    if isinstance(val, str) and val.strip():
                        paths.append(val.strip())
            elif isinstance(ch, str) and ch.strip():
                paths.append(ch.strip())
    # Generic fallback `modified_files` / `paths`
    for alt in ("modified_files", "paths"):
        alt_raw = item.get(alt)
        if isinstance(alt_raw, list):
            for f in alt_raw:
                if isinstance(f, str) and f.strip():
                    paths.append(f.strip())
    return list(dict.fromkeys(paths))


def normalize_open_pr(item: dict[str, Any]) -> dict[str, Any]:
    """Normalize a GitHub PR or GitLab MR JSON object into Mallet's canonical PR schema."""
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
