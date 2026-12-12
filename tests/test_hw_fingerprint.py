"""Tests for zero-dependency hardware & runtime fingerprinting (`hw_fingerprint.py`)."""

from __future__ import annotations

import json
import os
import platform
import socket
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from mallet_cli.hw_fingerprint import collect_hw_fingerprint, compare_hw_fingerprints


class TestHwFingerprint(unittest.TestCase):
    def test_collect_hw_fingerprint_is_stable_and_privacy_safe(self) -> None:
        fp1 = collect_hw_fingerprint()
        fp2 = collect_hw_fingerprint()

        self.assertEqual(fp1, fp2)
        self.assertEqual(len(fp1["fingerprint_sha256"]), 64)
        self.assertIn(fp1["os"], ("darwin", "linux", "windows", "unknown"))
        self.assertIsInstance(fp1["arch"], str)
        self.assertTrue(fp1["arch"])
        self.assertIsInstance(fp1["cpu_model"], str)
        self.assertEqual(fp1["python_version"], platform.python_version())
        self.assertEqual(
            fp1["python_major_minor"],
            f"{sys.version_info.major}.{sys.version_info.minor}",
        )

        # Must never leak hostname, username, or local home path
        serialized = json.dumps(fp1)
        hostname = socket.gethostname()
        if hostname and len(hostname) > 3:
            self.assertNotIn(hostname, serialized)
        home_dir = str(Path.home())
        if home_dir and len(home_dir) > 3:
            self.assertNotIn(home_dir, serialized)
        user = os.environ.get("USER") or os.environ.get("USERNAME") or ""
        if user and len(user) > 3 and user.lower() not in ("root", "user", "admin"):
            self.assertNotIn(f"/{user}", serialized)
            self.assertNotIn(f"\\{user}", serialized)

        # Self-comparison reports none / compatible
        cmp_self = compare_hw_fingerprints(fp1, fp2)
        self.assertTrue(cmp_self["compatible"])
        self.assertEqual(cmp_self["severity"], "none")
        self.assertEqual(cmp_self["diffs"], [])

    def test_compare_hw_fingerprints_hard_mismatch_vs_soft_drift(self) -> None:
        base = {
            "os": "linux",
            "arch": "x86_64",
            "cpu_count": 8,
            "cpu_model": "AMD EPYC 7763",
            "python_version": "3.12.1",
            "python_major_minor": "3.12",
            "python_patch": "1",
            "fingerprint_sha256": "a" * 64,
        }

        # Soft drift: cpu_model + python_patch differ -> compatible=True, severity="warn"
        soft_cand = dict(base)
        soft_cand["cpu_model"] = "AMD EPYC 9654"
        soft_cand["python_version"] = "3.12.4"
        soft_cand["python_patch"] = "4"
        soft_res = compare_hw_fingerprints(base, soft_cand)
        self.assertTrue(soft_res["compatible"])
        self.assertEqual(soft_res["severity"], "warn")
        self.assertEqual(
            {d["field"] for d in soft_res["diffs"]},
            {"cpu_model", "python_patch"},
        )
        self.assertTrue(all(d["severity"] == "warn" for d in soft_res["diffs"]))

        # Hard mismatches: each of os, arch, python_major_minor, cpu_count triggers mismatch
        for field, bad_val in (
            ("os", "darwin"),
            ("arch", "arm64"),
            ("python_major_minor", "3.13"),
            ("cpu_count", 16),
        ):
            hard_cand = dict(base)
            hard_cand[field] = bad_val
            res = compare_hw_fingerprints(base, hard_cand)
            self.assertFalse(res["compatible"], f"Expected mismatch for {field}")
            self.assertEqual(res["severity"], "mismatch")
            self.assertTrue(
                any(d["field"] == field and d["severity"] == "mismatch" for d in res["diffs"])
            )

    def test_restricted_environment_fallback_never_crashes(self) -> None:
        with mock.patch("mallet_cli.hw_fingerprint.subprocess.run", side_effect=OSError("sandbox denied")):
            with mock.patch("mallet_cli.hw_fingerprint.platform.processor", return_value=""):
                fp = collect_hw_fingerprint()
                self.assertEqual(len(fp["fingerprint_sha256"]), 64)
                self.assertIsInstance(fp["cpu_model"], str)


if __name__ == "__main__":
    unittest.main()
