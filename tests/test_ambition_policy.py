"""Tests for the mechanical 4-tier Ambition Policy control plane (`mallet ambition`)."""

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


class TestAmbitionPolicyControlPlane(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name) / "repo"
        self.state = Path(self._tmp.name) / "state"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.email", "t@example.com"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.name", "T"], check=True)

        (self.repo / "src").mkdir()
        big_py = "\n".join(f"x_{i} = {i}" for i in range(560)) + "\n"
        (self.repo / "src" / "hot.py").write_text(big_py, encoding="utf-8")
        (self.repo / "src" / "cold.py").write_text("y = 1\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "."], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", "init"], check=True)

        # Give hot.py 3 commits of churn, keep cold.py at 1 commit
        for step in (1, 2):
            (self.repo / "src" / "hot.py").write_text(big_py + f"# rev {step}\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(self.repo), "add", "."], check=True)
            subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", f"hot rev {step}"], check=True)

        self.common = ["--repo", str(self.repo), "--state-dir", str(self.state), "--format", "json"]
        run_mallet("init", *self.common)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_ambition_show_set_and_mechanical_campaign_gates(self) -> None:
        # 1. Switch to high tier via `mallet ambition set --tier high`
        s_high = json.loads(run_mallet("ambition", "set", "--tier", "high", *self.common).stdout)
        self.assertTrue(s_high["ok"])
        self.assertEqual(s_high["effective_policy"]["min_impact_tier"], "major")
        self.assertEqual(s_high["effective_policy"]["min_blast_radius"], "subsystem")
        self.assertTrue(s_high["effective_policy"]["require_quantified_north_star"])

        # 2. Vague non-quantified north star is rejected fail-closed under high tier
        vague = run_mallet(
            "campaign", "init",
            "--campaign-id", "camp-vague",
            "--title", "Clean up code",
            "--area", "General cleanup",
            "--north-star", "Make the codebase cleaner and faster",
            "--impact-tier", "major",
            "--blast-radius", "subsystem",
            *self.common,
            check=False,
        )
        self.assertNotEqual(vague.returncode, 0)
        self.assertIn("NORTH_STAR_NOT_QUANTIFIED", vague.stderr)

        # 3. Impact tier below floor (`incremental`) is rejected fail-closed
        low_imp = run_mallet(
            "campaign", "init",
            "--campaign-id", "camp-low",
            "--title", "Small tweak",
            "--area", "Single file",
            "--north-star", "Cut latency by 20%",
            "--impact-tier", "incremental",
            "--blast-radius", "subsystem",
            *self.common,
            check=False,
        )
        self.assertNotEqual(low_imp.returncode, 0)
        self.assertIn("CAMPAIGN_IMPACT_TOO_LOW", low_imp.stderr)

        # 4. Blast radius below floor (`file`) is rejected fail-closed
        narrow_br = run_mallet(
            "campaign", "init",
            "--campaign-id", "camp-narrow",
            "--title", "Single file perf",
            "--area", "Single file",
            "--north-star", "Cut latency by 20%",
            "--impact-tier", "major",
            "--blast-radius", "file",
            *self.common,
            check=False,
        )
        self.assertNotEqual(narrow_br.returncode, 0)
        self.assertIn("CAMPAIGN_BLAST_RADIUS_TOO_NARROW", narrow_br.stderr)

        # 5. Quantified major/subsystem campaign succeeds under high tier!
        ok_camp = json.loads(
            run_mallet(
                "campaign", "init",
                "--campaign-id", "camp-major-sub",
                "--title", "Subsystem Latency 5x",
                "--area", "Hot core subsystem",
                "--north-star", "Cut p95 latency < 20ms (from 100ms)",
                "--impact-tier", "major",
                "--blast-radius", "subsystem",
                *self.common,
            ).stdout
        )
        self.assertTrue(ok_camp["ok"])
        run_mallet(
            "campaign", "add-milestone",
            "--campaign-id", "camp-major-sub",
            "--title", "Optimize hot path",
            "--lens", "efficiency",
            *self.common,
        )

        # 6. Under `high`, next advances `camp-major-sub`; under `moonshot` (requires breakthrough/repo),
        #    `camp-major-sub` is skipped and next routes to `run_autocritique` with moonshot-filtered AREAS!
        nxt_high = json.loads(run_mallet("next", *self.common).stdout)
        self.assertEqual(nxt_high["action"], "advance_campaign")
        self.assertEqual(nxt_high["targets"], ["camp-major-sub"])

        nxt_moon = json.loads(run_mallet("next", "--ambition", "moonshot", *self.common).stdout)
        self.assertEqual(nxt_moon["action"], "run_autocritique")
        self.assertEqual(nxt_moon["ambition"], "moonshot")
        for area in nxt_moon["details"]["strategic_dossier"]["candidate_areas"]:
            self.assertEqual(area["impact_tier"], "breakthrough")
            self.assertEqual(area["blast_radius"], "repo")

    def test_custom_min_churn_and_conservative_tier_direct_work(self) -> None:
        # 1. Conservative tier disables breaking monolith decomposition in autocritique
        d_cons = json.loads(run_mallet("autocritique", "--ambition", "conservative", *self.common).stdout)
        self.assertFalse(d_cons["ambition_policy"]["allow_breaking_refactor"])
        self.assertNotIn("area-monolith-decomposition", [a["area_id"] for a in d_cons["candidate_areas"]])

        # 2. Custom min_churn_90d=2 on standard tier filters out cold.py (churn=1) while keeping hot.py (churn=3)
        run_mallet("ambition", "set", "--tier", "standard", "--min-churn", "2", *self.common)
        nxt = json.loads(run_mallet("next", *self.common).stdout)
        self.assertEqual(nxt["action"], "audit_files")
        self.assertIn("src/hot.py", nxt["targets"])
        self.assertNotIn("src/cold.py", nxt["targets"])
        self.assertGreaterEqual(nxt["details"]["filtered_by_min_churn"], 1)

        # 3. Reset overrides restores standard min_churn_90d=0
        reset = json.loads(run_mallet("ambition", "set", "--reset-overrides", *self.common).stdout)
        self.assertEqual(reset["overrides"], {})
        self.assertEqual(reset["effective_policy"]["min_churn_90d"], 0)

        # 4. Text rendering of `mallet ambition show` works cleanly
        txt = run_mallet("ambition", "show", "--repo", str(self.repo), "--state-dir", str(self.state)).stdout
        self.assertIn("Mallet Ambition Policy", txt)
        self.assertIn("min_blast_radius", txt)


if __name__ == "__main__":
    unittest.main()
