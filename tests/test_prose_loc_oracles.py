"""Tests for prose_audit_oracle.py and loc_reduction_oracle.py."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
LENSES_DIR = REPO_ROOT / "templates" / "lenses"
if str(LENSES_DIR) not in sys.path:
    sys.path.insert(0, str(LENSES_DIR))

import loc_reduction_oracle
import prose_audit_oracle


class TestProseAndLocOracles(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_prose_oracle_unweighted_metrics_and_fence_validation(self) -> None:
        md = (
            "# Spec\n\n"
            "This sentence is basically very long and obviously keeps going on and on "
            "with extra filler words so that it easily exceeds the twenty eight word limit "
            "and triggers an over-limit sentence warning.\n\n"
            "You should probably run `mallet doctor` before editing.\n\n"
            "```python\n"
            "# Code inside fences should basically be ignored and could maybe have long lines\n"
            "x = 1\n"
            "```\n"
        )
        metrics = prose_audit_oracle.analyze_prose_text(md, max_sentence_words=28)
        self.assertEqual(metrics["sentence_count"], 2)
        self.assertEqual(metrics["over_limit_sentence_count"], 1)
        self.assertEqual(metrics["over_limit_sentences"][0]["line"], 3)
        self.assertEqual(metrics["hedge_hit_count"], 2)  # basically, obviously (fence ignored)
        self.assertEqual(metrics["ambiguous_modal_count"], 1)  # should probably (fence ignored)
        self.assertEqual(metrics["unbalanced_code_fences"], 0)

        # Unbalanced code fence is detected
        unbalanced = prose_audit_oracle.analyze_prose_text("Intro.\n\n```bash\necho hi\n")
        self.assertEqual(unbalanced["unbalanced_code_fences"], 1)

    def test_prose_oracle_meaning_preservation_pass_and_fail_cli(self) -> None:
        before_text = (
            "Workers MUST run `mallet verify-lock check` and NEVER skip the 50ms timeout "
            "documented at https://example.org/spec.\n"
        )
        # Rewritten for clarity while retaining all technical tokens & normative keywords
        good_after = (
            "Before merging, workers MUST execute `mallet verify-lock check`.\n"
            "They MUST NEVER bypass the 50ms timeout (see https://example.org/spec).\n"
        )
        good_res = prose_audit_oracle.check_meaning_preservation(before_text, good_after)
        self.assertTrue(good_res["preserved"])
        self.assertEqual(good_res["retention_ratio"], 1.0)
        self.assertEqual(good_res["dropped_tokens"], [])

        # Gaming attempt: drops NEVER, 50ms, and command token
        bad_after = "Workers run checks and follow the timeout policy.\n"
        bad_res = prose_audit_oracle.check_meaning_preservation(before_text, bad_after)
        self.assertFalse(bad_res["preserved"])
        self.assertIn("NEVER", bad_res["dropped_tokens"])
        self.assertIn("50ms", bad_res["dropped_tokens"])
        self.assertIn("`mallet verify-lock check`", bad_res["dropped_tokens"])

        # CLI --json --before exits 0 on preserved, 1 on dropped constraints
        before_path = self.root / "before.md"
        good_path = self.root / "good.md"
        bad_path = self.root / "bad.md"
        before_path.write_text(before_text, encoding="utf-8")
        good_path.write_text(good_after, encoding="utf-8")
        bad_path.write_text(bad_after, encoding="utf-8")

        p_good = subprocess.run(
            [
                sys.executable,
                str(LENSES_DIR / "prose_audit_oracle.py"),
                str(good_path),
                "--before",
                str(before_path),
                "--json",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(p_good.returncode, 0, p_good.stderr)
        self.assertTrue(json.loads(p_good.stdout)["meaning_preservation"]["preserved"])

        p_bad = subprocess.run(
            [
                sys.executable,
                str(LENSES_DIR / "prose_audit_oracle.py"),
                str(bad_path),
                "--before",
                str(before_path),
                "--json",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(p_bad.returncode, 1)
        self.assertFalse(json.loads(p_bad.stdout)["meaning_preservation"]["preserved"])

    def test_prose_oracle_negation_polarity_guard(self) -> None:
        expected_note = (
            "Token and negation preservation is a heuristic guard and does not prove full semantic equivalence."
        )

        # 1. Uppercase MUST NOT -> MUST must fail with removed_negations
        res_upper = prose_audit_oracle.check_meaning_preservation(
            "Workers MUST NOT edit locked verifier files.\n",
            "Workers MUST edit locked verifier files.\n",
        )
        self.assertFalse(res_upper["preserved"])
        self.assertEqual(res_upper["removed_negations"], ["must not"])
        self.assertEqual(res_upper["added_negations"], [])
        self.assertEqual(res_upper["note"], expected_note)

        # 2. Lowercase must not -> must must fail with removed_negations
        res_lower = prose_audit_oracle.check_meaning_preservation(
            "Agents must not bypass the lock.\n",
            "Agents must bypass the lock.\n",
        )
        self.assertFalse(res_lower["preserved"])
        self.assertEqual(res_lower["removed_negations"], ["must not"])
        self.assertEqual(res_lower["added_negations"], [])

        # 3. SHOULD NOT -> SHOULD must fail with removed_negations
        res_should = prose_audit_oracle.check_meaning_preservation(
            "You SHOULD NOT skip tests.\n",
            "You SHOULD skip tests.\n",
        )
        self.assertFalse(res_should["preserved"])
        self.assertEqual(res_should["removed_negations"], ["should not"])
        self.assertEqual(res_should["added_negations"], [])

        # 4. Reverse edit MUST -> MUST NOT must fail with added_negations
        res_reverse = prose_audit_oracle.check_meaning_preservation(
            "Workers MUST run `mallet doctor`.\n",
            "Workers MUST NOT run `mallet doctor`.\n",
        )
        self.assertFalse(res_reverse["preserved"])
        self.assertEqual(res_reverse["removed_negations"], [])
        self.assertEqual(res_reverse["added_negations"], ["must not"])

        # 5. Case-preserving / equivalent negation count passes cleanly
        res_ok = prose_audit_oracle.check_meaning_preservation(
            "Agents must not skip `mallet doctor`.\n",
            "Before starting, agents MUST NOT skip `mallet doctor`.\n",
        )
        self.assertTrue(res_ok["preserved"])
        self.assertEqual(res_ok["removed_negations"], [])
        self.assertEqual(res_ok["added_negations"], [])
        self.assertEqual(res_ok["note"], expected_note)

    def test_loc_oracle_metrics_duplicates_and_fail_closed_test_count_drop(self) -> None:
        src_dir = self.root / "src"
        src_dir.mkdir()
        dup_block = (
            "def helper(x):\n"
            "    y = x + 1\n"
            "    z = y * 2\n"
            "    return z - 3\n"
        )
        (src_dir / "a.py").write_text(
            "# comment line\n\n" + dup_block + "\ndef test_one():\n    assert helper(1) == 1\n",
            encoding="utf-8",
        )
        (src_dir / "b.py").write_text(
            dup_block + "\ndef test_two():\n    assert helper(2) == 3\n",
            encoding="utf-8",
        )

        before = loc_reduction_oracle.analyze_loc([src_dir])
        self.assertEqual(before["file_count"], 2)
        self.assertEqual(before["source_loc"], 12)
        self.assertEqual(before["max_file_loc"], 6)
        self.assertEqual(before["duplicate_block_lines"], 4)
        self.assertEqual(before["test_case_count"], 2)

        # Collapse duplicate block while keeping both tests -> LOC_REDUCED, ok=True
        (src_dir / "b.py").write_text(
            "from a import helper\ndef test_two():\n    assert helper(2) == 3\n",
            encoding="utf-8",
        )
        after_good = loc_reduction_oracle.analyze_loc([src_dir])
        cmp_good = loc_reduction_oracle.compare_loc_snapshots(before, after_good)
        self.assertTrue(cmp_good["ok"])
        self.assertEqual(cmp_good["verdict"], "LOC_REDUCED")
        self.assertLess(cmp_good["source_loc_delta"], 0)
        self.assertEqual(cmp_good["duplicate_block_lines_delta"], -4)
        self.assertEqual(cmp_good["test_case_delta"], 0)

        # Gaming attempt: delete a test to reduce LOC -> fail closed TEST_COUNT_DROPPED
        (src_dir / "b.py").write_text("from a import helper\n", encoding="utf-8")
        before_json = self.root / "before.json"
        before_json.write_text(json.dumps(before), encoding="utf-8")
        proc = subprocess.run(
            [
                sys.executable,
                str(LENSES_DIR / "loc_reduction_oracle.py"),
                str(src_dir),
                "--before-json",
                str(before_json),
                "--json",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 1)
        data = json.loads(proc.stdout)
        self.assertFalse(data["comparison"]["ok"])
        self.assertEqual(data["comparison"]["verdict"], "TEST_COUNT_DROPPED")

    def test_prose_oracle_soft_wrap_negation_and_paragraph_boundaries(self) -> None:
        # Soft-wrapped Markdown paragraph (`must\nnot`) caught in both directions
        wrapped = "Operators must\nnot run before review.\n"
        unwrapped_pos = "Operators must run before review.\n"

        wrap_rm = prose_audit_oracle.check_meaning_preservation(wrapped, unwrapped_pos)
        self.assertFalse(wrap_rm["preserved"])
        self.assertEqual(wrap_rm["removed_negations"], ["must not"])

        wrap_add = prose_audit_oracle.check_meaning_preservation(unwrapped_pos, wrapped)
        self.assertFalse(wrap_add["preserved"])
        self.assertEqual(wrap_add["added_negations"], ["must not"])

        # Blank-line paragraph break and fenced code gap stay separate
        split_para = "Operators must\n\nnot run before review.\n"
        para_check = prose_audit_oracle.check_meaning_preservation(split_para, unwrapped_pos)
        self.assertEqual(para_check["removed_negations"], [])

        fenced_gap = "Operators must\n```\ncode\n```\nnot run before review.\n"
        fence_check = prose_audit_oracle.check_meaning_preservation(fenced_gap, unwrapped_pos)
        self.assertEqual(fence_check["removed_negations"], [])

    def test_prose_oracle_crlf_tilde_fences_and_html_comments(self) -> None:
        # 1. CRLF soft-wrapped negated modal + tilde fence (~~~~ closed by ~~~~~) + HTML comments
        crlf_doc = (
            "<!-- Internal note: basically just obviously ignore this very long HTML comment\r\n"
            "that spans multiple lines and should probably never count as prose. -->\r\n"
            "Operators must\r\nnot bypass `mallet doctor`.\r\n"
            "~~~~python\r\n"
            "# basically inside tilde fence\r\n"
            "~~~\r\n"
            "x = 1\r\n"
            "~~~~~\r\n"
            "<!-- single-line basically comment -->Clean sentence.\r\n"
        )
        metrics = prose_audit_oracle.analyze_prose_text(crlf_doc)
        self.assertEqual(metrics["unbalanced_code_fences"], 0)
        self.assertEqual(metrics["hedge_hit_count"], 0)
        self.assertEqual(metrics["ambiguous_modal_count"], 0)
        self.assertEqual(metrics["over_limit_sentence_count"], 0)

        # Soft-wrapped CRLF negation caught when flipped
        flipped = "Operators must bypass `mallet doctor`.\r\nClean sentence.\r\n"
        pres = prose_audit_oracle.check_meaning_preservation(crlf_doc, flipped)
        self.assertFalse(pres["preserved"])
        self.assertEqual(pres["removed_negations"], ["must not"])

    def test_loc_oracle_skips_symlinks_binaries_empty_dir_and_bad_before_json(self) -> None:
        scan_dir = self.root / "edge_src"
        scan_dir.mkdir()
        (scan_dir / "real.py").write_text("x = 1\ndef test_ok():\n    assert x == 1\n", encoding="utf-8")
        # Dangling file symlink, cyclic directory symlink, and binary .py file
        (scan_dir / "dangling.py").symlink_to("does_not_exist.py")
        (scan_dir / "loop_dir").symlink_to(scan_dir)
        (scan_dir / "binary.py").write_bytes(b"\x00\x01\x02binary payload\n")

        snap = loc_reduction_oracle.analyze_loc([scan_dir])
        self.assertEqual(snap["file_count"], 1)
        self.assertEqual(snap["source_loc"], 3)
        self.assertEqual(snap["test_case_count"], 1)

        # Empty directory returns clean zero metrics
        empty_dir = self.root / "empty_dir"
        empty_dir.mkdir()
        empty_snap = loc_reduction_oracle.analyze_loc([empty_dir])
        self.assertEqual(empty_snap["file_count"], 0)
        self.assertEqual(empty_snap["source_loc"], 0)

        # Corrupted and non-dict --before-json exit cleanly with code 2
        bad_json = self.root / "corrupt.json"
        bad_json.write_text("{not valid json", encoding="utf-8")
        p1 = subprocess.run(
            [sys.executable, str(LENSES_DIR / "loc_reduction_oracle.py"), str(scan_dir), "--before-json", str(bad_json)],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(p1.returncode, 2)
        self.assertIn("invalid --before-json", p1.stderr.lower())

        list_json = self.root / "list.json"
        list_json.write_text("[1, 2, 3]", encoding="utf-8")
        p2 = subprocess.run(
            [sys.executable, str(LENSES_DIR / "loc_reduction_oracle.py"), str(scan_dir), "--before-json", str(list_json)],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(p2.returncode, 2)


if __name__ == "__main__":
    unittest.main()
