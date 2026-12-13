"""Tests for CoALA episodic failure memory distillation and path-triggered warning lookup."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from mallet_cli.episodic_memory import (
    distill_episodic_failures,
    load_episodic_episodes,
    query_episodic_warnings,
)
from mallet_cli.git_audit import init_repo
from mallet_cli.research_dedup import add_research_entry


def _git(repo: Path, *args: str) -> None:
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr}")


def _make_repo(tmp: Path) -> Path:
    repo = tmp / "repo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test User")
    (repo / "src" / "auth").mkdir(parents=True)
    (repo / "src" / "auth" / "token.py").write_text("TOKEN = 1\n", encoding="utf-8")
    (repo / "src" / "cache.py").write_text("CACHE = {}\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "feat: initial commit")
    return repo


class TestEpisodicMemory(unittest.TestCase):
    def test_distill_all_three_sources_and_idempotent_dedup(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = _make_repo(Path(td))
            state = Path(td) / "state"
            init_repo(repo, state_dir=state)

            # 1. Git revert commit touching src/auth/token.py
            (repo / "src" / "auth" / "token.py").write_text("TOKEN = 2\n", encoding="utf-8")
            _git(repo, "add", "src/auth/token.py")
            _git(repo, "commit", "-m", 'Revert "feat: rotate signing key"')

            # 2. Failed/discarded experiment row touching src/cache.py
            exp_dir = state / "experiments"
            exp_dir.mkdir(parents=True, exist_ok=True)
            (exp_dir / "exp-cache.jsonl").write_text(
                "\n".join(
                    [
                        json.dumps({"iteration": 1, "status": "keep", "hypothesis": "baseline", "files": ["src/cache.py"]}),
                        json.dumps(
                            {
                                "iteration": 2,
                                "status": "discard",
                                "hypothesis": "unbounded global dict cache",
                                "reason": "OOM under burst load",
                                "files": ["src/cache.py"],
                            }
                        ),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )

            # 3. Active research dead end watching src/auth/*.py
            add_research_entry(
                entry_id="security/jwt-none-alg",
                repo=repo,
                state_dir=state,
                title="JWT alg validation",
                summary="Checked unsigned JWT handling.",
                dead_end="Skip alg header verification",
                dead_end_reason="Allows alg=none signature bypass",
                watch_files=["src/auth/*.py"],
            )

            first = distill_episodic_failures(repo, state_dir=state, write=True)
            self.assertEqual(first["total_episodes"], 3)
            self.assertEqual(first["added_episodes"], 3)
            self.assertEqual(
                first["by_source"],
                {"git_revert": 1, "experiment_failure": 1, "research_dead_end": 1},
            )

            # Schema conformance for every distilled record
            schema = json.loads((REPO_ROOT / "schemas" / "episodic-memory.schema.json").read_text(encoding="utf-8"))
            req_keys = set(schema["required"])
            for ep in first["episodes"]:
                self.assertEqual(set(ep.keys()), req_keys)
                self.assertEqual(ep["version"], 1)

            # Second run is 100% idempotent (0 newly added)
            second = distill_episodic_failures(repo, state_dir=state, write=True)
            self.assertEqual(second["total_episodes"], 3)
            self.assertEqual(second["added_episodes"], 0)

    def test_query_episodic_warnings_exact_glob_and_prefix_matching(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = _make_repo(Path(td))
            state = Path(td) / "state"
            init_repo(repo, state_dir=state)

            add_research_entry(
                entry_id="auth/glob-watch",
                repo=repo,
                state_dir=state,
                title="Auth glob dead end",
                summary="Glob watch test.",
                dead_end="Cache tokens without TTL",
                dead_end_reason="Revoked tokens remain valid",
                watch_files=["src/auth/*.py"],
            )
            add_research_entry(
                entry_id="dir/prefix-watch",
                repo=repo,
                state_dir=state,
                title="Dir prefix dead end",
                summary="Prefix watch test.",
                dead_end="Mutate global state in src/auth",
                dead_end_reason="Cross-request contamination",
                watch_files=["src/auth"],
            )
            distill_episodic_failures(repo, state_dir=state, write=True)

            # Matches both glob ("src/auth/*.py") and directory prefix ("src/auth")
            hits = query_episodic_warnings(repo, paths=["./src/auth/token.py"], state_dir=state)
            self.assertEqual(len(hits), 2)
            # Non-matching file returns empty list
            self.assertEqual(query_episodic_warnings(repo, paths=["src/cache.py"], state_dir=state), [])

    def test_corrupt_and_missing_episodic_jsonl_resilience_and_validation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = _make_repo(Path(td))
            state = Path(td) / "state"
            init_repo(repo, state_dir=state)

            # Missing file -> []
            self.assertEqual(load_episodic_episodes(repo, state_dir=state), [])
            self.assertEqual(query_episodic_warnings(repo, paths=["src/cache.py"], state_dir=state), [])

            # Corrupt / non-dict lines skipped gracefully
            ep_file = state / "meta" / "episodic.jsonl"
            ep_file.parent.mkdir(parents=True, exist_ok=True)
            valid_ep = {
                "version": 1,
                "id": "ep-res-1234567890ab",
                "source": "research_dead_end",
                "recorded_at": "2026-12-12T00:00:00Z",
                "summary": "Bad cache",
                "lesson": "Avoid bad cache",
                "trigger_paths": ["src/cache.py"],
                "source_ref": "perf/bad-cache",
            }
            ep_file.write_text(
                "{broken json\n[1, 2, 3]\n" + json.dumps(valid_ep) + "\n",
                encoding="utf-8",
            )
            loaded = load_episodic_episodes(repo, state_dir=state)
            self.assertEqual(len(loaded), 1)
            self.assertEqual(loaded[0]["id"], "ep-res-1234567890ab")

            # Invalid limit_commits rejected
            for bad_limit in (0, -5, True, "10"):
                with self.assertRaises(ValueError):
                    distill_episodic_failures(repo, limit_commits=bad_limit, state_dir=state)  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
