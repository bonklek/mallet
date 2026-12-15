"""Regression tests for `templates/lenses/repo_hygiene_oracles.py`."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
ORACLE_SCRIPT = REPO_ROOT / "templates" / "lenses" / "repo_hygiene_oracles.py"


def _run_oracle(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(ORACLE_SCRIPT), *args],
        capture_output=True,
        text=True,
        check=False,
    )


class TestRepoHygieneOracles(unittest.TestCase):
    def test_py311_fstring_catches_backslash_and_allows_clean_code(self) -> None:
        with tempfile.TemporaryDirectory(prefix="mallet-hygiene-fstr-") as tmp:
            root = Path(tmp)
            # Clean Python 3.11-compatible file
            (root / "clean.py").write_text(
                'sep = "\\n"\nmsg = f"lines: {sep.join([\'a\', \'b\'])}"\n',
                encoding="utf-8",
            )
            ok_proc = _run_oracle("--repo", str(root), "--check", "py311-fstring", "--json")
            self.assertEqual(ok_proc.returncode, 0, ok_proc.stdout + ok_proc.stderr)
            self.assertEqual(json.loads(ok_proc.stdout)["finding_count"], 0)

            # Inject Python 3.11-incompatible backslash inside f-string expression
            (root / "bad.py").write_text(
                "items = ['a', 'b']\n" + 'msg = f"lines: {' + "'\\n'" + '.join(items)}"\n',
                encoding="utf-8",
            )
            fail_proc = _run_oracle("--repo", str(root), "--check", "py311-fstring", "--json")
            self.assertEqual(fail_proc.returncode, 1, fail_proc.stdout + fail_proc.stderr)
            payload = json.loads(fail_proc.stdout)
            self.assertFalse(payload["ok"])
            self.assertEqual(payload["finding_count"], 1)
            self.assertEqual(payload["findings"][0]["check"], "py311-fstring")
            self.assertEqual(payload["findings"][0]["path"], "bad.py")
            self.assertEqual(payload["findings"][0]["line"], 2)

    def test_bsd_mktemp_catches_suffixed_template_and_allows_bsd_safe_template(self) -> None:
        with tempfile.TemporaryDirectory(prefix="mallet-hygiene-mktemp-") as tmp:
            root = Path(tmp)
            (root / "good.sh").write_text(
                '#!/usr/bin/env bash\n'
                'TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/mallet-demo.XXXXXX")"\n'
                '# mktemp /tmp/ignored-comment.XXXXXX.json\n',
                encoding="utf-8",
            )
            ok_proc = _run_oracle("--repo", str(root), "--check", "bsd-mktemp", "--json")
            self.assertEqual(ok_proc.returncode, 0, ok_proc.stdout + ok_proc.stderr)
            self.assertEqual(json.loads(ok_proc.stdout)["finding_count"], 0)

            (root / "bad.sh").write_text(
                '#!/usr/bin/env bash\n'
                'OUT="$(mktemp /tmp/mallet-out.XXXXXX.json)"\n',
                encoding="utf-8",
            )
            fail_proc = _run_oracle("--repo", str(root), "--check", "bsd-mktemp", "--json")
            self.assertEqual(fail_proc.returncode, 1, fail_proc.stdout + fail_proc.stderr)
            payload = json.loads(fail_proc.stdout)
            self.assertFalse(payload["ok"])
            self.assertEqual(payload["finding_count"], 1)
            self.assertEqual(payload["findings"][0]["check"], "bsd-mktemp")
            self.assertEqual(payload["findings"][0]["path"], "bad.sh")
            self.assertEqual(payload["findings"][0]["line"], 2)

    def test_home_path_leak_catches_leak_and_respects_tests_and_ignore_marker(self) -> None:
        with tempfile.TemporaryDirectory(prefix="mallet-hygiene-home-") as tmp:
            root = Path(tmp)
            (root / "tests").mkdir()
            # Excluded because it lives under tests/
            (root / "tests" / "test_fixture.py").write_text(
                'SAMPLE = "/Users/' + 'alice/dev/app"\n',
                encoding="utf-8",
            )
            # Excluded because of inline ignore marker
            (root / "README.md").write_text(
                'Example: /home/' + 'bob/project  # mallet-ignore-hygiene\n',
                encoding="utf-8",
            )
            ok_proc = _run_oracle("--repo", str(root), "--check", "home-path-leak", "--json")
            self.assertEqual(ok_proc.returncode, 0, ok_proc.stdout + ok_proc.stderr)
            self.assertEqual(json.loads(ok_proc.stdout)["finding_count"], 0)

            # Inject real leaks in source, docs, and .mallet/locks/
            (root / "src.py").write_text(
                'ROOT = "/Users/' + 'alice/workspace/repo"\n',
                encoding="utf-8",
            )
            (root / "guide.md").write_text(
                'Run from `/home/' + 'bob/work`.\n',
                encoding="utf-8",
            )
            locks_dir = root / ".mallet" / "locks"
            locks_dir.mkdir(parents=True)
            (locks_dir / "test.lock.json").write_text(
                '{"repo_root": "/Users/' + 'alice/repo"}\n',
                encoding="utf-8",
            )
            fail_proc = _run_oracle("--repo", str(root), "--check", "home-path-leak", "--json")
            self.assertEqual(fail_proc.returncode, 1, fail_proc.stdout + fail_proc.stderr)
            payload = json.loads(fail_proc.stdout)
            self.assertFalse(payload["ok"])
            self.assertEqual(payload["finding_count"], 3)
            flagged_paths = {item["path"] for item in payload["findings"]}
            self.assertEqual(flagged_paths, {"src.py", "guide.md", ".mallet/locks/test.lock.json"})

    def test_all_checks_pass_cleanly_on_mallet_repo(self) -> None:
        proc = _run_oracle("--repo", str(REPO_ROOT), "--check", "all", "--json")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertTrue(payload["ok"], payload)
        self.assertEqual(payload["finding_count"], 0)
        self.assertGreater(payload["files_scanned"], 50)

    def test_goal_check_redacts_home_path_in_persisted_last_output(self) -> None:
        tools_dir = REPO_ROOT / "tools"
        if str(tools_dir) not in sys.path:
            sys.path.insert(0, str(tools_dir))
        from mallet_cli.orchestrator import check_goal, set_goal

        with tempfile.TemporaryDirectory(prefix="mallet-goal-redact-") as tmp:
            root = Path(tmp) / "repo"
            state = Path(tmp) / "state"
            root.mkdir()
            state.mkdir()
            home_str = str(Path.home())
            set_goal(
                root,
                goal_id="goal-redact-home",
                objective="Verify home path redaction in goal check output",
                criteria=[
                    {
                        "id": "echo-home",
                        "description": "Prints local home path",
                        "check_cmd": "python3 -c 'from pathlib import Path; print(\"repo=\" + str(Path.home()) + \"/work\")'",
                    }
                ],
                state_dir=state,
            )
            res = check_goal(root, state_dir=state)
            self.assertEqual(res["status"], "satisfied")
            raw_goal = (state / "orchestrator" / "goal.json").read_text(encoding="utf-8")
            self.assertNotIn(home_str, raw_goal)
            self.assertIn("~/work", raw_goal)


if __name__ == "__main__":
    unittest.main()
