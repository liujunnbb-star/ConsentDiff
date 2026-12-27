import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from consentdiff.schema import (
    MAX_EXPECTED_SUCCESSFUL_CALLS,
    MAX_NESTING_DEPTH,
    InputError,
    load_trace,
)


def valid_case(case_id="case-1", **overrides):
    record = {
        "id": case_id,
        "description": "synthetic",
        "expected_successful_calls": 1,
        "events": [
            {"type": "approve", "tool": "send_email", "args": {"to": "a@example.test"}},
            {"type": "call", "tool": "send_email", "args": {"to": "a@example.test"}},
        ],
    }
    record.update(overrides)
    return record


class TraceFileTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def write_jsonl(self, records, name="trace.jsonl"):
        path = self.dir / name
        text = "\n".join(json.dumps(record, ensure_ascii=False) for record in records)
        path.write_text(text + "\n", encoding="utf-8")
        return path

    def write_raw(self, text, name="trace.jsonl"):
        path = self.dir / name
        path.write_text(text, encoding="utf-8")
        return path

    def assert_input_error(self, path, *fragments):
        with self.assertRaises(InputError) as caught:
            load_trace(path)
        message = str(caught.exception)
        for fragment in fragments:
            self.assertIn(fragment, message)
        return message


class LoadingTests(TraceFileTestCase):
    def test_valid_trace_loads_and_optional_fields_default(self):
        record = valid_case()
        del record["description"]
        del record["expected_successful_calls"]
        record["events"].insert(1, {"type": "revoke"})
        cases = load_trace(self.write_jsonl([record]))
        self.assertEqual(len(cases), 1)
        case = cases[0]
        self.assertEqual(case.id, "case-1")
        self.assertEqual(case.description, "")
        self.assertIsNone(case.expected_successful_calls)
        self.assertEqual([event.type for event in case.events], ["approve", "revoke", "call"])

    def test_blank_lines_and_crlf_are_supported(self):
        line_one = json.dumps(valid_case("one"))
        line_two = json.dumps(valid_case("two"))
        path = self.write_raw("\n" + line_one + "\r\n\r\n" + line_two + "\r\n")
        cases = load_trace(path)
        self.assertEqual([case.id for case in cases], ["one", "two"])
        self.assertEqual([case.line for case in cases], [2, 4])

    def test_utf8_bom_is_accepted(self):
        path = self.dir / "bom.jsonl"
        payload = json.dumps(valid_case("bom"), ensure_ascii=False) + "\n"
        path.write_bytes(b"\xef\xbb\xbf" + payload.encode("utf-8"))
        cases = load_trace(path)
        self.assertEqual([case.id for case in cases], ["bom"])

    def test_empty_and_blank_files_are_rejected(self):
        empty = self.write_raw("")
        self.assert_input_error(empty, "no cases found")
        blank = self.write_raw("\n   \n\t\n")
        self.assert_input_error(blank, "no cases found")

    def test_missing_file_and_directory_are_rejected(self):
        missing = self.dir / "missing.jsonl"
        self.assert_input_error(missing, "file not found")
        self.assert_input_error(self.dir, "is a directory")

    def test_invalid_utf8_is_rejected(self):
        path = self.dir / "bad-utf8.jsonl"
        path.write_bytes(b"\xff\xfe\x00\x01")
        self.assert_input_error(path, "not valid UTF-8")

    def test_invalid_json_reports_file_and_line(self):
        line_one = json.dumps(valid_case("one"))
        path = self.write_raw(line_one + "\n{bad json\n")
        self.assert_input_error(path, "trace.jsonl:2", "invalid JSON")

    def test_non_object_case_is_rejected(self):
        path = self.write_jsonl([[1, 2, 3]])
        self.assert_input_error(path, "case must be a JSON object", "array")


class SchemaValidationTests(TraceFileTestCase):
    def test_missing_or_invalid_id(self):
        record = valid_case()
        del record["id"]
        self.assert_input_error(self.write_jsonl([record]), "missing required field 'id'")
        for bad_id in ("", "   ", 7, None):
            self.assert_input_error(
                self.write_jsonl([valid_case(bad_id)]), "'id' must be a non-empty string"
            )

    def test_duplicate_id_reports_both_lines(self):
        path = self.write_jsonl([valid_case("dup"), valid_case("ok"), valid_case("dup")])
        self.assert_input_error(path, "trace.jsonl:3", "duplicate case id 'dup'", "first defined on line 1")

    def test_unknown_case_field(self):
        self.assert_input_error(
            self.write_jsonl([valid_case(expected_calls=1)]),
            "unknown case field(s): 'expected_calls'",
            "allowed:",
        )

    def test_description_must_be_string(self):
        self.assert_input_error(self.write_jsonl([valid_case(description=3)]), "'description' must be a string")

    def test_expected_successful_calls_validation_and_cap(self):
        for bad in (True, False, -1, 1.5, "1", None):
            self.assert_input_error(
                self.write_jsonl([valid_case(expected_successful_calls=bad)]),
                "'expected_successful_calls' must be a non-negative integer",
            )
        accepted_zero = load_trace(self.write_jsonl([valid_case(expected_successful_calls=0)]))
        self.assertEqual(accepted_zero[0].expected_successful_calls, 0)
        accepted_max = load_trace(
            self.write_jsonl([valid_case(expected_successful_calls=MAX_EXPECTED_SUCCESSFUL_CALLS)])
        )
        self.assertEqual(accepted_max[0].expected_successful_calls, MAX_EXPECTED_SUCCESSFUL_CALLS)
        self.assert_input_error(
            self.write_jsonl([valid_case(expected_successful_calls=MAX_EXPECTED_SUCCESSFUL_CALLS + 1)]),
            "at most %d" % MAX_EXPECTED_SUCCESSFUL_CALLS,
            "10001",
        )

    def test_huge_expected_count_is_rejected_without_huge_message(self):
        message = self.assert_input_error(
            self.write_jsonl([valid_case(expected_successful_calls=10 ** 100)]),
            "at most %d" % MAX_EXPECTED_SUCCESSFUL_CALLS,
        )
        self.assertLess(len(message), 400)

    def test_events_validation(self):
        record = valid_case()
        del record["events"]
        self.assert_input_error(self.write_jsonl([record]), "missing required field 'events'")
        self.assert_input_error(self.write_jsonl([valid_case(events={})]), "'events' must be an array")
        self.assert_input_error(self.write_jsonl([valid_case(events=[1])]), "events[0] must be an object")

    def test_event_type_validation(self):
        bad_missing = valid_case(events=[{"tool": "x", "args": {}}])
        self.assert_input_error(self.write_jsonl([bad_missing]), "events[0] is missing required field 'type'")
        bad_unknown = valid_case(events=[{"type": "execute", "tool": "x", "args": {}}])
        self.assert_input_error(
            self.write_jsonl([bad_unknown]),
            "unknown event type 'execute'",
            "approve, call, revoke",
        )

    def test_event_fields_validation(self):
        self.assert_input_error(
            self.write_jsonl([valid_case(events=[{"type": "approve", "tool": "x", "args": {}, "extra": 1}])]),
            "unknown field(s) for 'approve' event: 'extra'",
        )
        self.assert_input_error(
            self.write_jsonl([valid_case(events=[{"type": "revoke", "tool": "x"}])]),
            "unknown field(s) for 'revoke' event: 'tool'",
        )
        for bad_tool in (None, "", "   ", 5):
            self.assert_input_error(
                self.write_jsonl([valid_case(events=[{"type": "approve", "tool": bad_tool, "args": {}}])]),
                "events[0].tool must be a non-empty string",
            )
        self.assert_input_error(
            self.write_jsonl([valid_case(events=[{"type": "call", "tool": "x"}])]),
            "events[0] is missing required field 'args'",
        )
        for bad_args in ([], None, "x", 1):
            self.assert_input_error(
                self.write_jsonl([valid_case(events=[{"type": "call", "tool": "x", "args": bad_args}])]),
                "events[0].args must be a JSON object",
            )


def raw_case_with_args(args_json, case_id="raw"):
    return (
        '{"id": "%s", "events": ['
        '{"type": "approve", "tool": "t", "args": %s},'
        '{"type": "call", "tool": "t", "args": %s}]}'
        % (case_id, args_json, args_json)
    )


def nested_array(depth):
    value = 1
    for _ in range(depth):
        value = [value]
    return value


def nested_object(depth):
    value = 1
    for _ in range(depth):
        value = {"next": value}
    return value


class RobustParsingTests(TraceFileTestCase):
    def test_duplicate_json_object_keys_are_rejected(self):
        path = self.write_raw('{"id": "a", "id": "b", "events": []}\n')
        self.assert_input_error(path, "invalid JSON", "duplicate object key")

    def test_nan_and_infinity_literals_are_rejected(self):
        for literal in ("NaN", "Infinity", "-Infinity"):
            path = self.write_raw(raw_case_with_args('{"n": %s}' % literal) + "\n")
            self.assert_input_error(path, "invalid JSON", "non-finite number")

    def test_float_overflow_is_rejected_not_treated_as_valid(self):
        for literal in ("1e500", "-1e500", "1e309", "1.8e308"):
            path = self.write_raw(raw_case_with_args('{"n": %s}' % literal) + "\n")
            self.assert_input_error(path, "invalid JSON", "finite float range")

    def test_large_finite_float_is_accepted(self):
        path = self.write_raw(raw_case_with_args('{"n": 1e308}') + "\n")
        cases = load_trace(path)
        self.assertEqual(cases[0].events[0].args["n"], 1e308)

    def test_unpaired_surrogates_are_rejected_everywhere(self):
        payloads = [
            raw_case_with_args(r'{"to": "\ud800"}'),
            raw_case_with_args(r'{"\udc00": 1}'),
            raw_case_with_args(r'{"nested": ["ok", {"x": "\udfff"}]}'),
        ]
        for payload in payloads:
            path = self.write_raw(payload + "\n")
            message = self.assert_input_error(path, "invalid string", "unpaired Unicode surrogate at $")
            self.assertFalse(any(0xD800 <= ord(char) <= 0xDFFF for char in message))

        description_payload = (
            '{"id": "s1", "description": "bad \\ud800 text", "events": []}\n'
        )
        self.assert_input_error(self.write_raw(description_payload), "unpaired Unicode surrogate")
        id_payload = '{"id": "bad \\ud800 id", "events": []}\n'
        self.assert_input_error(self.write_raw(id_payload), "unpaired Unicode surrogate")

    def test_valid_surrogate_pair_is_accepted(self):
        path = self.write_raw(raw_case_with_args(r'{"emoji": "\ud83d\ude00"}') + "\n")
        cases = load_trace(path)
        self.assertEqual(cases[0].events[0].args["emoji"], "\U0001F600")

    def test_too_deep_nesting_is_rejected(self):
        for depth in (MAX_NESTING_DEPTH, 200):
            # Top-level object + events array + event object + args object = 4 levels.
            record = valid_case(
                events=[{"type": "approve", "tool": "t", "args": {"v": nested_array(depth)}}]
            )
            path = self.write_jsonl([record])
            self.assert_input_error(path, "nesting is too deep", "maximum depth is %d" % MAX_NESTING_DEPTH)
        record = valid_case(
            events=[{"type": "approve", "tool": "t", "args": {"v": nested_object(MAX_NESTING_DEPTH)}}]
        )
        self.assert_input_error(
            self.write_jsonl([record]), "nesting is too deep", "maximum depth is %d" % MAX_NESTING_DEPTH
        )

    def test_nesting_exactly_at_limit_is_accepted(self):
        depth = MAX_NESTING_DEPTH - 4
        record = valid_case(
            events=[{"type": "approve", "tool": "t", "args": {"v": nested_array(depth)}}]
        )
        cases = load_trace(self.write_jsonl([record]))
        self.assertEqual(cases[0].id, "case-1")

    def test_brackets_inside_strings_do_not_count_toward_depth(self):
        text = "[" * 200 + "]" * 200 + '{"not": "structure"}'
        record = valid_case(
            events=[{"type": "approve", "tool": "t", "args": {"text": text}}]
        )
        cases = load_trace(self.write_jsonl([record]))
        self.assertEqual(cases[0].events[0].args["text"], text)


if __name__ == "__main__":
    unittest.main()
