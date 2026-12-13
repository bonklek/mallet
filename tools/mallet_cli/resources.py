"""Cross-domain exemplar resource toolkit and automatic repo-feature matcher (`mallet resources`)."""

from __future__ import annotations

import fnmatch
import json
from pathlib import Path
from typing import Any

from .git_audit import resolve_repo_root, resolve_state_dir, run_git

DEFAULT_CATALOG_PATH = Path(__file__).resolve().parent.parent.parent / "resources" / "catalog.json"
_SKIP_DIRS = frozenset({".git", ".mallet", "__pycache__", "node_modules", ".venv", "venv", "target", "dist", "build"})
_MAX_TEXT_BYTES = 32 * 1024


def _resolve_catalog_path(catalog_path: str | Path | None = None) -> Path:
    if catalog_path is None:
        return DEFAULT_CATALOG_PATH
    return Path(catalog_path).resolve()


def _load_catalog(catalog_path: str | Path | None = None) -> list[dict[str, Any]]:
    path = _resolve_catalog_path(catalog_path)
    if not path.is_file():
        raise FileNotFoundError(f"Resource catalog not found: {path}")
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not isinstance(raw.get("packs"), list):
        raise ValueError(f"Invalid resource catalog structure: {path}")
    return [p for p in raw["packs"] if isinstance(p, dict) and isinstance(p.get("pack_id"), str)]


def list_resource_packs(
    *,
    domain: str | None = None,
    catalog_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """List curated cross-domain resource packs, optionally filtered by domain."""
    packs = _load_catalog(catalog_path=catalog_path)
    if domain is not None:
        clean_dom = domain.strip().lower()
        packs = [p for p in packs if str(p.get("domain", "")).strip().lower() == clean_dom]
    return packs


def get_resource_pack(
    pack_id: str,
    *,
    catalog_path: str | Path | None = None,
) -> dict[str, Any]:
    """Return a single resource pack by pack_id, raising FileNotFoundError if not found."""
    if not isinstance(pack_id, str) or not pack_id.strip():
        raise ValueError("pack_id must be a non-empty string.")
    target = pack_id.strip().lower()
    for pack in _load_catalog(catalog_path=catalog_path):
        if str(pack.get("pack_id", "")).strip().lower() == target:
            return pack
    raise FileNotFoundError(f"Resource pack not found: {pack_id}")


def _list_repo_files(root: Path) -> list[str]:
    if (root / ".git").exists():
        proc = run_git(root, ["ls-files", "-z"], check=False)
        if proc.returncode == 0 and proc.stdout:
            files = [p.strip().replace("\\", "/") for p in proc.stdout.split("\0") if p.strip()]
            return sorted(set(files))
    files: list[str] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        parts = path.relative_to(root).parts
        if any(part in _SKIP_DIRS for part in parts):
            continue
        files.append(path.relative_to(root).as_posix())
    return sorted(set(files))


def _matches_glob(rel: str, pattern: str) -> bool:
    norm = rel.strip().replace("\\", "/").lstrip("./")
    pat = pattern.strip().replace("\\", "/").lstrip("./")
    if not norm or not pat:
        return False
    if fnmatch.fnmatch(norm, pat):
        return True
    if pat.startswith("**/") and fnmatch.fnmatch(norm, pat[3:]):
        return True
    if "/**/" in pat and fnmatch.fnmatch(norm, pat.replace("/**/", "/")):
        return True
    if pat.endswith("/**"):
        prefix = pat[:-3].rstrip("/")
        if norm == prefix or norm.startswith(prefix + "/"):
            return True
    if pat.startswith("**/") and pat.endswith("/**"):
        mid = pat[3:-3].strip("/")
        if mid and (f"/{mid}/" in f"/{norm}/"):
            return True
    return False


def _read_signal_text(root: Path, files: list[str]) -> str:
    chunks: list[str] = []
    candidates = [
        f
        for f in files
        if f.lower() in ("readme.md", "pyproject.toml", "package.json", "cargo.toml", "go.mod")
    ]
    for rel in candidates[:5]:
        full = root / rel
        if full.is_file():
            try:
                chunks.append(full.read_text(encoding="utf-8", errors="replace")[:_MAX_TEXT_BYTES])
            except OSError:
                continue
    return "\n".join(chunks).lower()


def match_repo_resources(
    repo: Path | None = None,
    *,
    state_dir: Path | None = None,
    catalog_path: str | Path | None = None,
) -> dict[str, Any]:
    """Inspect a repository to detect features and rank matching domain exemplar resource packs."""
    root = resolve_repo_root(repo, require_git=False)
    _resolved_state = resolve_state_dir(root, state_dir)
    all_packs = _load_catalog(catalog_path=catalog_path)
    files = _list_repo_files(root)
    lower_files_blob = "\n".join(files).lower()
    signal_text = _read_signal_text(root, files)
    combined_text = f"{lower_files_blob}\n{signal_text}"
    has_readme = any(f.lower() == "readme.md" for f in files) or (root / "README.md").is_file()

    matched_packs: list[dict[str, Any]] = []
    detected_features: list[str] = []

    for pack in all_packs:
        signals = pack.get("detect_signals") or {}
        path_globs = signals.get("path_globs") or []
        keywords = signals.get("keywords") or []

        matched_signals: list[str] = []
        seen_sig: set[str] = set()
        score = 0

        def _add_sig(label: str, weight: int) -> None:
            nonlocal score
            if label not in seen_sig and len(matched_signals) < 10:
                seen_sig.add(label)
                matched_signals.append(label)
                score += weight

        for glob in path_globs:
            hits = [f for f in files if _matches_glob(f, glob)]
            if hits:
                _add_sig(f"path:{hits[0]}", 3)

        for kw in keywords:
            kw_low = kw.strip().lower()
            if kw_low and kw_low in combined_text:
                _add_sig(f"keyword:{kw_low}", 1)

        if pack["pack_id"] == "readme-and-docs" and has_readme and score == 0:
            _add_sig("readme:README.md", 3)

        if score > 0:
            detected_features.append(pack["pack_id"])
            matched_packs.append(
                {
                    "pack_id": pack["pack_id"],
                    "title": pack["title"],
                    "domain": pack["domain"],
                    "score": score,
                    "matched_signals": matched_signals,
                    "exemplars": pack["exemplars"],
                    "pedagogy_principles": pack["pedagogy_principles"],
                    "visual_first_guidance": pack["visual_first_guidance"],
                    "critique_rubric": pack["critique_rubric"],
                    "recommended_skills": pack["recommended_skills"],
                    "research_queries": pack["research_queries"],
                }
            )

    matched_packs.sort(key=lambda item: (-item["score"], item["pack_id"]))
    return {
        "repo": str(root),
        "detected_features": sorted(set(detected_features)),
        "matched_packs": matched_packs,
        "total_catalog_packs": len(all_packs),
    }
