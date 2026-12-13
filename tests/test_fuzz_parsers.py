"""Deterministic property-based fuzz tests for Mallet's untrusted-input parsers (`fuzz-pbt` lens).

Exercises 6 untrusted-input boundaries with 120 adversarial cases each (720+ total)
using a fixed seed (`random.Random(20261212)`) and bounded runtime (<5s):
  1. `codeowners.parse_codeowners` + `owners_for_file`
  2. `redact.redact_text` + `redact_obj`
  3. `prose_audit_oracle.analyze_prose_text` + `check_meaning_preservation`
  4. `forge_sync.normalize_forge_issue` + `normalize_open_pr`
  5. `issue_parser.parse_issue_file`
  6. `mcp_server.handle_raw_line` + `handle_jsonrpc_message`
"""

from __future__ import annotations

import importlib.util
import json
import random
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = REPO_ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from mallet_cli.codeowners import CodeownersRule, owners_for_file, parse_codeowners
from mallet_cli.forge_sync import normalize_forge_issue, normalize_open_pr
from mallet_cli.issue_parser import parse_issue_file
from mallet_cli.mcp_server import handle_jsonrpc_message, handle_raw_line
from mallet_cli.redact import redact_obj, redact_text


def _load_prose_oracle() -> Any:
    oracle_path = REPO_ROOT / "templates" / "lenses" / "prose_audit_oracle.py"
    spec = importlib.util.spec_from_file_location("prose_audit_oracle", oracle_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


PROSE_ORACLE = _load_prose_oracle()

FUZZ_SEED = 20261212
TRIALS_PER_PARSER = 120


def _rand_unicode_chunk(rng: random.Random, max_len: int = 24) -> str:
    alphabet = (
        "abcXYZ0123456789"
        " \t\r\n"
        "/*?[]!^\\#`~<>\"'{}():;,.-_@="
        "\x00"
        "éñ日本語🚀"
    )
    return "".join(rng.choice(alphabet) for _ in range(rng.randint(0, max_len)))


def _gen_codeowners_pattern(rng: random.Random) -> str:
    tokens = [
        "*",
        "**",
        "**/",
        "?",
        "[a-z]",
        "[z-a]",
        "[!0-9]",
        "[]",
        "[unclosed",
        "\\ ",
        "\\#",
        "/",
        "src",
        "pkg",
        "日本語",
        "a\\ b",
        "file\x00.py",
        ".github",
        "*.ts",
        "deep/nested/dir/",
    ]
    parts = [rng.choice(tokens) for _ in range(rng.randint(1, 6))]
    return "".join(parts)


def _gen_codeowners_text(rng: random.Random) -> str:
    owners_pool = [
        "@org/core",
        "@alice",
        "sec@example.com",
        "@team-🚀",
        "#inline-comment",
        "\\#escaped",
        "",
    ]
    lines: list[str] = []
    for _ in range(rng.randint(1, 12)):
        kind = rng.randint(0, 5)
        if kind == 0:
            lines.append(f"# {_rand_unicode_chunk(rng, 20)}")
        elif kind == 1:
            prefix = rng.choice(["", "^"])
            count = rng.choice(["", "[2]", "[0]"])
            tail = " ".join(rng.choices(owners_pool, k=rng.randint(0, 3)))
            lines.append(f"{prefix}[Section {rng.randint(1, 9)}]{count} {tail}")
        elif kind == 2:
            lines.append("   ")
        else:
            pat = _gen_codeowners_pattern(rng)
            owners = " ".join(rng.choices(owners_pool, k=rng.randint(0, 4)))
            lines.append(f"{pat} {owners}")
    sep = rng.choice(["\n", "\r\n", "\r"])
    return sep.join(lines)


def _gen_rel_path(rng: random.Random) -> str:
    segs = [
        "src",
        "pkg",
        "sub dir",
        "日本語",
        "🚀.py",
        "a.ts",
        "file\x00name",
        ".",
        "..",
        "",
    ]
    prefix = rng.choice(["", "/", "./", ".\\"])
    depth = rng.randint(0, 8)
    sep = rng.choice(["/", "\\"])
    return prefix + sep.join(rng.choices(segs, k=depth))


def _gen_secret_or_text(rng: random.Random) -> str:
    snippets = [
        "/Users/alice/dev/repo",
        "/Users/Jane Doe/Documents/app",
        "/home/bob/work/proj",
        "C:\\Users\\carol\\src\\main.py",
        "ghp_" + "A" * 24,
        "xoxb-1234567890-abcdef",
        "AKIA" + "1234567890ABCDEF",
        "sk-ant-" + "aB3_" * 6,
        "sk-proj-" + "xY9-" * 6,
        "Bearer " + "AbCdEf0123456789._~+/",
        "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdefghijk12345",
        "alice.smith+test@example.org",
        "-----BEGIN RSA PRIVATE KEY-----\nabc123\n-----END RSA PRIVATE KEY-----",
        "[REDACTED:home_path]",
        "plain safe text 日本語 🚀",
        "",
        _rand_unicode_chunk(rng, 20),
    ]
    return " ".join(rng.choices(snippets, k=rng.randint(1, 4)))


def _gen_nested_obj(rng: random.Random, depth: int = 0) -> Any:
    if depth >= 4:
        return rng.choice([_gen_secret_or_text(rng), rng.randint(-9, 9), True, False, None, 3.14])
    kind = rng.randint(0, 5)
    if kind == 0:
        return _gen_secret_or_text(rng)
    if kind == 1:
        return [_gen_nested_obj(rng, depth + 1) for _ in range(rng.randint(0, 4))]
    if kind == 2:
        return tuple(_gen_nested_obj(rng, depth + 1) for _ in range(rng.randint(0, 3)))
    if kind == 3:
        d: dict[Any, Any] = {}
        # Deliberately include colliding home-path / already-redacted keys
        key_pool = [
            "/Users/alice/a",
            "/Users/bob/a",
            "[REDACTED:home_path]",
            "alice@example.com",
            "bob@example.com",
            "normal_key",
            "日本語キー",
            _gen_secret_or_text(rng),
        ]
        for _ in range(rng.randint(0, 5)):
            k = rng.choice(key_pool)
            d[k] = _gen_nested_obj(rng, depth + 1)
        return d
    return rng.choice([0, -1, True, False, None, ""])


def _gen_prose_doc(rng: random.Random) -> str:
    blocks: list[str] = []
    if rng.random() < 0.4:
        blocks.append("---\ntitle: Fuzz Doc\nstatus: draft\n---")

    clauses = [
        "Systems MUST NOT leak secrets.",
        "Workers SHALL verify every lock before merging.",
        "This sentence is basically just a simple check.",
        "You should probably avoid ambiguous modals.",
        "Run `mallet doctor --repo .` with >=95% coverage in 10ms.",
        "See https://example.com/docs/v1 for details.",
        "Never skip regression tests; cannot bypass locks.",
        "Unicode prose: 日本語と絵文字🚀のテスト。",
        "<!-- single line comment MUST NOT count -->",
        "<!-- multi-line\ncomment with just and MUST\n-->",
        "```python\n# MUST NOT count inside fence\nx = 'just a string'\n```",
        "~~~\nunbalanced or tilde fence block\n~~~",
        "```\nunclosed fence tail",
        _rand_unicode_chunk(rng, 25),
    ]
    for _ in range(rng.randint(1, 10)):
        blocks.append(rng.choice(clauses))
    sep = rng.choice(["\n", "\n\n", "\r\n", "\r\n\r\n", "\r"])
    return sep.join(blocks)


def _gen_adf_node(rng: random.Random, depth: int = 0) -> Any:
    if depth >= 70:
        return {"type": "text", "text": "leaf"}
    kind = rng.randint(0, 4)
    if kind == 0:
        return {"type": "text", "text": _rand_unicode_chunk(rng, 16)}
    if kind == 1:
        return {
            "type": rng.choice(["doc", "paragraph", "bulletList", "unknown", None]),
            "content": [_gen_adf_node(rng, depth + 1) for _ in range(rng.randint(0, 2))],
        }
    if kind == 2:
        return [_gen_adf_node(rng, depth + 1)]
    if kind == 3:
        return _rand_unicode_chunk(rng, 12)
    return rng.choice([None, True, 42, {}])


def _gen_forge_dict(rng: random.Random) -> dict[str, Any]:
    style = rng.choice(["github", "gitlab", "linear", "jira", "chaos"])
    raw_state = rng.choice(["open", "closed", "merged", "done", "", None, True, 123, {"name": "In Progress"}])
    raw_labels = rng.choice([
        None,
        "not-a-list",
        ["bug", "", 123, None, {"name": "security"}, {"name": 42}],
        {"nodes": [{"name": "P1"}, "raw", None]},
    ])
    raw_paths = [
        "src/app.py",
        "./tools/cli.py",
        "../etc/passwd",
        "/etc/shadow",
        "C:\\Windows\\system32",
        "a\x00b.py",
        "pkg/sub/file.ts",
        None,
        123,
        {"path": "ok/a.py", "new_path": "../bad.py", "old_path": "ok/b.py"},
    ]
    if style == "jira":
        return {
            "key": rng.choice(["PROJ-123", "", None, 99]),
            "fields": rng.choice([
                None,
                "bad",
                {
                    "summary": rng.choice(["Fix bug", None, 42]),
                    "description": _gen_adf_node(rng, depth=rng.choice([0, 62])),
                    "status": rng.choice([
                        {"name": "Done", "statusCategory": {"key": "done"}},
                        {"name": "Open", "statusCategory": None},
                        "open",
                        None,
                    ]),
                    "labels": raw_labels,
                    "priority": rng.choice([{"name": "Critical"}, {"name": None}, "High", None]),
                },
            ]),
        }
    if style == "linear":
        return {
            "identifier": rng.choice(["ENG-42", "", None, 7]),
            "title": rng.choice(["Linear item", None, False]),
            "description": rng.choice(["body", None, 12]),
            "state": rng.choice([{"name": "Done", "type": "completed"}, {"name": "Todo", "type": None}, "open", None]),
            "labels": raw_labels,
            "priority": rng.choice([1, 2, 3, 4, 0, True, False, "P1", "invalid", None]),
            "url": rng.choice(["https://linear.app/x/ENG-42", "", None, 5]),
        }
    if style == "gitlab":
        return {
            "iid": rng.choice([11, None, "x"]),
            "title": rng.choice(["MR title", None, []]),
            "description": rng.choice(["desc", None, {}]),
            "state": raw_state,
            "web_url": rng.choice(["https://gitlab.example/mr/11", None, 0]),
            "source_branch": rng.choice(["feat/x", None, True]),
            "labels": raw_labels,
            "changes": rng.choices(raw_paths, k=rng.randint(0, 4)),
        }
    if style == "github":
        return {
            "number": rng.choice([7, 0, None, "str"]),
            "title": rng.choice(["GH item", "", None]),
            "body": rng.choice(["body text", None, 99]),
            "state": raw_state,
            "html_url": rng.choice(["https://github.com/o/r/pull/7", None]),
            "head": rng.choice([{"ref": "main"}, None, "bad"]),
            "labels": raw_labels,
            "files": rng.choices(raw_paths, k=rng.randint(0, 4)),
        }
    # Chaos dict with arbitrary nested values
    return {
        rng.choice(["id", "number", "iid", "key", "fields", "state", "files", "changes", "labels", "priority", "url"]):
        rng.choice([None, True, False, 0, -1, "", [], {}, raw_paths, _rand_unicode_chunk(rng, 16)])
        for _ in range(rng.randint(0, 8))
    }


def _gen_issue_payload(rng: random.Random) -> tuple[str, bytes]:
    kind = rng.randint(0, 5)
    if kind == 0:
        # Random valid or malformed JSON with .json suffix
        obj = rng.choice([
            {"lens": "bug-audit", "scope": _gen_rel_path(rng), "title": _rand_unicode_chunk(rng, 20)},
            [1, 2, 3],
            "just a string",
            None,
            {"extra": _gen_nested_obj(rng, depth=2)},
        ])
        text = json.dumps(obj)
        if rng.random() < 0.4:
            text = text[: max(1, len(text) // 2)]  # Truncated invalid JSON
        return ".json", text.encode("utf-8")
    if kind == 1:
        # Non-UTF-8 raw bytes
        raw = bytes(rng.randint(0, 255) for _ in range(rng.randint(4, 48))) + b"\xff\xfe"
        return rng.choice([".md", ".json"]), raw
    if kind == 2:
        # Markdown with frontmatter (possibly unclosed) and headings
        fm_close = "---\n" if rng.random() < 0.7 else ""
        claim_payload = rng.choice(["{}", "{bad json", '{"agent":"a"}', "[]"])
        md = (
            f"---\n"
            f"lens: {rng.choice(['bug-audit', '', '  '])}\n"
            f"scope: {_gen_rel_path(rng)}\n"
            f"priority: {rng.choice(['P0', 'P1', 'weird'])}\n"
            f"{fm_close}"
            f"# {_rand_unicode_chunk(rng, 20)}\n\n"
            f"## Evidence\n{_rand_unicode_chunk(rng, 30)}\n\n"
            f"<!-- mallet-claim: {claim_payload} -->\n"
        )
        return ".md", md.encode("utf-8")
    # Arbitrary markdown / JSON-like text
    prefix = rng.choice(["{", "", "---\n", "# Title\n"])
    body = prefix + _rand_unicode_chunk(rng, 80)
    return rng.choice([".md", ".json"]), body.encode("utf-8")


class TestFuzzParsers(unittest.TestCase):
    """Deterministic property-based fuzzing for 5 untrusted-input parser boundaries."""

    def test_fuzz_codeowners_parser_and_matcher(self) -> None:
        rng = random.Random(FUZZ_SEED + 1)
        t0 = time.monotonic()
        for _ in range(TRIALS_PER_PARSER):
            text = _gen_codeowners_text(rng)
            rules = parse_codeowners(text)
            self.assertIsInstance(rules, list)
            # Determinism invariant
            self.assertEqual(rules, parse_codeowners(text))
            for rule in rules:
                self.assertIsInstance(rule, CodeownersRule)
                self.assertEqual(len(rule.owners), len(set(rule.owners)))
                self.assertTrue(all(isinstance(o, str) and o for o in rule.owners))

            # Empty path never matches
            self.assertEqual(owners_for_file(rules, ""), [])
            for _ in range(3):
                rel = _gen_rel_path(rng)
                matched = owners_for_file(rules, rel)
                self.assertIsInstance(matched, list)
                self.assertEqual(len(matched), len(set(matched)))
        self.assertLess(time.monotonic() - t0, 5.0)

    def test_fuzz_redact_text_and_obj_idempotence(self) -> None:
        rng = random.Random(FUZZ_SEED + 2)
        t0 = time.monotonic()
        for _ in range(TRIALS_PER_PARSER):
            raw_text = _gen_secret_or_text(rng)
            red1, findings1 = redact_text(raw_text)
            red2, findings2 = redact_text(red1)
            # Idempotence invariant
            self.assertEqual(red2, red1, f"redact_text not idempotent on: {raw_text!r}")
            self.assertEqual(findings2, [], f"second pass reported findings on: {red1!r}")
            self.assertIsInstance(findings1, list)
            # Injected raw token prefixes must not survive
            self.assertNotIn("ghp_" + "A" * 24, red1)
            self.assertNotIn("AKIA1234567890ABCDEF", red1)

            obj = _gen_nested_obj(rng)
            obj1, of1 = redact_obj(obj)
            obj2, of2 = redact_obj(obj1)
            self.assertEqual(obj2, obj1)
            self.assertEqual(of2, [])
            self.assertIsInstance(of1, list)
            if isinstance(obj, dict):
                self.assertIsInstance(obj1, dict)
                self.assertEqual(len(obj1), len(obj), "redact_obj clobbered colliding dict keys")
        self.assertLess(time.monotonic() - t0, 5.0)

    def test_fuzz_prose_audit_oracle_and_meaning_preservation(self) -> None:
        rng = random.Random(FUZZ_SEED + 3)
        t0 = time.monotonic()
        for _ in range(TRIALS_PER_PARSER):
            doc = _gen_prose_doc(rng)
            metrics = PROSE_ORACLE.analyze_prose_text(doc)
            self.assertGreaterEqual(metrics["sentence_count"], 0)
            self.assertGreaterEqual(metrics["unbalanced_code_fences"], 0)
            self.assertEqual(metrics["over_limit_sentence_count"], len(metrics["over_limit_sentences"]))
            self.assertEqual(metrics["hedge_hit_count"], len(metrics["hedge_hits"]))
            self.assertEqual(metrics["ambiguous_modal_count"], len(metrics["ambiguous_modal_hits"]))

            # Reflexivity invariant: doc vs itself always preserves meaning
            same = PROSE_ORACLE.check_meaning_preservation(doc, doc)
            self.assertTrue(same["preserved"], f"reflexivity failed: {same}")
            self.assertEqual(same["retention_ratio"], 1.0)
            self.assertEqual(same["dropped_tokens"], [])
            self.assertEqual(same["removed_negations"], [])
            self.assertEqual(same["added_negations"], [])

            # CRLF normalization invariant
            crlf_doc = doc.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n")
            crlf_cmp = PROSE_ORACLE.check_meaning_preservation(doc, crlf_doc)
            self.assertTrue(crlf_cmp["preserved"], f"CRLF invariance failed: {crlf_cmp}")
        self.assertLess(time.monotonic() - t0, 5.0)

    def test_fuzz_forge_sync_issue_and_pr_normalizers(self) -> None:
        rng = random.Random(FUZZ_SEED + 4)
        t0 = time.monotonic()
        # Non-dict inputs must raise documented ValueError
        for bad in (None, [], [1], "str", 42, True, 3.14):
            with self.assertRaises(ValueError):
                normalize_forge_issue(bad)  # type: ignore[arg-type]
            with self.assertRaises(ValueError):
                normalize_open_pr(bad)  # type: ignore[arg-type]

        for _ in range(TRIALS_PER_PARSER):
            item = _gen_forge_dict(rng)
            issue = normalize_forge_issue(item)
            self.assertIsInstance(issue, dict)
            self.assertIn(issue["state"], ("OPEN", "CLOSED"))
            self.assertIsInstance(issue["tracker"], str)
            self.assertTrue(issue["tracker"])
            self.assertIsInstance(issue["labels"], list)

            pr = normalize_open_pr(item)
            self.assertIsInstance(pr, dict)
            self.assertIn(pr["state"], ("OPEN", "CLOSED"))
            self.assertIsInstance(pr["files"], list)
            self.assertEqual(len(pr["files"]), len(set(pr["files"])))
            for p in pr["files"]:
                self.assertIsInstance(p, str)
                self.assertFalse(p.startswith("/"), f"unsanitized absolute path: {p!r}")
                self.assertNotIn("\x00", p)
                self.assertNotIn("..", p.split("/"))
                self.assertFalse(len(p) >= 2 and p[1] == ":", f"unsanitized drive path: {p!r}")
        self.assertLess(time.monotonic() - t0, 5.0)

    def test_fuzz_issue_parser_malformed_files(self) -> None:
        rng = random.Random(FUZZ_SEED + 5)
        t0 = time.monotonic()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for idx in range(TRIALS_PER_PARSER):
                suffix, payload = _gen_issue_payload(rng)
                path = root / f"case_{idx}{suffix}"
                path.write_bytes(payload)
                try:
                    fmt, fields = parse_issue_file(path)
                except ValueError:
                    # Documented error for invalid UTF-8, invalid JSON, or non-dict JSON
                    continue
                self.assertIn(fmt, ("json", "markdown"))
                self.assertIsInstance(fields, dict)
        self.assertLess(time.monotonic() - t0, 5.0)

    def test_fuzz_mcp_server_jsonrpc_framing(self) -> None:
        rng = random.Random(FUZZ_SEED + 6)
        t0 = time.monotonic()

        # Deterministic baseline checks for non-dict JSON and malformed JSON lines
        for bad_raw in ("{bad json", "[1,2", "tru", '{"jsonrpc":'):
            resp = handle_raw_line(bad_raw)
            self.assertIsInstance(resp, dict)
            self.assertEqual(resp["jsonrpc"], "2.0")
            self.assertEqual(resp["error"]["code"], -32700)

        for non_dict in ("[]", '"str"', "123", "null", "true"):
            resp = handle_raw_line(non_dict)
            self.assertIsInstance(resp, dict)
            self.assertEqual(resp["jsonrpc"], "2.0")
            self.assertEqual(resp["error"]["code"], -32600)

        bad_arg_values: list[Any] = [None, True, False, 123, -1, 3.14, [], {}, "   ", "\x00bad"]
        tool_names = [
            "mallet_scan",
            "mallet_doctor",
            "mallet_verify_lock_check_all",
            "mallet_research_lookup",
            "unknown_tool_xyz",
            "",
            123,
            None,
        ]
        methods = [
            "initialize",
            "ping",
            "tools/list",
            "tools/call",
            "notifications/initialized",
            "notifications/progress",
            "unknown/method",
            "",
            None,
            42,
        ]

        for idx in range(TRIALS_PER_PARSER):
            case_kind = idx % 6
            if case_kind == 0:
                # Truncated / malformed JSON line
                raw = rng.choice(["{", '{"id": 1,', "not-json\x00", '{"method": "ping"']) + _rand_unicode_chunk(rng, 16)
                resp = handle_raw_line(raw)
                if resp is not None:
                    self.assertEqual(resp.get("jsonrpc"), "2.0")
                    self.assertTrue("result" in resp or "error" in resp)
                    json.dumps(resp)
                continue

            if case_kind == 1:
                # Non-dict JSON payloads
                payload: Any = rng.choice([[], [1, "a"], "hello", 0, -99, None, True, False])
                resp = handle_jsonrpc_message(payload)
                self.assertIsInstance(resp, dict)
                self.assertEqual(resp["jsonrpc"], "2.0")
                self.assertEqual(resp["error"]["code"], -32600)
                continue

            req_id: Any = rng.choice([idx, str(idx), None, True, 0])
            include_id = rng.random() < 0.85

            if case_kind == 2:
                # Missing / weird method or unknown method
                msg: dict[str, Any] = {"jsonrpc": rng.choice(["2.0", "1.0", None])}
                if include_id:
                    msg["id"] = req_id
                if rng.random() < 0.8:
                    msg["method"] = rng.choice(methods)
                if rng.random() < 0.5:
                    msg["params"] = rng.choice([None, [], "bad", {}, {"x": 1}])
                resp = handle_raw_line(json.dumps(msg))
            elif case_kind == 3:
                # tools/call with invalid params or missing/weird tool name
                msg = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "method": "tools/call",
                    "params": rng.choice([
                        None,
                        [],
                        "bad",
                        {},
                        {"name": rng.choice(["", "   ", None, 42, []])},
                        {"name": "mallet_scan", "arguments": rng.choice([None, [], "str", 99])},
                    ]),
                }
                resp = handle_jsonrpc_message(msg)
            elif case_kind == 4:
                # tools/call with unknown tool or unknown parameter keys
                msg = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "method": "tools/call",
                    "params": {
                        "name": rng.choice(tool_names),
                        "arguments": {
                            rng.choice(["unknown_param", "evil", "lens", "limit", "strict"]): rng.choice(bad_arg_values)
                        },
                    },
                }
                resp = handle_jsonrpc_message(msg)
            else:
                # tools/call with invalid argument types on known tools
                msg = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "method": "tools/call",
                    "params": {
                        "name": rng.choice(["mallet_scan", "mallet_doctor", "mallet_verify_lock_check_all", "mallet_research_lookup"]),
                        "arguments": {
                            "lens": rng.choice(bad_arg_values),
                            "limit": rng.choice(["not-an-int", True, -5, [], {}]),
                            "strict": rng.choice(["yes", 123, []]),
                            "required_locks": rng.choice(["not-a-list", [123, None], 42]),
                        },
                    },
                }
                resp = handle_jsonrpc_message(msg)

            if resp is not None:
                self.assertIsInstance(resp, dict)
                self.assertEqual(resp.get("jsonrpc"), "2.0")
                self.assertIn("id", resp)
                has_res = "result" in resp
                has_err = "error" in resp
                self.assertNotEqual(has_res, has_err, f"Response must have exactly one of result/error: {resp}")
                json.dumps(resp)

        self.assertLess(time.monotonic() - t0, 2.0)


if __name__ == "__main__":
    unittest.main()
