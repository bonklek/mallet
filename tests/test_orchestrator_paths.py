"""Unit tests for worker path normalization and disjoint-ownership conflict detection."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from mallet_cli.orchestrator_paths import (  # noqa: E402
    READ_ONLY_ROLES,
    find_active_path_conflict,
    normalize_assigned_path,
    paths_overlap,
)


class TestOrchestratorPaths(unittest.TestCase):
    def test_normalize_assigned_path_variants(self) -> None:
        self.assertEqual(normalize_assigned_path(""), "")
        self.assertEqual(normalize_assigned_path("   "), "")
        self.assertEqual(normalize_assigned_path("."), ".")
        self.assertEqual(normalize_assigned_path("./"), ".")
        self.assertEqual(normalize_assigned_path("/"), ".")
        self.assertEqual(normalize_assigned_path("./src/a.py"), "src/a.py")
        self.assertEqual(normalize_assigned_path("src//sub/./a.py"), "src/sub/a.py")
        self.assertEqual(normalize_assigned_path("src\\sub\\a.py"), "src/sub/a.py")
        self.assertEqual(normalize_assigned_path("src/sub/../a.py"), "src/a.py")
        self.assertEqual(normalize_assigned_path("src/pkg/"), "src/pkg")

    def test_paths_overlap_exact_alias_nested_root_and_non_collisions(self) -> None:
        # Exact match & ./ alias
        self.assertTrue(paths_overlap("a.py", "a.py"))
        self.assertTrue(paths_overlap("./src/a.py", "src/a.py"))
        self.assertTrue(paths_overlap("src\\a.py", "src/a.py"))

        # Directory & nested child (both directions)
        self.assertTrue(paths_overlap("src", "src/sub/a.py"))
        self.assertTrue(paths_overlap("src/sub/a.py", "src"))
        self.assertTrue(paths_overlap("src/", "src/a.py"))

        # Repo root overlaps everything non-empty
        self.assertTrue(paths_overlap(".", "src/a.py"))
        self.assertTrue(paths_overlap("src/a.py", "./"))

        # Prefix non-collision & unrelated siblings MUST NOT overlap
        self.assertFalse(paths_overlap("src", "src_other/a.py"))
        self.assertFalse(paths_overlap("src_other/a.py", "src"))
        self.assertFalse(paths_overlap("src/a.py", "src/b.py"))
        self.assertFalse(paths_overlap("", "src/a.py"))
        self.assertFalse(paths_overlap("src/a.py", ""))

    def test_find_active_path_conflict_enforces_disjoint_writers_and_allows_reviewers(self) -> None:
        self.assertIn("verifier-reviewer", READ_ONLY_ROLES)

        workers = [
            {
                "worker_id": "impl-1",
                "role": "implementer",
                "status": "active",
                "assigned_paths": ["src/core", "README.md"],
            },
            {
                "worker_id": "impl-old",
                "role": "implementer",
                "status": "retired",
                "assigned_paths": ["src/legacy/mod.py"],
            },
            {
                "worker_id": "rev-1",
                "role": "verifier-reviewer",
                "status": "active",
                "assigned_paths": ["src/api/routes.py"],
            },
        ]

        # Active writer colliding with nested path of active implementer
        conflict = find_active_path_conflict(workers, "impl-2", "implementer", ["./src/core/engine.py"])
        self.assertIsNotNone(conflict)
        assert conflict is not None
        self.assertEqual(conflict["conflict_worker_id"], "impl-1")
        self.assertEqual(conflict["conflict_role"], "implementer")
        self.assertEqual(conflict["candidate_path"], "src/core/engine.py")
        self.assertEqual(conflict["owner_path"], "src/core")

        # Prefix non-collision allowed
        self.assertIsNone(find_active_path_conflict(workers, "impl-2", "implementer", ["src/core_v2/engine.py"]))

        # Unrelated sibling allowed
        self.assertIsNone(find_active_path_conflict(workers, "impl-2", "implementer", ["docs/guide.md"]))

        # Retired worker does NOT block active writer
        self.assertIsNone(find_active_path_conflict(workers, "impl-2", "implementer", ["src/legacy/mod.py"]))

        # Active read-only verifier-reviewer allowed alongside active implementer on same path
        self.assertIsNone(find_active_path_conflict(workers, "rev-2", "verifier-reviewer", ["src/core/engine.py"]))

        # Active writer NOT blocked by active read-only verifier-reviewer on same path
        self.assertIsNone(find_active_path_conflict(workers, "impl-3", "implementer", ["src/api/routes.py"]))

        # Same worker re-checking its own paths does not conflict with itself
        self.assertIsNone(find_active_path_conflict(workers, "impl-1", "implementer", ["src/core/engine.py"]))

    def test_register_worker_enforces_path_conflict_and_allows_verifier_reviewer(self) -> None:
        from mallet_cli.orchestrator import register_worker

        with tempfile.TemporaryDirectory(prefix="mallet-paths-reg-") as td:
            repo = Path(td) / "repo"
            state = Path(td) / "state"
            repo.mkdir()
            state.mkdir()

            reg = register_worker(
                repo,
                worker_id="impl-1",
                role="implementer",
                objective_area="Core module",
                assigned_paths=["./src/core/"],
                state_dir=state,
            )
            self.assertEqual(reg["assigned_paths"], ["src/core"])

            # Exact, nested dir, and ./ alias overlaps MUST be rejected
            for bad_id, bad_path in (
                ("impl-exact", "src/core"),
                ("impl-child", "src/core/engine.py"),
                ("impl-dot", "./src/core/sub/mod.py"),
            ):
                with self.assertRaises(ValueError) as ctx:
                    register_worker(
                        repo,
                        worker_id=bad_id,
                        role="implementer",
                        objective_area="Conflicting edit",
                        assigned_paths=[bad_path],
                        state_dir=state,
                    )
                self.assertIn("Assigned path conflict", str(ctx.exception))
                self.assertIn("impl-1", str(ctx.exception))

            # Read-only verifier-reviewer on the same path MUST be allowed
            rev = register_worker(
                repo,
                worker_id="rev-1",
                role="verifier-reviewer",
                objective_area="Review core module",
                assigned_paths=["src/core/engine.py"],
                state_dir=state,
            )
            self.assertEqual(rev["status"], "active")
            self.assertEqual(rev["role"], "verifier-reviewer")


if __name__ == "__main__":
    unittest.main()
