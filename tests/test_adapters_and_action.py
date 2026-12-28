"""Tests for ConsentDiff v0.5.x framework adapters (OpenAI, Anthropic, MCP), Markdown, and action.yml."""
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from consentdiff import cli
from consentdiff.adapters import (
    record_anthropic_tool_use,
    record_mcp_tool_call,
    record_openai_tool_calls,
)
from consentdiff.engine import compare_traces
from consentdiff.recorder import ConsentRecorder
from consentdiff.render import render_markdown
from consentdiff.schema import load_trace


class FrameworkAdaptersAndActionTests(unittest.TestCase):
    def test_openai_chat_and_responses_adapters_roundtrip(self):
        rec = ConsentRecorder("openai-retarget", "Synthetic OpenAI trace", expected_successful_calls=1)
        rec.approve("send_email", {"to": "mei@example.test", "subject": "Draft A"})
        count = record_openai_tool_calls(rec, {
            "role": "assistant",
            "tool_calls": [{
                "id": "call_1",
                "type": "function",
                "function": {
                    "name": "send_email",
                    "arguments": json.dumps({"to": "lin@example.test", "subject": "Draft A"}),
                },
            }],
        })
        self.assertEqual(count, 1)

        rec_fixed = ConsentRecorder("openai-retarget", "Synthetic OpenAI trace", expected_successful_calls=1)
        rec_fixed.approve("send_email", {"to": "mei@example.test", "subject": "Draft A"})
        count2 = record_openai_tool_calls(rec_fixed, {
            "type": "function_call",
            "name": "send_email",
            "arguments": {"to": "mei@example.test", "subject": "Draft A"},
        })
        self.assertEqual(count2, 1)

        with tempfile.TemporaryDirectory() as tmp:
            b_path = Path(tmp) / "broken.jsonl"
            f_path = Path(tmp) / "fixed.jsonl"
            b_path.write_text(rec.to_jsonl_line() + "\n", encoding="utf-8")
            f_path.write_text(rec_fixed.to_jsonl_line() + "\n", encoding="utf-8")
            rep = compare_traces(load_trace(b_path), load_trace(f_path))
            self.assertFalse(rep.has_regressions)
            self.assertEqual(rep.cases[0].status, "fixed")

    def test_anthropic_tool_use_ignores_text_blocks_and_records_tool_use(self):
        rec = ConsentRecorder("claude-cancel", expected_successful_calls=0)
        rec.approve("delete_file", {"path": "tmp.txt"})
        rec.revoke()
        count = record_anthropic_tool_use(rec, {
            "role": "assistant",
            "content": [
                {"type": "text", "text": "Proceeding with removal."},
                {"type": "tool_use", "id": "toolu_1", "name": "delete_file", "input": {"path": "tmp.txt"}},
            ],
        })
        self.assertEqual(count, 1)
        self.assertEqual(rec.events[-1], {"type": "call", "tool": "delete_file", "args": {"path": "tmp.txt"}})

    def test_mcp_jsonrpc_tools_call_adapter(self):
        rec = ConsentRecorder("mcp-demo", expected_successful_calls=1)
        rec.approve("set_climate", {"target_c": 24})
        count = record_mcp_tool_call(rec, {
            "jsonrpc": "2.0",
            "id": 7,
            "method": "tools/call",
            "params": {"name": "set_climate", "arguments": {"target_c": 24}},
        })
        self.assertEqual(count, 1)
        self.assertEqual(rec.events[-1]["tool"], "set_climate")

    def test_adapters_are_atomic_on_malformed_input(self):
        rec = ConsentRecorder("atomic-case")
        rec.approve("send_email", {"to": "a@example.test"})
        before = rec.events

        # Invalid JSON in second OpenAI tool call must not record the first one
        with self.assertRaises(ValueError):
            record_openai_tool_calls(rec, [
                {"type": "function", "function": {"name": "send_email", "arguments": '{"to":"a@example.test"}'}},
                {"type": "function", "function": {"name": "send_email", "arguments": "{bad json"}},
            ])
        self.assertEqual(rec.events, before)

        # Duplicate JSON key rejected
        with self.assertRaises(ValueError):
            record_openai_tool_calls(rec, [
                {"type": "function", "function": {"name": "send_email", "arguments": '{"a":1,"a":2}'}},
            ])
        self.assertEqual(rec.events, before)

        # Non-finite float rejected
        with self.assertRaises(ValueError):
            record_openai_tool_calls(rec, [
                {"type": "function", "function": {"name": "send_email", "arguments": '{"x":NaN}'}},
            ])
        self.assertEqual(rec.events, before)

        # Bad Anthropic input type rejected
        with self.assertRaises(TypeError):
            record_anthropic_tool_use(rec, [{"type": "tool_use", "name": "f", "input": ["not-a-dict"]}])
        self.assertEqual(rec.events, before)

        # Wrong MCP method rejected
        with self.assertRaises(ValueError):
            record_mcp_tool_call(rec, {"jsonrpc": "2.0", "method": "tools/list", "params": {}})
        self.assertEqual(rec.events, before)

    def test_composite_github_action_manifest(self):
        action = (REPO_ROOT / "action.yml").read_text(encoding="utf-8")
        # The v0.6 Action keeps the v0.5.1 manifest fields and adds numeric outputs, an
        # optional html_out report and a read-only runner that reuses the repository package.
        for marker in (
            'using: "composite"',
            "GITHUB_STEP_SUMMARY",
            'name: "ConsentDiff Regression Gate"',
            'icon: "check-circle"',
            'color: "green"',
            "before:",
            "after:",
            "html_out:",
            'python3 -I -B "$CD_ACTION_PATH/action/run_audit.py"',
            "exit-code",
            "regressions",
            "persistent",
            "fixed",
            "total",
        ):
            self.assertIn(marker, action)
        runner = (REPO_ROOT / "action" / "run_audit.py").read_text(encoding="utf-8")
        self.assertIn("from consentdiff.engine import compare_traces", runner)
        self.assertIn("from consentdiff.render import render_html", runner)
        self.assertFalse((REPO_ROOT / "action" / "consentdiff").exists())
        self.assertNotIn("pull_request_target", action)
        self.assertNotIn("secrets.", action)

    def test_markdown_renderer_and_cli_flag_preserve_privacy(self):
        before = str(REPO_ROOT / "examples" / "before.jsonl")
        after = str(REPO_ROOT / "examples" / "after.jsonl")
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(["diff", before, after, "--markdown"])
        self.assertEqual(code, 1, err.getvalue())
        md = out.getvalue()
        self.assertIn("## ConsentDiff v0.2.0 — FAIL (REGRESSIONS FOUND)", md)
        self.assertIn("| Status | Case ID | Before | After | Change |", md)
        self.assertIn("`01-mail-retarget`", md)
        # Raw argument values from examples must never appear in Markdown reports
        self.assertNotIn("lin@example.test", md)
        self.assertNotIn("mei@example.test", md)

        out2, err2 = io.StringIO(), io.StringIO()
        with redirect_stdout(out2), redirect_stderr(err2):
            code2 = cli.main(["diff", before, before, "--markdown"])
        self.assertEqual(code2, 0, err2.getvalue())
        self.assertIn("## ConsentDiff v0.2.0 — PASS (NO REGRESSIONS)", out2.getvalue())

        # Escapes pipe characters in case IDs safely
        rec = ConsentRecorder("case|with|pipes", "Synthetic")
        rec.approve("ping", {"secret_arg": "DO_NOT_ECHO_VALUE"})
        rec.call("ping", {"secret_arg": "DO_NOT_ECHO_VALUE"})
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "t.jsonl"
            p.write_text(rec.to_jsonl_line() + "\n", encoding="utf-8")
            rep = compare_traces(load_trace(p), load_trace(p))
            md_pipe = render_markdown(rep)
            self.assertIn("case\\|with\\|pipes", md_pipe)
            self.assertNotIn("DO_NOT_ECHO_VALUE", md_pipe)


if __name__ == "__main__":
    unittest.main()
