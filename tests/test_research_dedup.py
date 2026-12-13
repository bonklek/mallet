"""Tests for remispec-style non-duplicated research registry."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
MALLET_BIN = REPO_ROOT / "tools" / "mallet.py"


def run_mallet(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(MALLET_BIN), *args],
        capture_output=True,
        text=True,
        check=check,
    )


class TestResearchDedup(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name)
        run_mallet("init", "--repo", str(self.repo))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_create_lookup_update_and_append_dead_ends(self) -> None:
        # Create canonical entry
        res1 = run_mallet(
            "research",
            "add",
            "--id",
            "caching/stale-while-revalidate",
            "--title",
            "Stale-while-revalidate HTTP caching",
            "--summary",
            "Serve cached response immediately while refreshing asynchronously.",
            "--tags",
            "http",
            "caching",
            "latency",
            "--evidence",
            "Reduced p99 latency from 420ms to 35ms in staging.",
            "--source",
            "RFC 5861",
            "--repo",
            str(self.repo),
            "--format",
            "json",
        )
        data1 = json.loads(res1.stdout)
        self.assertTrue(data1["ok"])
        self.assertEqual(data1["action"], "created")
        self.assertEqual(data1["path"], ".mallet/research/caching/stale-while-revalidate.json")

        # Update same canonical ID with a dead end and new evidence (no duplicate file created)
        res2 = run_mallet(
            "research",
            "add",
            "--id",
            "caching/stale-while-revalidate",
            "--dead-end",
            "In-process LRU dict without TTL jitter",
            "--reason",
            "Caused thundering herd every 60s under load test",
            "--commit",
            "abc1234",
            "--lens",
            "efficiency",
            "--repo",
            str(self.repo),
            "--format",
            "json",
        )
        data2 = json.loads(res2.stdout)
        self.assertTrue(data2["ok"])
        self.assertEqual(data2["action"], "updated")
        self.assertTrue(data2["dead_end_added"])
        self.assertEqual(len(data2["entry"]["evidence"]), 1)
        self.assertEqual(len(data2["entry"]["dead_ends"]), 1)

        # Lookup by keyword and tag
        lookup = json.loads(
            run_mallet(
                "research",
                "lookup",
                "thundering herd latency",
                "--tags",
                "caching",
                "--repo",
                str(self.repo),
                "--format",
                "json",
            ).stdout
        )
        self.assertEqual(lookup["match_count"], 1)
        self.assertEqual(lookup["matches"][0]["id"], "caching/stale-while-revalidate")
        self.assertEqual(lookup["matches"][0]["dead_ends_count"], 1)

    def test_near_duplicate_is_blocked_unless_allowed(self) -> None:
        run_mallet(
            "research",
            "add",
            "--id",
            "lean4/omega-nonlinear",
            "--title",
            "Lean 4 omega nonlinear arithmetic workaround",
            "--tags",
            "lean4",
            "omega",
            "arithmetic",
            "--repo",
            str(self.repo),
        )

        # Attempt to create a second entry with a different ID but near-identical title/tags
        blocked = run_mallet(
            "research",
            "add",
            "--id",
            "lean4/omega-nonlinear-v2",
            "--title",
            "Lean 4 omega nonlinear arithmetic workaround v2",
            "--tags",
            "lean4",
            "omega",
            "arithmetic",
            "--repo",
            str(self.repo),
            "--format",
            "json",
            check=False,
        )
        self.assertEqual(blocked.returncode, 2)
        payload = json.loads(blocked.stdout)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["action"], "duplicate_blocked")
        self.assertEqual(payload["similar_entries"][0]["id"], "lean4/omega-nonlinear")

    def test_invalid_id_rejected(self) -> None:
        proc = run_mallet(
            "research",
            "add",
            "--id",
            "no-slash-id",
            "--title",
            "Invalid",
            "--repo",
            str(self.repo),
            check=False,
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("domain/slug", proc.stderr)

    def test_aliases_index_and_stale_dead_ends_in_git_repo(self) -> None:
        # Turn self.repo into a git repo to test git diff invalidation
        subprocess.run(["git", "-C", str(self.repo), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.email", "t@example.com"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.name", "T"], check=True)
        (self.repo / "src").mkdir()
        (self.repo / "src" / "cache.py").write_text("CACHE_SIZE = 10\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "src/cache.py"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", "init cache"], check=True)

        # Create sharded entry with aliases and watched-file dead_end
        add_res = json.loads(
            run_mallet(
                "research",
                "add",
                "--id",
                "caching/swr-layer",
                "--title",
                "SWR layer design",
                "--aliases",
                "http/stale-revalidation",
                "swr-cache",
                "--dead-end",
                "Fixed-size LRU dict",
                "--reason",
                "Evicted hot keys too early",
                "--watch-files",
                "src/cache.py",
                "--repo",
                str(self.repo),
                "--format",
                "json",
            ).stdout
        )
        self.assertTrue(add_res["ok"])
        self.assertEqual(add_res["path"], ".mallet/research/caching/swr-layer.json")

        # Conflict-free guarantee: research add does NOT create/mutate INDEX.json
        index_path = self.repo / ".mallet" / "research" / "INDEX.json"
        self.assertFalse(index_path.exists())

        # Empty query lookup ("") and --all list all entries instead of returning 0
        empty_lookup = json.loads(
            run_mallet("research", "lookup", "", "--repo", str(self.repo), "--format", "json").stdout
        )
        self.assertEqual(empty_lookup["match_count"], 1)
        self.assertEqual(empty_lookup["matches"][0]["id"], "caching/swr-layer")

        # Lookup by alias finds the canonical entry
        lookup = json.loads(
            run_mallet(
                "research",
                "lookup",
                "http/stale-revalidation",
                "--repo",
                str(self.repo),
                "--format",
                "json",
            ).stdout
        )
        self.assertEqual(lookup["match_count"], 1)
        self.assertEqual(lookup["matches"][0]["id"], "caching/swr-layer")
        self.assertIn("exact_alias", lookup["matches"][0]["matched_on"])

        # Attempting to add another entry with a colliding alias is blocked
        dup = run_mallet(
            "research",
            "add",
            "--id",
            "http/stale-revalidation",
            "--title",
            "Unrelated title",
            "--repo",
            str(self.repo),
            "--format",
            "json",
            check=False,
        )
        self.assertEqual(dup.returncode, 2)

        # Before watched file changes, check-stale is clean
        stale0 = run_mallet("research", "check-stale", "--repo", str(self.repo), "--format", "json")
        self.assertTrue(json.loads(stale0.stdout)["ok"])

        # Modify watched file and commit -> check-stale flags the dead_end!
        (self.repo / "src" / "cache.py").write_text("CACHE_SIZE = 10000\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "src/cache.py"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", "increase cache size"], check=True)

        stale1 = run_mallet("research", "check-stale", "--repo", str(self.repo), "--format", "json", check=False)
        self.assertEqual(stale1.returncode, 2)
        stale_data = json.loads(stale1.stdout)
        self.assertEqual(stale_data["stale_count"], 1)
        self.assertEqual(stale_data["stale_dead_ends"][0]["id"], "caching/swr-layer")
        self.assertIn("src/cache.py", stale_data["stale_dead_ends"][0]["changed_files"])

        # Explicit reindex generates deterministic INDEX.json with alias mapping
        reidx1 = json.loads(
            run_mallet("research", "reindex", "--repo", str(self.repo), "--format", "json").stdout
        )
        self.assertEqual(reidx1["entry_count"], 1)
        self.assertTrue(index_path.is_file())
        content1 = index_path.read_text(encoding="utf-8")
        idx_data = json.loads(content1)
        self.assertEqual(idx_data["aliases"]["http/stale-revalidation"], "caching/swr-layer")

        run_mallet("research", "reindex", "--repo", str(self.repo))
        self.assertEqual(index_path.read_text(encoding="utf-8"), content1)

        # update-dead-end transitions stale dead_end to revisited and clears check-stale
        upd = json.loads(
            run_mallet(
                "research", "update-dead-end", "caching/swr-layer",
                "--index", "0", "--status", "revisited", "--note", "Re-evaluated with larger cache",
                "--repo", str(self.repo), "--format", "json",
            ).stdout
        )
        self.assertTrue(upd["ok"])
        self.assertEqual(upd["dead_end"]["status"], "revisited")

        stale2 = run_mallet("research", "check-stale", "--repo", str(self.repo), "--format", "json")
        self.assertTrue(json.loads(stale2.stdout)["ok"])
        self.assertEqual(list((self.repo / ".mallet").rglob("*.lock")), [])

    def test_check_stale_severity_and_unreachable_commit(self) -> None:
        tools_dir = REPO_ROOT / "tools"
        if str(tools_dir) not in sys.path:
            sys.path.insert(0, str(tools_dir))
        from mallet_cli.research_dedup import add_research_entry, check_stale_dead_ends

        subprocess.run(["git", "-C", str(self.repo), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.email", "t@example.com"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.name", "T"], check=True)
        (self.repo / "src").mkdir()
        (self.repo / "src" / "a.py").write_text("X = 1\n", encoding="utf-8")
        (self.repo / "src" / "b.py").write_text("Y = 1\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "src/a.py", "src/b.py"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", "init"], check=True)

        # 1. Dead end with reachable commit and watched file that will change -> high severity
        add_research_entry(
            entry_id="perf/watch-hit",
            repo=self.repo,
            title="Watched file invalidation",
            dead_end="Old cache",
            dead_end_reason="Too slow",
            watch_files=["src/a.py"],
        )

        # 2. Legacy dead end (no watched_file_hashes) with unreachable commit -> warning
        res_shallow = add_research_entry(
            entry_id="perf/shallow-commit",
            repo=self.repo,
            title="Shallow clone dead end",
            dead_end="Unreachable baseline approach",
            dead_end_reason="Failed on older branch",
            commit_sha="deadbeefdeadbeefdeadbeefdeadbeefdeadbeef",
            watch_files=["src/b.py"],
        )
        # Strip watched_file_hashes to simulate a legacy entry recorded before Wave 7
        legacy_path = self.repo / res_shallow["path"]
        legacy_doc = json.loads(legacy_path.read_text(encoding="utf-8"))
        legacy_doc["dead_ends"][0].pop("watched_file_hashes", None)
        legacy_path.write_text(json.dumps(legacy_doc, indent=2), encoding="utf-8")

        # Modify src/a.py so watch-hit triggers watched_files_changed
        (self.repo / "src" / "a.py").write_text("X = 2\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "src/a.py"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", "update a.py"], check=True)

        res = check_stale_dead_ends(repo=self.repo, max_age_days=90)
        self.assertFalse(res["ok"])
        self.assertEqual(res["stale_count"], 2)
        self.assertEqual(res["high_severity_count"], 1)
        self.assertEqual(res["warning_count"], 1)

        by_id = {item["id"]: item for item in res["stale_dead_ends"]}
        self.assertEqual(by_id["perf/watch-hit"]["reason"], "watched_files_changed")
        self.assertEqual(by_id["perf/watch-hit"]["severity"], "high")
        self.assertIn("src/a.py", by_id["perf/watch-hit"]["changed_files"])

        self.assertEqual(by_id["perf/shallow-commit"]["reason"], "commit_unreachable")
        self.assertEqual(by_id["perf/shallow-commit"]["severity"], "warning")
        self.assertIn("commit_unreachable", by_id["perf/shallow-commit"]["reasons"])

    def test_lookup_research_domain_and_status_filters(self) -> None:
        tools_dir = REPO_ROOT / "tools"
        if str(tools_dir) not in sys.path:
            sys.path.insert(0, str(tools_dir))
        from mallet_cli.research_dedup import add_research_entry, lookup_research

        add_research_entry(
            entry_id="caching/lru-eviction",
            repo=self.repo,
            title="LRU cache eviction strategy",
            summary="Cache tuning for latency",
            status="active",
        )
        add_research_entry(
            entry_id="caching/lfu-eviction",
            repo=self.repo,
            title="LFU cache eviction strategy",
            summary="Cache tuning superseded by LRU",
            status="superseded",
            allow_similar=True,
        )
        add_research_entry(
            entry_id="security/cache-poisoning",
            repo=self.repo,
            title="Cache key poisoning guard",
            summary="Prevent cache key injection",
            status="applied",
        )

        # Filter by domain only (wildcard)
        dom = lookup_research("", repo=self.repo, domain="caching")
        self.assertEqual(dom["match_count"], 2)
        self.assertEqual({m["id"] for m in dom["matches"]}, {"caching/lru-eviction", "caching/lfu-eviction"})

        # Filter by status only (query)
        st = lookup_research("cache", repo=self.repo, status="applied")
        self.assertEqual(st["match_count"], 1)
        self.assertEqual(st["matches"][0]["id"], "security/cache-poisoning")

        # Filter by both domain and status
        both = lookup_research("cache", repo=self.repo, domain="caching", status="superseded")
        self.assertEqual(both["match_count"], 1)
        self.assertEqual(both["matches"][0]["id"], "caching/lfu-eviction")

        # Invalid status raises ValueError
        with self.assertRaises(ValueError):
            lookup_research("", repo=self.repo, status="invalid-status")

    def test_watched_file_hashes_detects_change_on_shallow_clone(self) -> None:
        tools_dir = REPO_ROOT / "tools"
        if str(tools_dir) not in sys.path:
            sys.path.insert(0, str(tools_dir))
        from mallet_cli.research_dedup import add_research_entry, check_stale_dead_ends

        subprocess.run(["git", "-C", str(self.repo), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.email", "t@example.com"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.name", "T"], check=True)
        (self.repo / "src").mkdir()
        (self.repo / "src" / "a.py").write_text("X = 1\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "src/a.py"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", "init"], check=True)

        # Record dead end with watched file -> snapshots watched_file_hashes
        res = add_research_entry(
            entry_id="perf/shallow-hash",
            repo=self.repo,
            title="Hash-tracked watched file",
            dead_end="Memoize globally",
            dead_end_reason="OOMs on large graphs",
            watch_files=["src/a.py"],
        )
        de = res["entry"]["dead_ends"][0]
        self.assertIn("watched_file_hashes", de)
        self.assertIn("src/a.py", de["watched_file_hashes"])
        self.assertEqual(len(de["watched_file_hashes"]["src/a.py"]), 64)

        # Replace tested_at_commit with an unreachable fake SHA (simulating --depth=1 shallow clone)
        entry_path = self.repo / res["path"]
        doc = json.loads(entry_path.read_text(encoding="utf-8"))
        doc["dead_ends"][0]["tested_at_commit"] = "000000000000000000000000000000000000dead"
        entry_path.write_text(json.dumps(doc, indent=2), encoding="utf-8")

        # While src/a.py is unchanged, check_stale_dead_ends is clean (no false commit_unreachable!)
        clean = check_stale_dead_ends(repo=self.repo, max_age_days=90)
        self.assertTrue(clean["ok"])
        self.assertEqual(clean["stale_count"], 0)

        # Modify src/a.py -> detects watched_files_changed (severity: high) even with unreachable commit!
        (self.repo / "src" / "a.py").write_text("X = 42\n", encoding="utf-8")
        stale = check_stale_dead_ends(repo=self.repo, max_age_days=90)
        self.assertFalse(stale["ok"])
        self.assertEqual(stale["stale_count"], 1)
        self.assertEqual(stale["high_severity_count"], 1)
        item = stale["stale_dead_ends"][0]
        self.assertEqual(item["reason"], "watched_files_changed")
        self.assertEqual(item["severity"], "high")
        self.assertEqual(item["changed_files"], ["src/a.py"])

    def test_glob_addition_invalidates_dead_end_on_shallow_clone(self) -> None:
        tools_dir = REPO_ROOT / "tools"
        if str(tools_dir) not in sys.path:
            sys.path.insert(0, str(tools_dir))
        from mallet_cli.research_dedup import add_research_entry, check_stale_dead_ends

        subprocess.run(["git", "-C", str(self.repo), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.email", "t@example.com"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.name", "T"], check=True)
        (self.repo / "src" / "auth").mkdir(parents=True)
        (self.repo / "src" / "auth" / "login.py").write_text("def login(): pass\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "src/auth/login.py"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", "init auth"], check=True)

        res = add_research_entry(
            entry_id="security/auth-glob-watch",
            repo=self.repo,
            title="Auth handlers glob watch",
            dead_end="Global middleware bypass",
            dead_end_reason="Broke token rotation",
            watch_files=["src/auth/*.py"],
        )
        # Simulate --depth=1 shallow clone with unreachable tested_at_commit
        entry_path = self.repo / res["path"]
        doc = json.loads(entry_path.read_text(encoding="utf-8"))
        doc["dead_ends"][0]["tested_at_commit"] = "000000000000000000000000000000000000dead"
        entry_path.write_text(json.dumps(doc, indent=2), encoding="utf-8")

        # Clean before any new file is added
        self.assertTrue(check_stale_dead_ends(repo=self.repo, max_age_days=90)["ok"])

        # Add a NEW file matching src/auth/*.py -> triggers high-severity invalidation!
        (self.repo / "src" / "auth" / "new_handler.py").write_text("def handle(): pass\n", encoding="utf-8")
        stale = check_stale_dead_ends(repo=self.repo, max_age_days=90)
        self.assertFalse(stale["ok"])
        self.assertEqual(stale["stale_count"], 1)
        self.assertEqual(stale["high_severity_count"], 1)
        item = stale["stale_dead_ends"][0]
        self.assertEqual(item["reason"], "watched_files_changed")
        self.assertEqual(item["severity"], "high")
        self.assertIn("src/auth/new_handler.py", item["changed_files"])

    def test_glob_expansion_respects_ignores_for_node_modules_and_venv(self) -> None:
        tools_dir = REPO_ROOT / "tools"
        if str(tools_dir) not in sys.path:
            sys.path.insert(0, str(tools_dir))
        from mallet_cli.research_dedup import add_research_entry, check_stale_dead_ends

        subprocess.run(["git", "-C", str(self.repo), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.email", "t@example.com"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.name", "T"], check=True)
        (self.repo / "src").mkdir()
        (self.repo / "src" / "app.py").write_text("X = 1\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "src/app.py"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", "init"], check=True)

        add_research_entry(
            entry_id="perf/recursive-glob-watch",
            repo=self.repo,
            title="Recursive python watch",
            dead_end="Global monkeypatch",
            dead_end_reason="Broke imports",
            watch_files=["**/*.py"],
        )

        # Adding files under ignored directories must NOT trigger watched_files_changed
        (self.repo / "node_modules" / "pkg").mkdir(parents=True)
        (self.repo / "node_modules" / "pkg" / "a.py").write_text("print(1)\n", encoding="utf-8")
        (self.repo / ".venv" / "lib").mkdir(parents=True)
        (self.repo / ".venv" / "lib" / "b.py").write_text("print(2)\n", encoding="utf-8")

        clean = check_stale_dead_ends(repo=self.repo, max_age_days=90)
        self.assertTrue(clean["ok"], f"Expected ignored dirs not to invalidate: {clean}")
        self.assertEqual(clean["stale_count"], 0)

        # Adding a real source file DOES trigger watched_files_changed
        (self.repo / "src" / "new_mod.py").write_text("Y = 2\n", encoding="utf-8")
        stale = check_stale_dead_ends(repo=self.repo, max_age_days=90)
        self.assertFalse(stale["ok"])
        self.assertEqual(stale["stale_dead_ends"][0]["changed_files"], ["src/new_mod.py"])

    def test_lookup_research_dead_ends_only_filter(self) -> None:
        tools_dir = REPO_ROOT / "tools"
        if str(tools_dir) not in sys.path:
            sys.path.insert(0, str(tools_dir))
        from mallet_cli.research_dedup import add_research_entry, lookup_research

        add_research_entry(
            entry_id="caching/no-dead-ends",
            repo=self.repo,
            title="Clean caching finding",
            summary="Works great",
        )
        add_research_entry(
            entry_id="caching/active-dead-end",
            repo=self.repo,
            title="Active dead end finding",
            dead_end="Unbounded dict cache",
            dead_end_reason="OOMs after 1h",
            dead_end_status="active",
        )
        add_research_entry(
            entry_id="caching/revisited-dead-end",
            repo=self.repo,
            title="Revisited dead end finding",
            dead_end="Fixed-size ring buffer",
            dead_end_reason="Too small before refactor",
            dead_end_status="revisited",
        )

        res = lookup_research("", repo=self.repo, dead_ends_only=True)
        self.assertEqual(res["match_count"], 1)
        self.assertEqual(res["matches"][0]["id"], "caching/active-dead-end")
        self.assertEqual(len(res["matches"][0]["active_dead_ends"]), 1)
        self.assertEqual(res["matches"][0]["active_dead_ends"][0]["approach"], "Unbounded dict cache")

    def test_unicode_and_space_filenames_in_watched_globs_and_legacy_diff(self) -> None:
        tools_dir = REPO_ROOT / "tools"
        if str(tools_dir) not in sys.path:
            sys.path.insert(0, str(tools_dir))
        from mallet_cli.research_dedup import add_research_entry, check_stale_dead_ends

        subprocess.run(["git", "-C", str(self.repo), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.email", "t@example.com"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.name", "T"], check=True)
        (self.repo / "src").mkdir()
        (self.repo / "src" / "café.py").write_text("X = 1\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "src/café.py"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", "init unicode"], check=True)

        # 1. Hash-tracked dead end watching src/*.py
        res = add_research_entry(
            entry_id="i18n/unicode-watch",
            repo=self.repo,
            title="Unicode and space path watch",
            dead_end="ASCII-only parser",
            dead_end_reason="Failed on accented filenames",
            watch_files=["src/*.py"],
        )
        de = res["entry"]["dead_ends"][0]
        self.assertIn("src/café.py", de["watched_file_hashes"])

        # 2. Legacy dead end (no watched_file_hashes) to exercise git diff --name-only -z
        res_legacy = add_research_entry(
            entry_id="i18n/legacy-diff",
            repo=self.repo,
            title="Legacy git diff unicode watch",
            dead_end="Line-split diff",
            dead_end_reason="Quoted paths broke match",
            watch_files=["src/*.py"],
        )
        legacy_path = self.repo / res_legacy["path"]
        legacy_doc = json.loads(legacy_path.read_text(encoding="utf-8"))
        legacy_doc["dead_ends"][0].pop("watched_file_hashes", None)
        legacy_path.write_text(json.dumps(legacy_doc, indent=2), encoding="utf-8")

        # Clean initially
        self.assertTrue(check_stale_dead_ends(repo=self.repo, max_age_days=90)["ok"])

        # Modify src/café.py and add src/my file.py, commit both
        (self.repo / "src" / "café.py").write_text("X = 2\n", encoding="utf-8")
        (self.repo / "src" / "my file.py").write_text("Y = 1\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "src/café.py", "src/my file.py"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", "modify unicode and add space"], check=True)

        stale = check_stale_dead_ends(repo=self.repo, max_age_days=90)
        self.assertFalse(stale["ok"])
        self.assertEqual(stale["high_severity_count"], 2)
        by_id = {item["id"]: item for item in stale["stale_dead_ends"]}
        self.assertEqual(by_id["i18n/unicode-watch"]["severity"], "high")
        self.assertEqual(by_id["i18n/unicode-watch"]["changed_files"], ["src/café.py", "src/my file.py"])
        self.assertEqual(by_id["i18n/legacy-diff"]["severity"], "high")
        self.assertEqual(by_id["i18n/legacy-diff"]["changed_files"], ["src/café.py", "src/my file.py"])

    def test_security_watch_files_rejects_path_traversal_and_malformed_research_json(self) -> None:
        tools_dir = REPO_ROOT / "tools"
        if str(tools_dir) not in sys.path:
            sys.path.insert(0, str(tools_dir))
        from mallet_cli.research_dedup import (
            add_research_entry,
            check_research_file,
            check_stale_dead_ends,
        )

        # 1. Recording a watch_file escaping repo_root must raise ValueError
        with self.assertRaises(ValueError):
            add_research_entry(
                entry_id="security/traversal-test",
                repo=self.repo,
                title="Path traversal watch test",
                dead_end="Bad approach",
                dead_end_reason="Escapes repo",
                watch_files=["../../etc/passwd"],
            )

        # 2. Tampered watched_file_hashes on disk escaping repo_root must NOT read outside files
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as tf:
            tf.write("top-secret-outside-repo\n")
            outside_path = Path(tf.name)
        try:
            res = add_research_entry(
                entry_id="security/tampered-watch",
                repo=self.repo,
                title="Tampered watch hash entry",
                dead_end="Approach X",
                dead_end_reason="Reason X",
                watch_files=["src/safe.py"],
            )
            entry_path = self.repo / res["path"]
            doc = json.loads(entry_path.read_text(encoding="utf-8"))
            doc["dead_ends"][0]["watched_file_hashes"] = {str(outside_path): "0" * 64}
            entry_path.write_text(json.dumps(doc, indent=2), encoding="utf-8")

            stale = check_stale_dead_ends(repo=self.repo, max_age_days=90)
            self.assertFalse(stale["ok"])
            self.assertIn("path_outside_repo", stale["stale_dead_ends"][0]["reasons"][0])
        finally:
            outside_path.unlink(missing_ok=True)

        # 3. Non-dict top-level JSON in check_research_file must return ok=False without crashing
        bad_json = self.repo / "bad_research.json"
        bad_json.write_text("[]", encoding="utf-8")
        chk = check_research_file(bad_json, repo=self.repo)
        self.assertFalse(chk["ok"])
        self.assertTrue(any("object" in err.lower() for err in chk["errors"]))

    def test_entry_id_traversal_punctuation_and_unicode_queries(self) -> None:
        tools_dir = REPO_ROOT / "tools"
        if str(tools_dir) not in sys.path:
            sys.path.insert(0, str(tools_dir))
        from mallet_cli.research_dedup import add_research_entry, lookup_research

        # 1. Path traversal in entry_id is rejected
        for bad_id in ("../../evil", "../escape/slug", "domain/../../evil", "a/b/c", "/etc/passwd"):
            with self.subTest(bad_id=bad_id):
                with self.assertRaises(ValueError):
                    add_research_entry(entry_id=bad_id, repo=self.repo, title="Bad")

        # 2. Seed an entry with Unicode title/summary
        add_research_entry(
            entry_id="i18n/unicode-query",
            repo=self.repo,
            title="Café résumé normalization",
            summary="Handles 日本語 tokenization cleanly.",
        )

        # Punctuation-only queries must NOT false-positive match '/' or '-' in domain/slug
        for punct in ("/", "-", "---", "..."):
            res = lookup_research(punct, repo=self.repo)
            self.assertEqual(res["match_count"], 0, f"Punctuation query {punct!r} should not match")

        # Whitespace-only query acts as wildcard listing all entries
        ws = lookup_research("   ", repo=self.repo)
        self.assertEqual(ws["match_count"], 1)

        # Unicode queries match title/summary accurately
        uni1 = lookup_research("café", repo=self.repo)
        self.assertEqual(uni1["match_count"], 1)
        self.assertEqual(uni1["matches"][0]["id"], "i18n/unicode-query")

        uni2 = lookup_research("日本語", repo=self.repo)
        self.assertEqual(uni2["match_count"], 1)
        self.assertEqual(uni2["matches"][0]["id"], "i18n/unicode-query")

    def test_stale_dead_ends_ttl_bounds_malformed_timestamp_and_concurrent_writes(self) -> None:
        import concurrent.futures
        import threading

        tools_dir = REPO_ROOT / "tools"
        if str(tools_dir) not in sys.path:
            sys.path.insert(0, str(tools_dir))
        from mallet_cli.research_dedup import add_research_entry, check_stale_dead_ends

        # 1. Negative max_age_days raises ValueError
        with self.assertRaises(ValueError):
            check_stale_dead_ends(repo=self.repo, max_age_days=-1)

        # 2. Malformed added_at timestamp is flagged as invalid_timestamp (warning), not silently ignored
        res = add_research_entry(
            entry_id="ops/ts-check",
            repo=self.repo,
            title="Timestamp validation",
            dead_end="Broken approach",
            dead_end_reason="Failed",
        )
        entry_path = self.repo / res["path"]
        doc = json.loads(entry_path.read_text(encoding="utf-8"))
        doc["dead_ends"][0]["added_at"] = "not-a-valid-iso-timestamp"
        entry_path.write_text(json.dumps(doc, indent=2), encoding="utf-8")

        stale_ts = check_stale_dead_ends(repo=self.repo, max_age_days=90)
        self.assertFalse(stale_ts["ok"])
        self.assertEqual(stale_ts["stale_dead_ends"][0]["reason"], "invalid_timestamp")
        self.assertEqual(stale_ts["stale_dead_ends"][0]["severity"], "warning")

        # 3. max_age_days=0 flags any existing dead end with valid past timestamp
        doc["dead_ends"][0]["added_at"] = "2020-01-01T00:00:00Z"
        entry_path.write_text(json.dumps(doc, indent=2), encoding="utf-8")
        stale_zero = check_stale_dead_ends(repo=self.repo, max_age_days=0)
        self.assertFalse(stale_zero["ok"])
        self.assertEqual(stale_zero["stale_dead_ends"][0]["reason"], "age_exceeded")

        # 4. Concurrent writes to the same canonical entry preserve all evidence items cleanly
        add_research_entry(
            entry_id="concurrency/shared-entry",
            repo=self.repo,
            title="Concurrent evidence append",
        )
        n_workers = 8
        barrier = threading.Barrier(n_workers)

        def _append(idx: int) -> dict:
            barrier.wait()
            return add_research_entry(
                entry_id="concurrency/shared-entry",
                repo=self.repo,
                evidence=f"Concurrent evidence item #{idx}",
            )

        with concurrent.futures.ThreadPoolExecutor(max_workers=n_workers) as pool:
            results = list(pool.map(_append, range(n_workers)))

        self.assertTrue(all(r["ok"] for r in results))
        final_doc = json.loads(
            (self.repo / ".mallet" / "research" / "concurrency" / "shared-entry.json").read_text(encoding="utf-8")
        )
        self.assertEqual(len(final_doc["evidence"]), n_workers)
        self.assertEqual(list((self.repo / ".mallet").rglob("*.lock")), [])


if __name__ == "__main__":
    unittest.main()
