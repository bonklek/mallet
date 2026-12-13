"""Unit tests for the persistent digest-bound Review Queue (`mallet_cli.orchestrator_reviews`)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from mallet_cli.orchestrator import register_worker, retire_worker  # noqa: E402
from mallet_cli.orchestrator_reviews import (  # noqa: E402
    claim_review,
    enqueue_review,
    list_reviews,
    next_pending_review,
    record_review_verdict,
    render_reviews_text,
)


class TestOrchestratorReviews(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="mallet-reviews-test-")
        base = Path(self._tmp.name)
        self.repo = base / "repo"
        self.state = base / "state"
        self.repo.mkdir()
        self.state.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_author_retires_review_persists_pending_across_disk_reload(self) -> None:
        register_worker(
            self.repo,
            worker_id="alpha",
            role="implementer",
            objective_area="Core alpha",
            assigned_paths=["src/alpha.py"],
            state_dir=self.state,
        )
        rev = enqueue_review(
            self.repo,
            worker_id="alpha",
            assigned_paths=["./src/alpha.py"],
            artifact_digest="sha256:aaa111",
            campaign_id="camp-1",
            milestone_index=0,
            state_dir=self.state,
        )
        self.assertEqual(rev["status"], "pending")
        self.assertEqual(rev["assigned_paths"], ["src/alpha.py"])

        # Idempotent re-enqueue with identical (worker, paths, digest) does not duplicate
        dup = enqueue_review(
            self.repo,
            worker_id="alpha",
            assigned_paths=["src/alpha.py"],
            artifact_digest="sha256:aaa111",
            state_dir=self.state,
        )
        self.assertEqual(dup["review_id"], rev["review_id"])

        # Retire author -> review MUST remain pending on disk
        retire_worker(self.repo, worker_id="alpha", reason="Done", state_dir=self.state)
        nxt = next_pending_review(self.repo, state_dir=self.state)
        self.assertIsNotNone(nxt)
        assert nxt is not None
        self.assertEqual(nxt["review_id"], rev["review_id"])
        self.assertEqual(nxt["status"], "pending")

        # Verify zero home-path leakage in persisted reviews.json
        raw_text = (self.state / "orchestrator" / "reviews.json").read_text(encoding="utf-8")
        self.assertNotIn("/Users/", raw_text)
        self.assertNotIn("/home/", raw_text)
        self.assertNotIn(str(self.repo), raw_text)
        self.assertEqual(json.loads(raw_text)["repo"], ".")

    def test_two_authors_claim_approve_and_retire_queue_progression(self) -> None:
        for wid in ("alpha", "beta"):
            register_worker(
                self.repo,
                worker_id=wid,
                role="implementer",
                objective_area=f"Area {wid}",
                assigned_paths=[f"src/{wid}.py"],
                state_dir=self.state,
            )
        register_worker(
            self.repo,
            worker_id="rev-1",
            role="verifier-reviewer",
            objective_area="Independent review",
            state_dir=self.state,
        )

        rev_a = enqueue_review(
            self.repo,
            worker_id="alpha",
            assigned_paths=["src/alpha.py"],
            artifact_digest="sha256:a1",
            state_dir=self.state,
        )
        rev_b = enqueue_review(
            self.repo,
            worker_id="beta",
            assigned_paths=["src/beta.py"],
            artifact_digest="sha256:b1",
            state_dir=self.state,
        )

        # Oldest pending is alpha
        nxt1 = next_pending_review(self.repo, state_dir=self.state)
        self.assertIsNotNone(nxt1)
        assert nxt1 is not None
        self.assertEqual(nxt1["worker_id"], "alpha")

        # Reviewer claims alpha -> idempotent same reviewer allowed; second reviewer rejected
        claimed = claim_review(self.repo, rev_a["review_id"], "rev-1", state_dir=self.state)
        self.assertEqual(claimed["status"], "in_review")
        self.assertEqual(claimed["reviewer_id"], "rev-1")
        claimed_again = claim_review(self.repo, rev_a["review_id"], "rev-1", state_dir=self.state)
        self.assertEqual(claimed_again["review_id"], rev_a["review_id"])
        with self.assertRaises(ValueError):
            claim_review(self.repo, rev_a["review_id"], "rev-2", state_dir=self.state)

        # Immediately after alpha is claimed, next_pending_review surfaces beta!
        nxt2 = next_pending_review(self.repo, state_dir=self.state)
        self.assertIsNotNone(nxt2)
        assert nxt2 is not None
        self.assertEqual(nxt2["review_id"], rev_b["review_id"])

        # Reviewer approves alpha and retires -> alpha NEVER reappears, beta stays pending
        approved = record_review_verdict(
            self.repo,
            rev_a["review_id"],
            "rev-1",
            "approved",
            artifact_digest="sha256:a1",
            notes="LGTM",
            state_dir=self.state,
        )
        self.assertEqual(approved["status"], "approved")
        self.assertEqual(approved["verdict"], "approved")
        retire_worker(self.repo, worker_id="rev-1", reason="Finished alpha", state_dir=self.state)

        # Both authors retire -> beta STILL remains pending!
        retire_worker(self.repo, worker_id="alpha", reason="Done", state_dir=self.state)
        retire_worker(self.repo, worker_id="beta", reason="Done", state_dir=self.state)

        summary = list_reviews(self.repo, state_dir=self.state)
        self.assertEqual(summary["total"], 2)
        self.assertEqual(summary["pending_count"], 1)
        self.assertEqual(summary["approved_count"], 1)
        self.assertEqual(summary["next_pending"]["review_id"], rev_b["review_id"])
        self.assertIn("Mallet Review Queue", render_reviews_text(summary))

    def test_digest_change_reopens_review_and_mismatch_verdict_raises(self) -> None:
        rev1 = enqueue_review(
            self.repo,
            worker_id="alpha",
            assigned_paths=["src/alpha.py"],
            artifact_digest="sha256:v1",
            state_dir=self.state,
        )
        # Digest mismatch on verdict must raise ValueError
        with self.assertRaises(ValueError):
            record_review_verdict(
                self.repo,
                rev1["review_id"],
                "rev-1",
                "approved",
                artifact_digest="sha256:tampered",
                state_dir=self.state,
            )

        # Approve v1 cleanly
        record_review_verdict(
            self.repo,
            rev1["review_id"],
            "rev-1",
            "approved",
            artifact_digest="sha256:v1",
            state_dir=self.state,
        )
        self.assertIsNone(next_pending_review(self.repo, state_dir=self.state))

        # New digest v2 for same (worker, paths) opens a fresh pending review
        rev2 = enqueue_review(
            self.repo,
            worker_id="alpha",
            assigned_paths=["src/alpha.py"],
            artifact_digest="sha256:v2",
            state_dir=self.state,
        )
        self.assertNotEqual(rev2["review_id"], rev1["review_id"])
        self.assertEqual(rev2["status"], "pending")
        nxt = next_pending_review(self.repo, state_dir=self.state)
        self.assertIsNotNone(nxt)
        assert nxt is not None
        self.assertEqual(nxt["review_id"], rev2["review_id"])

        # Invalid verdict or unknown review_id raises ValueError
        with self.assertRaises(ValueError):
            record_review_verdict(self.repo, rev2["review_id"], "rev-1", "maybe", state_dir=self.state)
        with self.assertRaises(ValueError):
            claim_review(self.repo, "rev-does-not-exist", "rev-1", state_dir=self.state)

    def test_execution_scope_static_verdict_and_receipt_api_and_cli(self) -> None:
        import subprocess

        rev = enqueue_review(
            self.repo,
            worker_id="alpha",
            assigned_paths=["src/alpha.py"],
            artifact_digest="sha256:rec1",
            execution_scope="synthetic",
            static_verdict="safe",
            execution_receipt={"command_digest": "sha256:cmd0", "row_count": 10},
            state_dir=self.state,
        )
        self.assertEqual(rev["execution_scope"], "synthetic")
        self.assertEqual(rev["static_verdict"], "safe")
        self.assertEqual(rev["execution_receipt"], {"command_digest": "sha256:cmd0", "row_count": 10})

        with self.assertRaises(ValueError):
            enqueue_review(
                self.repo,
                worker_id="beta",
                assigned_paths=["src/beta.py"],
                static_verdict="invalid",
                state_dir=self.state,
            )
        with self.assertRaises(ValueError):
            record_review_verdict(
                self.repo,
                rev["review_id"],
                "rev-1",
                "approved",
                execution_receipt="not-a-dict",  # type: ignore[arg-type]
                state_dir=self.state,
            )

        mallet_cli = ROOT / "tools" / "mallet.py"
        proc = subprocess.run(
            [
                sys.executable,
                str(mallet_cli),
                "roster",
                "review-verdict",
                "--repo", str(self.repo),
                "--state-dir", str(self.state),
                "--review-id", rev["review_id"],
                "--reviewer-id", "rev-1",
                "--verdict", "approved",
                "--artifact-digest", "sha256:rec1",
                "--execution-scope", "offline",
                "--static-verdict", "safe",
                "--receipt-digest", "sha256:cmd42",
                "--row-count", "42",
                "--notes", "Verified offline",
                "--format", "json",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        verdict_doc = json.loads(proc.stdout)
        self.assertEqual(verdict_doc["status"], "approved")
        self.assertEqual(verdict_doc["execution_scope"], "offline")
        self.assertEqual(verdict_doc["static_verdict"], "safe")
        self.assertEqual(verdict_doc["execution_receipt"], {"command_digest": "sha256:cmd42", "row_count": 42})

        reloaded = list_reviews(self.repo, status="approved", state_dir=self.state)["reviews"][0]
        self.assertEqual(reloaded["execution_scope"], "offline")
        self.assertEqual(reloaded["static_verdict"], "safe")
        self.assertEqual(reloaded["execution_receipt"]["row_count"], 42)


if __name__ == "__main__":
    unittest.main()
