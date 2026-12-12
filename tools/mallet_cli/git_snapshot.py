"""Low-level git subprocess, snapshot blob hashing, path matching, and atomic state primitives."""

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

EMPTY_BLOB_SHA = "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"
VALID_SNAPSHOTS = ("head", "worktree")
_RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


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


def resolve_snapshot(snapshot: str | None, cfg: dict[str, Any] | None = None) -> str:
    raw = snapshot if snapshot is not None else str((cfg or {}).get("default_snapshot", "head"))
    norm = raw.strip().lower()
    if norm not in VALID_SNAPSHOTS:
        raise ValueError(f"Unsupported snapshot {raw!r}; expected one of {VALID_SNAPSHOTS}")
    return norm


def _repo_object_format(repo: Path) -> str:
    """Return the Git repository object hash format ('sha1' or 'sha256'), defaulting to 'sha1'."""
    proc = run_git(repo, ["rev-parse", "--show-object-format"], check=False)
    if proc.returncode == 0:
        fmt = proc.stdout.strip().lower()
        if fmt == "sha256":
            return "sha256"
    return "sha1"


def _hash_symlink_blob(full: Path, object_format: str = "sha1") -> str:
    """Hash a symlink using exact Git symlink blob semantics without following the target."""
    raw = os.fsencode(os.readlink(full))
    payload = b"blob " + str(len(raw)).encode("ascii") + b"\x00" + raw
    hasher = hashlib.sha256 if object_format == "sha256" else hashlib.sha1
    return hasher(payload).hexdigest()


def _batch_hash_object(
    repo: Path,
    rel_paths: list[str],
    *,
    allow_vanished: bool = False,
    object_format: str | None = None,
) -> dict[str, str]:
    """Compute git blob SHAs for repo-relative on-disk files and symlinks.

    Symlinks (including dangling symlinks) are hashed directly via Git symlink blob
    semantics without following the link target. Regular files are hashed in a single
    `git hash-object --stdin-paths` subprocess.

    When allow_vanished=True, files/symlinks that disappear from disk between inventory
    and hashing are dropped and the batch is retried (up to 3 attempts), while genuine
    read failures on still-existing files raise GitError immediately.
    """
    if not rel_paths:
        return {}

    result: dict[str, str] = {}
    regular_paths: list[str] = []
    resolved_fmt: str | None = object_format
    for rel_path in rel_paths:
        full = repo / rel_path
        if full.is_symlink():
            if resolved_fmt is None:
                resolved_fmt = _repo_object_format(repo)
            try:
                result[rel_path] = _hash_symlink_blob(full, object_format=resolved_fmt)
            except OSError as exc:
                if allow_vanished and not full.is_symlink():
                    continue
                raise GitError(f"Failed to read symlink {rel_path}: {exc}") from exc
        else:
            regular_paths.append(rel_path)

    if not regular_paths:
        return result

    if any("\n" in p or "\r" in p for p in regular_paths):
        for rel_path in regular_paths:
            full = repo / rel_path
            if allow_vanished and not full.is_file():
                continue
            try:
                blob_proc = run_git(repo, ["hash-object", str(full)], check=True)
            except GitError:
                if allow_vanished and not full.is_file():
                    continue
                raise
            result[rel_path] = blob_proc.stdout.strip()
        return result

    remaining = list(regular_paths)
    for _attempt in range(3):
        if not remaining:
            return result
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
            result.update(zip(remaining, shas))
            return result

        if allow_vanished:
            still_present = [
                p for p in remaining if not (repo / p).is_symlink() and (repo / p).is_file()
            ]
            if len(still_present) < len(remaining):
                remaining = still_present
                continue

        raise GitError(f"git hash-object --stdin-paths failed: {proc.stderr.strip()}")

    raise GitError("git hash-object --stdin-paths failed after retries due to concurrent filesystem changes")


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
            full = repo / entry
            if full.is_symlink() or full.is_file():
                seen[entry] = None
    return _batch_hash_object(
        repo,
        sorted(seen.keys()),
        allow_vanished=True,
        object_format=_repo_object_format(repo) if any((repo / p).is_symlink() for p in seen) else "sha1",
    )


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
