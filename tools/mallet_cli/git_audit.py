"""Git-backed audit provenance, tree-state-first discovery, churn-weighted scanning, and manifest recording."""

from __future__ import annotations

import contextlib
import datetime as dt
import fnmatch
import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Iterator

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX fallback
    fcntl = None  # type: ignore[assignment]

try:
    import msvcrt  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - non-Windows
    msvcrt = None  # type: ignore[assignment]

from . import DEFAULT_NOTES_REF, MALLET_VERSION

EMPTY_BLOB_SHA = "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"
VALID_SNAPSHOTS = ("head", "worktree")
_RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")

DEFAULT_IGNORE_PATTERNS: list[str] = [
    ".mallet/**",
    ".git/**",
    "**/node_modules/**",
    "node_modules/**",
    "**/vendor/**",
    "vendor/**",
    "**/dist/**",
    "dist/**",
    "**/build/**",
    "**/target/**",
    "**/__pycache__/**",
    "**/*.pb.go",
    "**/*_generated.*",
    "**/*.generated.*",
    "**/*.lock",
    "**/package-lock.json",
    "**/yarn.lock",
    "**/pnpm-lock.yaml",
    "**/Cargo.lock",
    "**/poetry.lock",
    "**/uv.lock",
    "**/*.min.js",
    "**/*.min.css",
    "**/*.png",
    "**/*.jpg",
    "**/*.jpeg",
    "**/*.gif",
    "**/*.ico",
    "**/*.pdf",
    "**/*.wasm",
]

DEFAULT_CONFIG: dict[str, Any] = {
    "version": MALLET_VERSION,
    "ignore_patterns": DEFAULT_IGNORE_PATTERNS,
    "priority_paths": [],
    "max_open_issues": 15,
    "default_mode": "pr",
    "default_snapshot": "head",
    "notes_ref": DEFAULT_NOTES_REF,
}

_TRAILER_RE = re.compile(r"^([A-Za-z0-9-]+)\s*:\s*(.*)$")


class GitError(RuntimeError):
    """Raised when a git subprocess invocation fails."""


def utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def atomic_write_text(path: Path, content: str) -> None:
    """Atomically write UTF-8 text using a sibling temp file + os.replace()."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def atomic_write_json(path: Path, data: Any) -> None:
    atomic_write_text(path, json.dumps(data, indent=2) + "\n")


def validate_run_id(run_id: str) -> str:
    """Validate run_id to prevent path traversal or subdirectory creation."""
    if not isinstance(run_id, str) or not run_id:
        raise ValueError("run_id must be a non-empty string.")
    if ".." in run_id or "/" in run_id or "\\" in run_id or "\x00" in run_id:
        raise ValueError(f"Invalid run_id {run_id!r}: path separators and '..' are forbidden.")
    if not _RUN_ID_RE.match(run_id):
        raise ValueError(
            f"Invalid run_id {run_id!r}: must match ^[A-Za-z0-9][A-Za-z0-9._-]{{0,127}}$."
        )
    return run_id


def ensure_contained_path(base_dir: Path, target_path: Path) -> Path:
    """Ensure target_path resolves strictly inside base_dir."""
    resolved_base = base_dir.resolve()
    resolved_target = target_path.resolve()
    if not resolved_target.is_relative_to(resolved_base):
        raise ValueError(f"Refusing to access path outside {resolved_base}: {target_path}")
    return resolved_target


@contextlib.contextmanager
def state_lock(state_dir: Path, name: str = "state", timeout_sec: float = 15.0) -> Iterator[None]:
    """Cross-platform advisory file lock stored in temp dir so .mallet/ stays clean in git status."""
    state_key = hashlib.sha256(str(state_dir.resolve()).encode("utf-8")).hexdigest()[:16]
    lock_dir = Path(tempfile.gettempdir()) / "mallet-locks" / state_key
    lock_dir.mkdir(parents=True, exist_ok=True)
    lock_file = lock_dir / f"{name}.lock"

    if fcntl is not None:
        with lock_file.open("a+", encoding="utf-8") as fh:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        return

    if msvcrt is not None:  # pragma: no cover - Windows path
        with lock_file.open("a+b") as fh:
            deadline = time.monotonic() + timeout_sec
            while True:
                try:
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError(f"Timed out acquiring mallet lock: {lock_file}")
                    time.sleep(0.05)
            try:
                yield
            finally:
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        return

    # Portable O_CREAT | O_EXCL fallback with stale-lock recovery
    excl_path = lock_dir / f"{name}.excl.lock"
    deadline = time.monotonic() + timeout_sec
    fd: int | None = None
    while True:
        try:
            fd = os.open(str(excl_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.write(fd, f"{os.getpid()}\n".encode("ascii"))
            os.close(fd)
            break
        except FileExistsError:
            try:
                if time.time() - excl_path.stat().st_mtime > timeout_sec * 2:
                    excl_path.unlink(missing_ok=True)
                    continue
            except OSError:
                pass
            if time.monotonic() >= deadline:
                raise TimeoutError(f"Timed out acquiring mallet lock: {excl_path}")
            time.sleep(0.05)
    try:
        yield
    finally:
        try:
            excl_path.unlink(missing_ok=True)
        except OSError:
            pass


def run_git(repo: Path, args: list[str], check: bool = True) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if check and proc.returncode != 0:
        raise GitError(f"git {' '.join(args)} failed (exit {proc.returncode}): {proc.stderr.strip()}")
    return proc


def resolve_repo_root(repo: Path | None = None, require_git: bool = True) -> Path:
    target = (repo or Path.cwd()).resolve()
    if (target / ".git").exists():
        return target
    proc = run_git(target, ["rev-parse", "--show-toplevel"], check=False)
    if proc.returncode == 0 and proc.stdout.strip():
        return Path(proc.stdout.strip()).resolve()
    if require_git:
        raise GitError(f"Not inside a git repository: {target}")
    return target


def resolve_state_dir(repo: Path, state_dir: Path | None = None) -> Path:
    """Resolve the mallet state directory (--state-dir > MALLET_STATE_DIR > <repo>/.mallet)."""
    if state_dir is not None:
        return state_dir.resolve()
    env_dir = os.environ.get("MALLET_STATE_DIR", "").strip()
    if env_dir:
        return Path(env_dir).resolve()
    return (repo / ".mallet").resolve()


def _display_path(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return str(path.resolve())


def init_repo(
    repo: Path | None = None,
    state_dir: Path | None = None,
    detect: bool = False,
    ambition: str | None = None,
    snapshot: str = "head",
) -> dict[str, Any]:
    root = resolve_repo_root(repo, require_git=False)
    mallet_dir = resolve_state_dir(root, state_dir)
    created_dirs: list[str] = []
    for sub in ("audits", "research", "locks", "issues", "experiments", "campaigns"):
        path = mallet_dir / sub
        if not path.exists():
            path.mkdir(parents=True, exist_ok=True)
            created_dirs.append(_display_path(path, root))
        else:
            path.mkdir(parents=True, exist_ok=True)

    detected_stack: dict[str, Any] | None = None
    if detect:
        from .autocritique import _detect_stack_and_oracles

        ignore_patterns = load_ignore_patterns(root, state_dir=mallet_dir)
        blobs = list_snapshot_blobs(root, snapshot=snapshot, ignore_patterns=ignore_patterns)
        tracked_files = sorted(
            rel for rel in blobs.keys() if not is_ignored(rel, ignore_patterns)
        )
        detected_stack = _detect_stack_and_oracles(root, tracked_files, mallet_dir)

    config_path = mallet_dir / "config.json"
    config_created = False
    config_updated = False
    if not config_path.exists():
        cfg = dict(DEFAULT_CONFIG)
        if detected_stack is not None:
            cfg["default_lenses"] = list(detected_stack["recommended_lenses"])
            cfg["detected_stack"] = detected_stack
        if ambition is not None:
            cfg["default_ambition"] = ambition
        atomic_write_json(config_path, cfg)
        config_created = True
    elif detect or ambition is not None:
        cfg = load_config(root, state_dir=mallet_dir)
        if detected_stack is not None:
            cfg["default_lenses"] = list(detected_stack["recommended_lenses"])
            cfg["detected_stack"] = detected_stack
        if ambition is not None:
            cfg["default_ambition"] = ambition
        atomic_write_json(config_path, cfg)
        config_updated = True

    res: dict[str, Any] = {
        "repo": str(root),
        "state_dir": str(mallet_dir),
        "created_dirs": created_dirs,
        "config_path": _display_path(config_path, root),
        "config_created": config_created,
        "config_updated": config_updated,
    }
    if detected_stack is not None:
        res["detected_stack"] = detected_stack
        res["recommended_lenses"] = list(detected_stack["recommended_lenses"])
    return res


def load_config(repo: Path, state_dir: Path | None = None) -> dict[str, Any]:
    mallet_dir = resolve_state_dir(repo, state_dir)
    config_path = mallet_dir / "config.json"
    if not config_path.is_file():
        return dict(DEFAULT_CONFIG)
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return dict(DEFAULT_CONFIG)
    merged = dict(DEFAULT_CONFIG)
    merged.update(data)
    if "default_ambition" not in data and isinstance(data.get("ambition"), str) and data["ambition"].strip():
        merged["default_ambition"] = data["ambition"].strip()
    return merged


def load_ignore_patterns(repo: Path, state_dir: Path | None = None) -> list[str]:
    cfg = load_config(repo, state_dir=state_dir)
    patterns = list(cfg.get("ignore_patterns", DEFAULT_IGNORE_PATTERNS))
    extra_globs = cfg.get("ignore_globs")
    if isinstance(extra_globs, list):
        patterns.extend(str(g) for g in extra_globs if g)
    ignore_file = repo / ".malletignore"
    if ignore_file.is_file():
        for raw_line in ignore_file.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            patterns.append(line)
    return patterns


def _strip_dot_slash(value: str) -> str:
    s = value
    while s.startswith("./"):
        s = s[2:]
    return s


def _match_pattern(rel_path: str, pattern: str) -> bool:
    norm_path = _strip_dot_slash(rel_path)
    pat = _strip_dot_slash(pattern.strip())
    if not pat:
        return False

    if pat.endswith("/"):
        prefix = pat.rstrip("/")
        return (
            norm_path == prefix
            or norm_path.startswith(prefix + "/")
            or ("/" not in prefix and f"/{prefix}/" in f"/{norm_path}/")
        )

    candidates = [pat]
    if pat.startswith("**/"):
        candidates.append(pat[3:])

    expanded: list[str] = []
    for cand in candidates:
        expanded.append(cand)
        if cand.endswith("/**"):
            prefix = cand[:-3]
            if norm_path == prefix or norm_path.startswith(prefix + "/"):
                return True
            if "/" not in prefix and f"/{prefix}/" in f"/{norm_path}/":
                return True

    for cand in expanded:
        if fnmatch.fnmatchcase(norm_path, cand):
            return True
        if "/" not in cand and fnmatch.fnmatchcase(norm_path.rsplit("/", 1)[-1], cand):
            return True
    return False


def is_ignored(rel_path: str, patterns: list[str]) -> bool:
    return any(_match_pattern(rel_path, pat) for pat in patterns)


def _matches_path_scope(rel_path: str, prefixes: list[str]) -> bool:
    norm = _strip_dot_slash(rel_path)
    for raw in prefixes:
        pref = _strip_dot_slash(raw.strip()).rstrip("/")
        if not pref:
            continue
        if norm == pref or norm.startswith(pref + "/") or _match_pattern(norm, raw):
            return True
    return False


def list_tracked_blobs(repo: Path, ref: str = "HEAD") -> dict[str, str]:
    proc = run_git(repo, ["ls-tree", "-r", "-z", ref], check=False)
    if proc.returncode != 0:
        return {}
    blobs: dict[str, str] = {}
    for entry in proc.stdout.split("\0"):
        if not entry or "\t" not in entry:
            continue
        meta, path = entry.split("\t", 1)
        parts = meta.split()
        if len(parts) >= 3 and parts[1] == "blob":
            blobs[path] = parts[2]
    return blobs


def parse_trailers(text: str) -> dict[str, list[str]]:
    trailers: dict[str, list[str]] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        m = _TRAILER_RE.match(line)
        if not m:
            continue
        key = m.group(1).lower()
        val = m.group(2).strip()
        trailers.setdefault(key, []).append(val)
    return trailers


def _extract_manifest_files(data: dict[str, Any]) -> dict[str, str]:
    raw_files = data.get("files")
    if not isinstance(raw_files, dict):
        return {}
    result: dict[str, str] = {}
    for path, val in raw_files.items():
        if isinstance(val, str) and val:
            result[path] = val
        elif isinstance(val, dict) and isinstance(val.get("blob_sha"), str):
            result[path] = val["blob_sha"]
    return result


def resolve_snapshot(snapshot: str | None, cfg: dict[str, Any] | None = None) -> str:
    raw = snapshot if snapshot is not None else str((cfg or {}).get("default_snapshot", "head"))
    norm = raw.strip().lower()
    if norm not in VALID_SNAPSHOTS:
        raise ValueError(f"Unsupported snapshot {raw!r}; expected one of {VALID_SNAPSHOTS}")
    return norm


def _batch_hash_object(
    repo: Path,
    rel_paths: list[str],
    *,
    allow_vanished: bool = False,
) -> dict[str, str]:
    """Compute git blob SHAs for repo-relative on-disk files in a single subprocess.

    When allow_vanished=True, files that disappear from disk between inventory and
    hashing are dropped and the batch is retried (up to 3 attempts), while genuine
    read failures on still-existing files raise GitError immediately.
    """
    if not rel_paths:
        return {}
    if any("\n" in p or "\r" in p for p in rel_paths):
        file_blobs: dict[str, str] = {}
        for rel_path in rel_paths:
            if allow_vanished and not (repo / rel_path).is_file():
                continue
            try:
                blob_proc = run_git(repo, ["hash-object", str(repo / rel_path)], check=True)
            except GitError:
                if allow_vanished and not (repo / rel_path).is_file():
                    continue
                raise
            file_blobs[rel_path] = blob_proc.stdout.strip()
        return file_blobs

    remaining = list(rel_paths)
    for _attempt in range(3):
        if not remaining:
            return {}
        stdin_text = "\n".join(remaining) + "\n"
        proc = subprocess.run(
            ["git", "-C", str(repo), "hash-object", "--stdin-paths"],
            input=stdin_text,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if proc.returncode == 0:
            shas = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
            if len(shas) != len(remaining):
                raise GitError(
                    f"git hash-object --stdin-paths returned {len(shas)} SHAs for {len(remaining)} files"
                )
            return dict(zip(remaining, shas))

        if allow_vanished:
            still_present = [p for p in remaining if (repo / p).is_file()]
            if len(still_present) < len(remaining):
                remaining = still_present
                continue

        raise GitError(f"git hash-object --stdin-paths failed: {proc.stderr.strip()}")

    raise GitError("git hash-object --stdin-paths failed after retries due to concurrent filesystem changes")


def _all_contract_patterns(cfg: dict[str, Any], lens: str | None = None) -> list[str]:
    """Return declared contract path/glob patterns from config (optionally filtered by lens)."""
    raw = cfg.get("contract_dependencies")
    if not isinstance(raw, list):
        return []
    patterns: list[str] = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        if lens is not None:
            raw_lenses = entry.get("lenses")
            if isinstance(raw_lenses, list) and raw_lenses and lens not in raw_lenses:
                continue
        for c in entry.get("contracts") or []:
            if isinstance(c, str) and c.strip():
                patterns.append(c.strip())
    return patterns


def list_snapshot_blobs(
    repo: Path,
    snapshot: str = "head",
    *,
    paths: list[str] | None = None,
    ignore_patterns: list[str] | None = None,
    contract_patterns: list[str] | None = None,
) -> dict[str, str]:
    """Return {repo_rel_path: blob_sha} for either HEAD or the current on-disk worktree.

    In worktree mode, ignore_patterns are excluded before hashing, and when paths is
    provided, untracked files outside paths (and outside declared contract_patterns)
    are skipped before hashing so transient files outside the scan scope never break
    worktree scans while preserving tracked rename detection and contract invalidation.
    """
    resolved = resolve_snapshot(snapshot)
    if resolved == "head":
        return list_tracked_blobs(repo, ref="HEAD")

    scoped_paths = [p for p in (paths or []) if p.strip()]
    ign = [p for p in (ignore_patterns or []) if p]
    c_pats = [p for p in (contract_patterns or []) if p]

    seen: dict[str, None] = {}
    for is_untracked, git_args in (
        (False, ["ls-files", "-z"]),
        (True, ["ls-files", "--others", "--exclude-standard", "-z"]),
    ):
        proc = run_git(repo, git_args, check=False)
        if proc.returncode != 0 or not proc.stdout:
            continue
        for entry in proc.stdout.split("\0"):
            if not entry:
                continue
            if ign and any(_match_pattern(entry, pat) for pat in ign):
                continue
            if is_untracked and scoped_paths:
                in_scope = _matches_path_scope(entry, scoped_paths)
                in_contracts = bool(c_pats) and any(_match_pattern(entry, cp) for cp in c_pats)
                if not in_scope and not in_contracts:
                    continue
            if (repo / entry).is_file():
                seen[entry] = None
    return _batch_hash_object(repo, sorted(seen.keys()), allow_vanished=True)


def _portable_manifest_ref(manifest_abs: Path, root: Path, state_dir: Path) -> str:
    """Return repo-relative path when inside repo, else portable state://audits/<file> (never an absolute home path)."""
    resolved_manifest = manifest_abs.resolve()
    resolved_root = root.resolve()
    if resolved_manifest.is_relative_to(resolved_root):
        return resolved_manifest.relative_to(resolved_root).as_posix()
    resolved_state = state_dir.resolve()
    if resolved_manifest.is_relative_to(resolved_state):
        return "state://" + resolved_manifest.relative_to(resolved_state).as_posix()
    return f"state://audits/{resolved_manifest.name}"


def load_manifest(
    repo: Path,
    manifest_path: str,
    commit_sha: str | None = None,
    state_dir: Path | None = None,
) -> dict[str, Any] | None:
    stripped = manifest_path.strip()
    if stripped.startswith("state://"):
        rel_in_state = stripped[len("state://"):].lstrip("/")
        resolved_state = resolve_state_dir(repo, state_dir)
        try:
            disk_path = ensure_contained_path(resolved_state, resolved_state / rel_in_state)
        except ValueError:
            return None
        if disk_path.is_file():
            try:
                return json.loads(disk_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                return None
        return None

    rel = _strip_dot_slash(stripped)
    if commit_sha:
        proc = run_git(repo, ["show", f"{commit_sha}:{rel}"], check=False)
        if proc.returncode == 0 and proc.stdout.strip():
            try:
                return json.loads(proc.stdout)
            except json.JSONDecodeError:
                pass

    candidates = [Path(stripped) if Path(stripped).is_absolute() else (repo / rel)]
    if state_dir is not None:
        candidates.append(state_dir / "audits" / Path(rel).name)

    for disk_path in candidates:
        if disk_path.is_file():
            try:
                return json.loads(disk_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                continue
    return None


def _parse_inline_files_trailer(values: list[str]) -> dict[str, str]:
    files: dict[str, str] = {}
    for val in values:
        for item in val.split(","):
            item = item.strip()
            if "=" in item:
                path, sha = item.split("=", 1)
                if path.strip() and sha.strip():
                    files[path.strip()] = sha.strip()
    return files


def _parse_lens_version(value: Any) -> int:
    try:
        v = int(value)
        return v if v >= 1 else 1
    except (TypeError, ValueError):
        return 1


def _record_audit_entries(
    audited_by_path: dict[str, dict[str, Any]],
    audited_by_blob: dict[str, list[dict[str, Any]]],
    files: dict[str, str],
    commit_sha: str | None,
    run_id: str | None,
    manifest_path: str | None,
    source: str,
    lens_version: int = 1,
    scope_type: str = "file",
    created_at: str = "",
    contract_blobs: dict[str, str] | None = None,
) -> None:
    clean_contracts = (
        {str(k): str(v) for k, v in contract_blobs.items() if isinstance(k, str) and isinstance(v, str)}
        if isinstance(contract_blobs, dict)
        else {}
    )
    for path, blob_sha in files.items():
        entry = {
            "path": path,
            "blob_sha": blob_sha,
            "commit_sha": commit_sha,
            "run_id": run_id,
            "manifest": manifest_path,
            "source": source,
            "lens_version": lens_version,
            "scope_type": scope_type,
            "created_at": created_at,
            "contract_blobs": clean_contracts,
        }
        existing = audited_by_path.get(path)
        if existing is None or (
            created_at
            and (created_at, lens_version)
            > (existing.get("created_at", ""), _parse_lens_version(existing.get("lens_version", 1)))
        ):
            audited_by_path[path] = entry
        blob_entries = audited_by_blob.setdefault(blob_sha, [])
        if not any(e["path"] == path for e in blob_entries):
            blob_entries.append(entry)


def batch_read_git_blobs(repo: Path, blob_shas: list[str]) -> dict[str, bytes]:
    """Read multiple git blobs in a single `git cat-file --batch` subprocess."""
    unique_shas = list(dict.fromkeys(s.strip() for s in blob_shas if s and s.strip()))
    if not unique_shas:
        return {}
    stdin_payload = ("\n".join(unique_shas) + "\n").encode("utf-8")
    proc = subprocess.run(
        ["git", "-C", str(repo), "cat-file", "--batch"],
        input=stdin_payload,
        capture_output=True,
    )
    if proc.returncode != 0 or not proc.stdout:
        return {}

    buf = proc.stdout
    pos = 0
    total = len(buf)
    result: dict[str, bytes] = {}
    while pos < total:
        nl = buf.find(b"\n", pos)
        if nl == -1:
            break
        header = buf[pos:nl].decode("utf-8", errors="replace").strip()
        pos = nl + 1
        parts = header.split()
        if len(parts) == 2 and parts[1] == "missing":
            continue
        if len(parts) < 3:
            break
        sha, _obj_type, size_str = parts[0], parts[1], parts[2]
        try:
            size = int(size_str)
        except ValueError:
            break
        content = buf[pos : pos + size]
        pos += size
        if pos < total and buf[pos : pos + 1] == b"\n":
            pos += 1
        result[sha] = content
    return result


def _collect_tree_state_manifests(
    repo: Path,
    target_lens: str,
    state_dir: Path,
) -> list[tuple[str, dict[str, Any], str]]:
    """Load manifests from state_dir/audits/ and HEAD:.mallet/audits/ via single batched git cat-file."""
    found: dict[str, tuple[str, dict[str, Any], str]] = {}

    audits_dir = state_dir / "audits"
    if audits_dir.is_dir():
        for mf in sorted(audits_dir.glob("*.json")):
            try:
                data = json.loads(mf.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                continue
            if not isinstance(data, dict):
                continue
            if str(data.get("lens", "")).strip().lower() != target_lens:
                continue
            key = str(data.get("run_id") or mf.stem)
            found[key] = (_display_path(mf, repo), data, "state-dir")

    ls_proc = run_git(repo, ["ls-tree", "-r", "-z", "HEAD", "--", ".mallet/audits"], check=False)
    if ls_proc.returncode == 0 and ls_proc.stdout:
        rel_to_sha: list[tuple[str, str]] = []
        for entry in ls_proc.stdout.split("\0"):
            if not entry or "\t" not in entry:
                continue
            meta, rel = entry.split("\t", 1)
            parts = meta.split()
            if len(parts) >= 3 and parts[1] == "blob" and rel.endswith(".json"):
                rel_to_sha.append((rel, parts[2]))
        if rel_to_sha:
            blob_map = batch_read_git_blobs(repo, [sha for _, sha in rel_to_sha])
            for rel, sha in sorted(rel_to_sha):
                raw_bytes = blob_map.get(sha)
                if not raw_bytes:
                    continue
                try:
                    data = json.loads(raw_bytes.decode("utf-8", errors="replace"))
                except json.JSONDecodeError:
                    continue
                if not isinstance(data, dict):
                    continue
                if str(data.get("lens", "")).strip().lower() != target_lens:
                    continue
                key = str(data.get("run_id") or Path(rel).stem)
                if key not in found:
                    found[key] = (rel, data, "head-tree")

    ordered = list(found.values())
    ordered.sort(
        key=lambda item: (
            str(item[1].get("created_at", "")),
            _parse_lens_version(item[1].get("lens_version", 1)),
            str(item[1].get("run_id", "")),
        ),
        reverse=True,
    )
    return ordered


def collect_audit_history(
    repo: Path,
    lens: str,
    notes_ref: str | None = None,
    state_dir: Path | None = None,
    history_depth: int = 200,
) -> tuple[dict[str, dict[str, Any]], dict[str, list[dict[str, Any]]], list[dict[str, Any]]]:
    """Return (latest_audit_by_path, audits_by_blob, prior_runs) for the given lens."""
    resolved_state = resolve_state_dir(repo, state_dir)
    cfg = load_config(repo, state_dir=resolved_state)
    resolved_notes_ref = notes_ref or cfg.get("notes_ref", DEFAULT_NOTES_REF)
    target_lens = lens.strip().lower()

    audited_by_path: dict[str, dict[str, Any]] = {}
    audited_by_blob: dict[str, list[dict[str, Any]]] = {}
    runs: list[dict[str, Any]] = []
    seen_run_ids: set[str] = set()

    # 1. Tree-state-first discovery (HEAD/.mallet/audits/*.json & state_dir/audits/*.json)
    for mpath, manifest, source in _collect_tree_state_manifests(repo, target_lens, resolved_state):
        mfiles = _extract_manifest_files(manifest)
        run_id = manifest.get("run_id")
        if isinstance(run_id, str) and run_id:
            seen_run_ids.add(run_id)
        _record_audit_entries(
            audited_by_path,
            audited_by_blob,
            mfiles,
            commit_sha=manifest.get("head_commit") or None,
            run_id=run_id,
            manifest_path=mpath,
            source=source,
            lens_version=_parse_lens_version(manifest.get("lens_version", 1)),
            scope_type=str(manifest.get("scope_type", "file")),
            created_at=str(manifest.get("created_at", "")),
            contract_blobs=manifest.get("contract_blobs"),
        )
        runs.append(
            {
                "run_id": run_id,
                "commit_sha": manifest.get("head_commit") or None,
                "manifests": [mpath],
                "files_loaded": len(mfiles),
                "source": source,
            }
        )

    # 2. Bounded git commit history walk for Mallet-* trailers (skipped when history_depth == 0)
    if history_depth != 0:
        log_args = ["log", "--format=%H%x1f%(trailers:only,unfold)%x1e"]
        if history_depth > 0:
            log_args.extend(["-n", str(history_depth)])
        proc = run_git(repo, log_args, check=False)
        if proc.returncode == 0 and proc.stdout:
            for record in proc.stdout.split("\x1e"):
                record = record.strip()
                if not record or "\x1f" not in record:
                    continue
                commit_sha, trailers_raw = record.split("\x1f", 1)
                commit_sha = commit_sha.strip()
                if not trailers_raw.strip():
                    continue
                trailers = parse_trailers(trailers_raw)
                lenses = [v.lower() for v in trailers.get("mallet-lens", [])]
                if target_lens not in lenses:
                    continue

                run_id = (trailers.get("mallet-run-id") or [None])[0]
                trailer_lv = _parse_lens_version((trailers.get("mallet-lens-version") or [1])[0])
                manifest_paths = trailers.get("mallet-audited-manifest", [])
                inline_files = _parse_inline_files_trailer(trailers.get("mallet-audited-files", []))

                loaded_count = 0
                for mpath in manifest_paths:
                    manifest = load_manifest(repo, mpath, commit_sha=commit_sha, state_dir=resolved_state)
                    if manifest is None:
                        continue
                    if str(manifest.get("lens", "")).lower() not in ("", target_lens):
                        continue
                    mfiles = _extract_manifest_files(manifest)
                    _record_audit_entries(
                        audited_by_path,
                        audited_by_blob,
                        mfiles,
                        commit_sha=commit_sha,
                        run_id=run_id or manifest.get("run_id"),
                        manifest_path=mpath,
                        source="commit-trailer",
                        lens_version=_parse_lens_version(manifest.get("lens_version", trailer_lv)),
                        scope_type=str(manifest.get("scope_type", "file")),
                        created_at=str(manifest.get("created_at", "")),
                        contract_blobs=manifest.get("contract_blobs"),
                    )
                    loaded_count += len(mfiles)

                if inline_files:
                    _record_audit_entries(
                        audited_by_path,
                        audited_by_blob,
                        inline_files,
                        commit_sha=commit_sha,
                        run_id=run_id,
                        manifest_path=None,
                        source="commit-inline-trailer",
                        lens_version=trailer_lv,
                    )
                    loaded_count += len(inline_files)

                if not (isinstance(run_id, str) and run_id in seen_run_ids):
                    if isinstance(run_id, str) and run_id:
                        seen_run_ids.add(run_id)
                    runs.append(
                        {
                            "run_id": run_id,
                            "commit_sha": commit_sha,
                            "manifests": manifest_paths,
                            "files_loaded": loaded_count,
                            "source": "commit-trailer",
                        }
                    )

    # 3. Optional git notes under refs/notes/mallet
    notes_list = run_git(repo, ["notes", f"--ref={resolved_notes_ref}", "list"], check=False)
    if notes_list.returncode == 0 and notes_list.stdout.strip():
        commit_order: dict[str, int] = {}
        log_shas = run_git(repo, ["rev-list", "HEAD"], check=False)
        if log_shas.returncode == 0:
            for idx, sha in enumerate(log_shas.stdout.splitlines()):
                commit_order[sha.strip()] = idx

        note_pairs: list[tuple[int, str, str]] = []
        for line in notes_list.stdout.splitlines():
            parts = line.strip().split()
            if len(parts) == 2:
                note_blob, target_commit = parts
                note_pairs.append((commit_order.get(target_commit, 10**9), note_blob, target_commit))
        note_pairs.sort(key=lambda item: item[0])

        for _, note_blob, target_commit in note_pairs:
            note_show = run_git(repo, ["show", note_blob], check=False)
            if note_show.returncode != 0 or not note_show.stdout.strip():
                continue
            note_text = note_show.stdout.strip()
            note_trailers = parse_trailers(note_text)
            note_lenses = [v.lower() for v in note_trailers.get("mallet-lens", [])]

            note_json: dict[str, Any] | None = None
            if note_text.startswith("{"):
                try:
                    parsed = json.loads(note_text)
                    if isinstance(parsed, dict):
                        note_json = parsed
                except json.JSONDecodeError:
                    note_json = None

            if note_json is not None:
                if str(note_json.get("lens", "")).lower() != target_lens:
                    continue
                run_id = note_json.get("run_id")
                mfiles = _extract_manifest_files(note_json)
                manifest_path = note_json.get("manifest")
                if not mfiles and isinstance(manifest_path, str):
                    manifest = load_manifest(repo, manifest_path, commit_sha=target_commit, state_dir=resolved_state)
                    if manifest:
                        mfiles = _extract_manifest_files(manifest)
                _record_audit_entries(
                    audited_by_path,
                    audited_by_blob,
                    mfiles,
                    commit_sha=target_commit,
                    run_id=run_id,
                    manifest_path=manifest_path,
                    source="git-note",
                    lens_version=_parse_lens_version(note_json.get("lens_version", 1)),
                    scope_type=str(note_json.get("scope_type", "file")),
                    created_at=str(note_json.get("created_at", "")),
                )
                runs.append(
                    {
                        "run_id": run_id,
                        "commit_sha": target_commit,
                        "manifests": [manifest_path] if manifest_path else [],
                        "files_loaded": len(mfiles),
                        "source": "git-note",
                    }
                )
            elif target_lens in note_lenses:
                run_id = (note_trailers.get("mallet-run-id") or [None])[0]
                manifest_paths = note_trailers.get("mallet-audited-manifest", [])
                loaded_count = 0
                for mpath in manifest_paths:
                    manifest = load_manifest(repo, mpath, commit_sha=target_commit, state_dir=resolved_state)
                    if manifest is None:
                        continue
                    mfiles = _extract_manifest_files(manifest)
                    _record_audit_entries(
                        audited_by_path,
                        audited_by_blob,
                        mfiles,
                        commit_sha=target_commit,
                        run_id=run_id or manifest.get("run_id"),
                        manifest_path=mpath,
                        source="git-note",
                        lens_version=_parse_lens_version(manifest.get("lens_version", 1)),
                        scope_type=str(manifest.get("scope_type", "file")),
                        created_at=str(manifest.get("created_at", "")),
                    )
                    loaded_count += len(mfiles)
                runs.append(
                    {
                        "run_id": run_id,
                        "commit_sha": target_commit,
                        "manifests": manifest_paths,
                        "files_loaded": loaded_count,
                        "source": "git-note",
                    }
                )

    return audited_by_path, audited_by_blob, runs


def compute_git_churn_90d(repo: Path) -> dict[str, int]:
    """Count commits touching each file in the last 90 days using NUL-delimited -z output; returns {} on shallow clones."""
    shallow_proc = run_git(repo, ["rev-parse", "--is-shallow-repository"], check=False)
    if shallow_proc.returncode == 0 and shallow_proc.stdout.strip().lower() == "true":
        return {}
    proc = run_git(
        repo,
        ["-c", "core.quotePath=false", "log", "--since=90 days ago", "--name-only", "--pretty=format:", "-z"],
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout:
        return {}
    counts: dict[str, int] = {}
    for raw_entry in proc.stdout.split("\0"):
        path = raw_entry.strip("\r\n")
        if path:
            counts[path] = counts.get(path, 0) + 1
    return counts


def _applicable_contract_rules(cfg: dict[str, Any], lens: str) -> list[dict[str, Any]]:
    raw_rules = cfg.get("contract_dependencies")
    if not isinstance(raw_rules, list):
        return []
    target_lens = lens.strip().lower()
    applicable: list[dict[str, Any]] = []
    for rule in raw_rules:
        if not isinstance(rule, dict):
            continue
        contracts = rule.get("contracts")
        dependents = rule.get("dependents")
        if not isinstance(contracts, list) or not isinstance(dependents, list):
            continue
        rule_lenses = rule.get("lenses")
        if isinstance(rule_lenses, list) and rule_lenses:
            if target_lens not in {str(x).strip().lower() for x in rule_lenses if str(x).strip()}:
                continue
        applicable.append(
            {
                "name": str(rule.get("name") or "contract"),
                "contracts": [str(c) for c in contracts if str(c).strip()],
                "dependents": [str(d) for d in dependents if str(d).strip()],
            }
        )
    return applicable


def _matching_contracts_for_file(
    rel_path: str,
    rules: list[dict[str, Any]],
    snapshot_blobs: dict[str, str],
) -> tuple[dict[str, str], list[str]]:
    """Return ({contract_path: blob_sha}, contract_patterns) for all rules where rel_path is a dependent."""
    matched_patterns: list[str] = []
    for rule in rules:
        if any(_match_pattern(rel_path, dep) for dep in rule["dependents"]):
            matched_patterns.extend(rule["contracts"])
    if not matched_patterns:
        return {}, []
    contracts: dict[str, str] = {}
    for c_path, sha in snapshot_blobs.items():
        if any(_match_pattern(c_path, pat) for pat in matched_patterns):
            contracts[c_path] = sha
    return contracts, matched_patterns


def _stale_contracts_for_file(
    rel_path: str,
    audited_entry: dict[str, Any],
    rules: list[dict[str, Any]],
    current_blobs: dict[str, str],
) -> list[dict[str, str]]:
    if not rules:
        return []
    current_contracts, matched_patterns = _matching_contracts_for_file(rel_path, rules, current_blobs)
    if not matched_patterns:
        return []
    recorded_all = audited_entry.get("contract_blobs") or {}
    recorded_relevant = {
        c_path: sha
        for c_path, sha in recorded_all.items()
        if any(_match_pattern(c_path, pat) for pat in matched_patterns)
    }
    stale: list[dict[str, str]] = []
    for c_path in sorted(set(current_contracts.keys()) | set(recorded_relevant.keys())):
        cur_sha = current_contracts.get(c_path)
        rec_sha = recorded_relevant.get(c_path)
        if cur_sha is None and rec_sha is not None:
            stale.append({"contract": c_path, "reason": "deleted"})
        elif cur_sha is not None and rec_sha is None:
            stale.append({"contract": c_path, "reason": "added"})
        elif cur_sha != rec_sha:
            stale.append({"contract": c_path, "reason": "modified"})
    return stale


def _score_file(
    path: str,
    status: str,
    churn: int,
    priority_paths: list[str],
    extra_reason: str | None = None,
) -> tuple[int, str]:
    base_weights = {
        "modified_since_audit": 100,
        "stale_lens_version": 80,
        "stale_dependency": 70,
        "never_audited": 50,
        "renamed_since_audit": 10,
    }
    score = base_weights.get(status, 0)
    reasons = [extra_reason or status]

    if priority_paths and any(_match_pattern(path, pat) for pat in priority_paths):
        score += 50
        reasons.append("priority_path")

    if churn > 0:
        churn_boost = min(churn * 5, 50)
        score += churn_boost
        reasons.append(f"churn_90d={churn}")

    return score, ", ".join(reasons)


def _find_moved_source(
    cur_sha: str,
    audited_by_blob: dict[str, list[dict[str, Any]]],
    current_head_blobs: dict[str, str],
) -> dict[str, Any] | None:
    """Return a prior audit entry only if the file is non-empty and its prior path no longer exists in HEAD."""
    if cur_sha == EMPTY_BLOB_SHA:
        return None
    candidates = audited_by_blob.get(cur_sha, [])
    for entry in candidates:
        prior_path = entry.get("path")
        if isinstance(prior_path, str) and prior_path not in current_head_blobs:
            return entry
    return None


def scan_repo(
    repo: Path | None,
    lens: str,
    limit: int | None = None,
    include_up_to_date: bool = False,
    min_lens_version: int = 1,
    state_dir: Path | None = None,
    paths: list[str] | None = None,
    history_depth: int = 200,
    precomputed_blobs: dict[str, str] | None = None,
    precomputed_churn: dict[str, int] | None = None,
    snapshot: str | None = None,
) -> dict[str, Any]:
    root = resolve_repo_root(repo, require_git=True)
    resolved_state = resolve_state_dir(root, state_dir)
    cfg = load_config(root, state_dir=resolved_state)
    resolved_snapshot = resolve_snapshot(snapshot, cfg)
    patterns = load_ignore_patterns(root, state_dir=resolved_state)
    priority_paths = [str(p) for p in cfg.get("priority_paths", []) if p]
    contract_rules = _applicable_contract_rules(cfg, lens)
    all_blobs = (
        precomputed_blobs
        if precomputed_blobs is not None
        else list_snapshot_blobs(
            root,
            snapshot=resolved_snapshot,
            paths=paths,
            ignore_patterns=patterns,
            contract_patterns=_all_contract_patterns(cfg, lens=lens),
        )
    )
    churn_map = precomputed_churn if precomputed_churn is not None else compute_git_churn_90d(root)

    audited_by_path, audited_by_blob, prior_runs = collect_audit_history(
        root, lens=lens, state_dir=resolved_state, history_depth=history_depth
    )

    scoped_paths = [p for p in (paths or []) if p.strip()]
    actionable_items: list[dict[str, Any]] = []
    up_to_date: list[dict[str, Any]] = []
    modified_clusters: dict[str, list[str]] = {}
    counts = {
        "modified_since_audit": 0,
        "stale_lens_version": 0,
        "stale_dependency": 0,
        "never_audited": 0,
        "renamed_since_audit": 0,
    }
    ignored_count = 0
    total_in_scope = 0

    for path in sorted(all_blobs.keys()):
        if scoped_paths and not _matches_path_scope(path, scoped_paths):
            continue
        total_in_scope += 1
        if is_ignored(path, patterns):
            ignored_count += 1
            continue
        cur_sha = all_blobs[path]
        churn = churn_map.get(path, 0)
        prev = audited_by_path.get(path)

        if prev is not None:
            prev_lv = _parse_lens_version(prev.get("lens_version", 1))
            if prev["blob_sha"] != cur_sha:
                status = "modified_since_audit"
                score, reason = _score_file(path, status, churn, priority_paths)
                counts[status] += 1
                parent_dir = Path(path).parent.as_posix()
                modified_clusters.setdefault(parent_dir, []).append(path)
                actionable_items.append(
                    {
                        "path": path,
                        "status": status,
                        "current_blob_sha": cur_sha,
                        "audited_blob_sha": prev["blob_sha"],
                        "audited_lens_version": prev_lv,
                        "last_audit_run_id": prev.get("run_id"),
                        "last_audit_commit": prev.get("commit_sha"),
                        "priority_score": score,
                        "priority_reason": reason,
                    }
                )
            elif prev_lv < min_lens_version:
                status = "stale_lens_version"
                score, reason = _score_file(path, status, churn, priority_paths)
                counts[status] += 1
                actionable_items.append(
                    {
                        "path": path,
                        "status": status,
                        "current_blob_sha": cur_sha,
                        "audited_blob_sha": prev["blob_sha"],
                        "audited_lens_version": prev_lv,
                        "required_lens_version": min_lens_version,
                        "last_audit_run_id": prev.get("run_id"),
                        "last_audit_commit": prev.get("commit_sha"),
                        "priority_score": score,
                        "priority_reason": reason,
                    }
                )
            else:
                stale_contracts = _stale_contracts_for_file(path, prev, contract_rules, all_blobs)
                if stale_contracts:
                    status = "stale_dependency"
                    changed_names = ",".join(c["contract"] for c in stale_contracts)
                    score, reason = _score_file(
                        path, status, churn, priority_paths, extra_reason=f"stale_dependency({changed_names})"
                    )
                    counts[status] += 1
                    actionable_items.append(
                        {
                            "path": path,
                            "status": status,
                            "current_blob_sha": cur_sha,
                            "audited_blob_sha": prev["blob_sha"],
                            "audited_lens_version": prev_lv,
                            "stale_contracts": stale_contracts,
                            "last_audit_run_id": prev.get("run_id"),
                            "last_audit_commit": prev.get("commit_sha"),
                            "priority_score": score,
                            "priority_reason": reason,
                        }
                    )
                else:
                    up_to_date.append(
                        {
                            "path": path,
                            "status": "up_to_date",
                            "current_blob_sha": cur_sha,
                            "audited_blob_sha": prev["blob_sha"],
                            "audited_lens_version": prev_lv,
                            "last_audit_run_id": prev.get("run_id"),
                            "last_audit_commit": prev.get("commit_sha"),
                        }
                    )
            continue

        # Path not previously audited — only classify as rename if non-empty and old path is gone from HEAD
        renamed = _find_moved_source(cur_sha, audited_by_blob, all_blobs)
        if renamed is not None:
            prev_lv = _parse_lens_version(renamed.get("lens_version", 1))
            status = "stale_lens_version" if prev_lv < min_lens_version else "renamed_since_audit"
            score, reason = _score_file(path, status, churn, priority_paths)
            counts[status] += 1
            item: dict[str, Any] = {
                "path": path,
                "status": status,
                "previous_path": renamed.get("path"),
                "current_blob_sha": cur_sha,
                "audited_blob_sha": renamed["blob_sha"],
                "audited_lens_version": prev_lv,
                "last_audit_run_id": renamed.get("run_id"),
                "last_audit_commit": renamed.get("commit_sha"),
                "priority_score": score,
                "priority_reason": reason,
            }
            if status == "stale_lens_version":
                item["required_lens_version"] = min_lens_version
            actionable_items.append(item)
        else:
            status = "never_audited"
            score, reason = _score_file(path, status, churn, priority_paths)
            counts[status] += 1
            actionable_items.append(
                {
                    "path": path,
                    "status": status,
                    "current_blob_sha": cur_sha,
                    "audited_blob_sha": None,
                    "audited_lens_version": None,
                    "last_audit_run_id": None,
                    "last_audit_commit": None,
                    "priority_score": score,
                    "priority_reason": reason,
                }
            )

    actionable_items.sort(key=lambda item: (-item["priority_score"], item["path"]))
    prioritized = actionable_items[:limit] if (limit is not None and limit >= 0) else actionable_items

    clusters = [
        {"directory": d, "count": len(flist), "files": sorted(flist)}
        for d, flist in sorted(modified_clusters.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    ]

    result: dict[str, Any] = {
        "repo": str(root),
        "state_dir": str(resolved_state),
        "lens": lens,
        "snapshot": resolved_snapshot,
        "min_lens_version": min_lens_version,
        "path_filters": scoped_paths,
        "history_depth": history_depth,
        "summary": {
            "total_tracked": total_in_scope,
            "ignored": ignored_count,
            "modified_since_audit": counts["modified_since_audit"],
            "stale_lens_version": counts["stale_lens_version"],
            "stale_dependency": counts["stale_dependency"],
            "never_audited": counts["never_audited"],
            "renamed_since_audit": counts["renamed_since_audit"],
            "up_to_date": len(up_to_date),
            "actionable": len(actionable_items),
            "prior_audit_runs": len(prior_runs),
        },
        "clusters": clusters,
        "files": prioritized,
    }
    if include_up_to_date:
        result["up_to_date_files"] = up_to_date
    return result


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", value.strip().lower()).strip("-")
    return slug or "audit"


def record_audit(
    repo: Path | None,
    lens: str,
    files: list[str],
    mode: str = "pr",
    run_id: str | None = None,
    scope: list[str] | None = None,
    findings_summary: str | None = None,
    lens_version: int = 1,
    scope_type: str = "file",
    state_dir: Path | None = None,
    snapshot: str | None = None,
) -> dict[str, Any]:
    if mode not in ("pr", "issue", "hybrid", "note"):
        raise ValueError(f"Unsupported mode: {mode!r}. Expected one of pr, issue, hybrid, note.")
    if scope_type not in ("file", "subsystem"):
        raise ValueError(f"Unsupported scope_type: {scope_type!r}. Expected 'file' or 'subsystem'.")
    if lens_version < 1:
        raise ValueError("lens_version must be >= 1.")
    if not files:
        raise ValueError("At least one file path must be provided to record-audit.")

    root = resolve_repo_root(repo, require_git=True)
    resolved_state = resolve_state_dir(root, state_dir)
    cfg = load_config(root, state_dir=resolved_state)
    resolved_snapshot = resolve_snapshot(snapshot, cfg)
    audits_dir = resolved_state / "audits"
    audits_dir.mkdir(parents=True, exist_ok=True)

    resolved_run_id = validate_run_id(
        run_id or f"{dt.datetime.now(dt.timezone.utc).strftime('%Y%m%d')}-{_slugify(lens)}-{uuid.uuid4().hex[:6]}"
    )

    head_proc = run_git(root, ["rev-parse", "HEAD"], check=False)
    head_commit = head_proc.stdout.strip() if head_proc.returncode == 0 else ""

    resolved_paths: list[str] = []
    for raw_path in files:
        candidate = Path(raw_path)
        abs_path = candidate.resolve() if candidate.is_absolute() else (root / candidate).resolve()
        try:
            rel_path = abs_path.relative_to(root).as_posix()
        except ValueError as exc:
            raise ValueError(f"File is outside repository root {root}: {raw_path}") from exc
        if rel_path not in resolved_paths:
            resolved_paths.append(rel_path)

    file_blobs: dict[str, str] = {}
    if resolved_snapshot == "head":
        snapshot_blobs = list_tracked_blobs(root, ref="HEAD")
        missing_in_head = [p for p in resolved_paths if p not in snapshot_blobs]
        if missing_in_head:
            raise FileNotFoundError(
                f"Audited file is not in HEAD (use --snapshot worktree for uncommitted files): {', '.join(missing_in_head)}"
            )
        # Fail closed if any target file has uncommitted working-tree edits (or was deleted on disk),
        # so an uncommitted edit never silently counts as evidence about the committed HEAD blob.
        deleted_on_disk = [p for p in resolved_paths if not (root / p).is_file()]
        if deleted_on_disk:
            raise ValueError(
                f"Audited file has uncommitted deletion on disk in --snapshot head mode "
                f"(commit changes or use --snapshot worktree): {', '.join(deleted_on_disk)}"
            )
        worktree_hashes = _batch_hash_object(root, resolved_paths)
        dirty_files = [p for p in resolved_paths if worktree_hashes[p] != snapshot_blobs[p]]
        if dirty_files:
            raise ValueError(
                f"Audited file has uncommitted edits in --snapshot head mode "
                f"(commit changes first or use --snapshot worktree): {', '.join(dirty_files)}"
            )
        for rel_path in resolved_paths:
            file_blobs[rel_path] = snapshot_blobs[rel_path]
    else:
        for rel_path in resolved_paths:
            if not (root / rel_path).is_file():
                raise FileNotFoundError(f"Audited file does not exist: {rel_path}")
        file_blobs = _batch_hash_object(root, resolved_paths)
        snapshot_blobs = list_snapshot_blobs(root, snapshot="worktree")

    # Capture opt-in contract_dependencies blob snapshots for any audited dependent files
    contract_rules = _applicable_contract_rules(cfg, lens)
    contract_blobs: dict[str, str] = {}
    if contract_rules:
        for rel_path in resolved_paths:
            matched_c, _ = _matching_contracts_for_file(rel_path, contract_rules, snapshot_blobs)
            contract_blobs.update(matched_c)

    manifest_abs = ensure_contained_path(audits_dir, audits_dir / f"{resolved_run_id}.json")
    manifest_ref = _portable_manifest_ref(manifest_abs, root, resolved_state)

    manifest: dict[str, Any] = {
        "version": MALLET_VERSION,
        "run_id": resolved_run_id,
        "lens": lens,
        "lens_version": lens_version,
        "scope_type": scope_type,
        "mode": mode,
        "snapshot": resolved_snapshot,
        "created_at": utc_now_iso(),
        "head_commit": head_commit,
        "files": dict(sorted(file_blobs.items())),
    }
    if contract_blobs:
        manifest["contract_blobs"] = dict(sorted(contract_blobs.items()))
    if scope:
        manifest["scope"] = scope
    if findings_summary:
        manifest["findings_summary"] = findings_summary

    with state_lock(resolved_state, "audits"):
        atomic_write_json(manifest_abs, manifest)

    trailers = [
        ("Mallet-Version", str(MALLET_VERSION)),
        ("Mallet-Lens", lens),
        ("Mallet-Lens-Version", str(lens_version)),
        ("Mallet-Run-Id", resolved_run_id),
        ("Mallet-Audited-Manifest", manifest_ref),
        ("Mallet-Mode", mode),
    ]
    trailers_text = "\n".join(f"{k}: {v}" for k, v in trailers)

    return {
        "repo": str(root),
        "state_dir": str(resolved_state),
        "run_id": resolved_run_id,
        "lens": lens,
        "lens_version": lens_version,
        "scope_type": scope_type,
        "mode": mode,
        "snapshot": resolved_snapshot,
        "manifest_path": manifest_ref,
        "manifest_abs": str(manifest_abs),
        "files_recorded": len(file_blobs),
        "files": manifest["files"],
        "contract_blobs": contract_blobs,
        "trailers": dict(trailers),
        "trailers_text": trailers_text,
    }


def compact_audits(
    repo: Path | None,
    lens: str,
    state_dir: Path | None = None,
    dry_run: bool = False,
    prune_deleted: bool = False,
) -> dict[str, Any]:
    """Roll up per-lens manifests partitioned by lens_version (never inflating v1 files to v2) with optional dead-path pruning."""
    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    audits_dir = resolved_state / "audits"
    target_lens = lens.strip().lower()

    if not audits_dir.is_dir():
        return {
            "ok": True,
            "compacted": False,
            "dry_run": dry_run,
            "prune_deleted": prune_deleted,
            "lens": lens,
            "source_manifests": 0,
            "removed_manifests": [],
            "output_manifest": None,
            "output_manifests": [],
            "files_count": 0,
            "pruned_deleted_count": 0,
        }

    head_blobs = list_tracked_blobs(root, ref="HEAD") if prune_deleted else None

    with state_lock(resolved_state, "audits"):
        matched: list[tuple[Path, dict[str, Any]]] = []
        for mf in sorted(audits_dir.glob("*.json")):
            try:
                data = json.loads(mf.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                continue
            if isinstance(data, dict) and str(data.get("lens", "")).strip().lower() == target_lens:
                matched.append((mf, data))

        if len(matched) == 0 or (len(matched) == 1 and not prune_deleted):
            return {
                "ok": True,
                "compacted": False,
                "dry_run": dry_run,
                "prune_deleted": prune_deleted,
                "lens": lens,
                "source_manifests": len(matched),
                "removed_manifests": [],
                "output_manifest": _display_path(matched[0][0], root) if matched else None,
                "output_manifests": [_display_path(matched[0][0], root)] if matched else [],
                "files_count": len(_extract_manifest_files(matched[0][1])) if matched else 0,
                "pruned_deleted_count": 0,
            }

        # Sort oldest -> newest so the most recent audit per path always wins (never drop a newer lower-version blob audit)
        matched.sort(key=lambda item: (str(item[1].get("created_at", "")), _parse_lens_version(item[1].get("lens_version", 1)), str(item[1].get("run_id", ""))))

        latest_per_path: dict[str, dict[str, Any]] = {}
        for _, data in matched:
            lv = _parse_lens_version(data.get("lens_version", 1))
            created = str(data.get("created_at", ""))
            st = "subsystem" if data.get("scope_type") == "subsystem" else "file"
            md = data.get("mode") if isinstance(data.get("mode"), str) and data["mode"] in ("pr", "issue", "hybrid", "note") else "pr"
            for fpath, sha in _extract_manifest_files(data).items():
                prev = latest_per_path.get(fpath)
                if prev is None or (created, lv) >= (prev["created_at"], prev["lens_version"]):
                    latest_per_path[fpath] = {
                        "blob_sha": sha,
                        "lens_version": lv,
                        "created_at": created,
                        "scope_type": st,
                        "mode": md,
                    }

        head_proc = run_git(root, ["rev-parse", "HEAD"], check=False)
        head_commit = head_proc.stdout.strip() if head_proc.returncode == 0 else ""
        date_prefix = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d")

        # Group each path into the lens_version bucket of its most recent audit
        by_version: dict[int, dict[str, dict[str, Any]]] = {}
        pruned_deleted_count = 0
        for fpath, info in latest_per_path.items():
            if head_blobs is not None and fpath not in head_blobs:
                pruned_deleted_count += 1
                continue
            by_version.setdefault(info["lens_version"], {})[fpath] = info

        output_specs: list[tuple[Path, dict[str, Any]]] = []
        total_files = 0
        max_lv = max(by_version.keys()) if by_version else 1

        for lv in sorted(by_version.keys(), reverse=True):
            bucket_paths = by_version[lv]
            if not bucket_paths:
                continue
            filtered = {fpath: info["blob_sha"] for fpath, info in sorted(bucket_paths.items())}
            bucket_created_at = max((info["created_at"] for info in bucket_paths.values() if info["created_at"]), default=utc_now_iso())
            scope_type = "subsystem" if any(info["scope_type"] == "subsystem" for info in bucket_paths.values()) else "file"
            # Pick mode from the newest entry in this bucket
            newest_info = max(bucket_paths.values(), key=lambda i: i["created_at"])
            mode = newest_info["mode"]

            total_files += len(filtered)
            compact_run_id = validate_run_id(
                f"{date_prefix}-{_slugify(lens)}-v{lv}-compact-{uuid.uuid4().hex[:6]}"
            )
            out_path = ensure_contained_path(audits_dir, audits_dir / f"{compact_run_id}.json")
            consolidated: dict[str, Any] = {
                "version": MALLET_VERSION,
                "run_id": compact_run_id,
                "lens": lens,
                "lens_version": lv,
                "scope_type": scope_type,
                "mode": mode,
                "created_at": bucket_created_at,
                "head_commit": head_commit,
                "files": filtered,
            }
            output_specs.append((out_path, consolidated))

        removed_paths = [_display_path(p, root) for p, _ in matched]
        out_displays = [_display_path(p, root) for p, _ in output_specs]
        if not dry_run:
            written_resolved = {p.resolve() for p, _ in output_specs}
            for out_path, payload in output_specs:
                atomic_write_json(out_path, payload)
            for old_path, _ in matched:
                if old_path.resolve() not in written_resolved:
                    old_path.unlink(missing_ok=True)

    return {
        "ok": True,
        "compacted": True,
        "dry_run": dry_run,
        "prune_deleted": prune_deleted,
        "lens": lens,
        "source_manifests": len(matched),
        "removed_manifests": removed_paths,
        "output_manifest": out_displays[0] if out_displays else None,
        "output_manifests": out_displays,
        "files_count": total_files,
        "pruned_deleted_count": pruned_deleted_count,
        "max_lens_version": max_lv,
    }
