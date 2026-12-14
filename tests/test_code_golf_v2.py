"""Unit tests for Code Golf v2 advanced engine (`mallet_cli.code_golf_advanced`)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from mallet_cli.code_golf_advanced import (  # noqa: E402
    add_golf_archive_entry,
    analyze_golf_breakdown,
    apply_structural_golf_transforms,
    compress_best_python_wrapper,
    list_golf_archive,
    optimize_identifiers_for_zlib,
    search_golf_archive,
)


class TestCodeGolfV2(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="mallet-golf-v2-")
        base = Path(self._tmp.name)
        self.repo = base / "repo"
        self.state = base / "state"
        self.repo.mkdir()
        self.state.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_compress_best_python_wrapper_round_trip_exec(self) -> None:
        src = (
            "DATA = [\n"
            + "".join(f"    'token_pattern_repeat_{i % 4}',\n" for i in range(60))
            + "]\n"
            "def pick(k):\n"
            "    return DATA[k]\n"
        ).encode("utf-8")
        res = compress_best_python_wrapper(src)
        self.assertLess(res["byte_len"], len(src))
        self.assertIn(res["delimiter"], ("'", '"', "'''", '"""'))
        ns: dict[str, object] = {}
        exec(compile(res["wrapped_bytes"], "<v2_wrap>", "exec"), ns)
        self.assertEqual(ns["pick"](0), "token_pattern_repeat_0")  # type: ignore[operator]
        self.assertEqual(ns["pick"](7), "token_pattern_repeat_3")  # type: ignore[operator]

    def test_structural_transforms_lambda_ternary_and_doc_guard(self) -> None:
        src = (
            "def add_one(x: int) -> int:\n"
            "    return x + 1\n\n"
            "def pick(flag: bool) -> str:\n"
            "    if flag:\n"
            "        out = 'yes'\n"
            "    else:\n"
            "        out = 'no'\n"
            "    return out\n"
        )
        out = apply_structural_golf_transforms(src)
        self.assertIn("add_one = lambda x: x + 1", out)
        self.assertIn("out = 'yes' if flag else 'no'", out)

        ns: dict[str, object] = {}
        exec(out, ns)
        self.assertEqual(ns["add_one"](41), 42)  # type: ignore[operator]
        self.assertEqual(ns["pick"](True), "yes")  # type: ignore[operator]
        self.assertEqual(ns["pick"](False), "no")  # type: ignore[operator]

        # __doc__ guard preserves docstrings
        doc_src = '"""KEEP_ME"""\ndef get_doc():\n    return __doc__\n'
        doc_out = apply_structural_golf_transforms(doc_src)
        self.assertIn("KEEP_ME", doc_out)
        ns_doc: dict[str, object] = {}
        exec(doc_out, ns_doc)
        self.assertEqual(ns_doc["get_doc"](), "KEEP_ME")  # type: ignore[operator]

    def test_optimize_identifiers_for_zlib_guards_dynamic_lookups_and_execs_identically(self) -> None:
        src = (
            "def dynamic_fn(secret_var):\n"
            "    return eval('secret_var + 1')\n\n"
            "def clean_fn(first_number, second_number, third_number):\n"
            "    accum_value = first_number + second_number + third_number\n"
            "    doubled_value = accum_value * 2 + first_number + second_number\n"
            "    return doubled_value + accum_value\n"
        )
        res = optimize_identifiers_for_zlib(src, keep_names={"dynamic_fn", "clean_fn"}, max_iters=15)
        self.assertEqual(res["skipped_dynamic_scopes"], 1)
        self.assertIn("secret_var", res["source"])
        self.assertNotIn("accum_value", res["source"])
        self.assertLess(res["raw_bytes"], len(src.encode("utf-8")))

        ns: dict[str, object] = {}
        exec(compile(res["wrapped_bytes"], "<opt_zlib>", "exec"), ns)
        self.assertEqual(ns["dynamic_fn"](9), 10)  # type: ignore[operator]
        self.assertEqual(ns["clean_fn"](1, 2, 3), 21)  # type: ignore[operator]

    def test_analyze_golf_breakdown_buckets_and_ladder(self) -> None:
        p = self.repo / "sample.py"
        p.write_text(
            "# comment line\n"
            "import math\n"
            "def area(radius_val: int) -> float:\n"
            "    return math.pi * radius_val * radius_val\n",
            encoding="utf-8",
        )
        bd = analyze_golf_breakdown(p)
        self.assertEqual(bd["repo"], ".")
        self.assertEqual(bd["file"], "sample.py")
        self.assertGreater(bd["buckets"]["comments"], 0)
        self.assertGreater(bd["buckets"]["imports"], 0)
        self.assertGreater(bd["buckets"]["identifiers"], 0)
        self.assertIn(bd["recommended_lever"], ("zlib_compression", "ast_and_mangle", "algorithmic_rewrite"))
        self.assertIn("raw", bd["ladder"])
        self.assertIn("entropy_zlib_best", bd["ladder"])

    def test_cross_task_golf_archive_best_byte_retention_search_and_portability(self) -> None:
        r1 = add_golf_archive_entry(
            self.repo,
            task_id="fizzbuzz",
            language="python",
            snippet="for i in range(1,101):print('Fizz'*(i%3<1)+'Buzz'*(i%5<1)or i)",
            byte_count=62,
            tags=["loops", "classic"],
            idioms=["bool-str-mult"],
            strategy="manual",
            state_dir=self.state,
        )
        self.assertTrue(r1["updated"])
        self.assertEqual(r1["best_byte_count"], 62)

        # Worse byte count must NOT overwrite better entry
        r_worse = add_golf_archive_entry(
            self.repo,
            task_id="fizzbuzz",
            language="python",
            snippet="x" * 90,
            byte_count=90,
            state_dir=self.state,
        )
        self.assertFalse(r_worse["updated"])
        self.assertEqual(r_worse["best_byte_count"], 62)

        # Better byte count updates in-place
        r_better = add_golf_archive_entry(
            self.repo,
            task_id="fizzbuzz",
            language="python",
            snippet="for i in range(1,101):print(i%3//2*'Fizz'+i%5//4*'Buzz'or i)",
            byte_count=60,
            tags=["loops"],
            idioms=["floor-div"],
            strategy="ast_minified",
            state_dir=self.state,
        )
        self.assertTrue(r_better["updated"])
        self.assertEqual(r_better["best_byte_count"], 60)

        listed = list_golf_archive(self.repo, state_dir=self.state)
        self.assertEqual(listed["count"], 1)
        found = search_golf_archive(self.repo, query="fizz", language="python", tag="loops", idiom="floor", state_dir=self.state)
        self.assertEqual(found["count"], 1)
        self.assertEqual(found["entries"][0]["byte_count"], 60)

        raw_archive = (self.state / "golf" / "archive.json").read_text(encoding="utf-8")
        self.assertEqual(json.loads(raw_archive)["repo"], ".")
        self.assertNotIn("/Users/", raw_archive)
        self.assertNotIn("/home/", raw_archive)

    def test_archive_add_cli_handles_non_utf8_latin1_file(self) -> None:
        import subprocess

        l1_path = self.repo / "packed_l1.py"
        l1_bytes = b"#coding:L1\nimport zlib;exec(zlib.decompress(bytes('\xff\xfe\x80','L1'),-9))\n"
        l1_path.write_bytes(l1_bytes)
        mallet_cli = ROOT / "tools" / "mallet.py"
        proc = subprocess.run(
            [
                sys.executable,
                str(mallet_cli),
                "golf",
                "archive",
                "add",
                "--task-id",
                "l1-packed-task",
                "--file",
                str(l1_path),
                "--language",
                "python",
                "--strategy",
                "zlib_raw_deflate",
                "--repo",
                str(self.repo),
                "--state-dir",
                str(self.state),
                "--format",
                "json",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        res = json.loads(proc.stdout)
        self.assertEqual(res["task_id"], "l1-packed-task")
        self.assertEqual(res["best_byte_count"], len(l1_bytes))
        listed = list_golf_archive(self.repo, state_dir=self.state)
        self.assertEqual(listed["entries"][0]["snippet"], l1_bytes.decode("latin-1"))


if __name__ == "__main__":
    unittest.main()
