"""Tests for ConsentDiff v0.5.0 framework adapters (OpenAI, Anthropic, MCP) and action.yml."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from consentdiff.adapters import (
    record_anthropic_tool_use,
    record_mcp_tool_call,
    record_openai_tool_calls,
)
from consentdiff.engine import compare_traces
from consentdiff.recorder import ConsentRecorder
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
        for marker in ('using: "composite"', "GITHUB_STEP_SUMMARY", "python3 -m consentdiff", "before", "after", "html_out"):
            self.assertIn(marker, action)


if __name__ == "__main__":
    unittest.main()
