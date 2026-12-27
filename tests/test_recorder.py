import copy
import importlib.util
import json
import math
import subprocess
import sys
import tempfile
import unittest
from collections import OrderedDict
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from consentdiff.recorder import ConsentRecorder
from consentdiff.schema import MAX_EXPECTED_SUCCESSFUL_CALLS, MAX_NESTING_DEPTH, load_trace


def nested_arrays(depth):
    value = 1
    for _ in range(depth):
        value = [value]
    return value


def nested_dicts(depth):
    value = 1
    for index in range(depth):
        value = {"k%d" % index: value}
    return value


class ConstructorAndSnapshotTests(unittest.TestCase):
    def test_constructor_accepts_positional_case_id_and_id_alias(self):
        positional = ConsentRecorder("case-1", "desc", 2)
        self.assertEqual(positional.case_id, "case-1")
        self.assertEqual(positional.description, "desc")
        self.assertEqual(positional.expected_successful_calls, 2)

        by_keyword = ConsentRecorder(case_id="case-2", description="d")
        self.assertEqual(by_keyword.case_id, "case-2")
        self.assertIsNone(by_keyword.expected_successful_calls)

        by_alias = ConsentRecorder(id="case-3", description="alias", expected_successful_calls=0)
        self.assertEqual(by_alias.case_id, "case-3")
        self.assertEqual(by_alias.expected_successful_calls, 0)

        with self.assertRaises(TypeError):
            ConsentRecorder()
        with self.assertRaises(TypeError):
            ConsentRecorder("case-1", id="case-2")
        with self.assertRaises(TypeError):
            ConsentRecorder(case_id="case-1", id="case-2")

    def test_constructor_validates_initial_text_and_expected_fields(self):
        for bad_id in ("", "   ", None, 7, b"case"):
            with self.assertRaises((TypeError, ValueError)):
                ConsentRecorder(bad_id)
        for bad_description in (None, 7, b"desc", ["x"]):
            with self.assertRaises(TypeError):
                ConsentRecorder("case-1", bad_description)
        for bad_expected in (True, False, 1.5, "1", [1], 10 ** 40):
            if isinstance(bad_expected, int) and not isinstance(bad_expected, bool) and bad_expected > 0:
                continue  # huge ints are tested separately for the cap
            with self.assertRaises((TypeError, ValueError)):
                ConsentRecorder("case-1", expected_successful_calls=bad_expected)
        with self.assertRaises(TypeError):
            ConsentRecorder("case-1", expected_successful_calls=True)
        with self.assertRaises(TypeError):
            ConsentRecorder("case-1", expected_successful_calls=1.0)
        with self.assertRaises(ValueError):
            ConsentRecorder("case-1", expected_successful_calls=-1)
        with self.assertRaises(ValueError):
            ConsentRecorder("case-1", expected_successful_calls=MAX_EXPECTED_SUCCESSFUL_CALLS + 1)
        accepted = ConsentRecorder("case-1", expected_successful_calls=MAX_EXPECTED_SUCCESSFUL_CALLS)
        self.assertEqual(accepted.expected_successful_calls, MAX_EXPECTED_SUCCESSFUL_CALLS)
        with self.assertRaises(ValueError):
            ConsentRecorder("bad \ud800 id")
        with self.assertRaises(ValueError):
            ConsentRecorder("case-1", "bad \udfff description")

    def test_events_property_and_exports_are_independent_deep_snapshots(self):
        approved = {
            "recipients": ["mei@example.test"],
            "options": {"cc": ["lin@example.test"], "urgent": False},
        }
        recorder = ConsentRecorder("case-snap", "snapshot", expected_successful_calls=1)
        recorder.approve("send_email", approved)
        recorder.call("send_email", approved)
        recorder.revoke()

        approved_snapshot = copy.deepcopy(approved)
        approved["recipients"][0] = "mallory@example.test"
        approved["options"]["cc"].clear()
        approved["options"]["urgent"] = True

        events = recorder.events
        self.assertEqual(events[0]["args"], approved_snapshot)
        self.assertEqual(events[1]["args"], approved_snapshot)
        self.assertIsNot(events[0]["args"]["recipients"], events[1]["args"]["recipients"])

        events[0]["args"]["recipients"].append("mutated-returned-events")
        record = recorder.to_record()
        record["events"][0]["args"]["recipients"].append("mutated-export")
        line = recorder.to_jsonl_line()
        self.assertEqual(recorder.events[0]["args"], approved_snapshot)
        self.assertEqual(json.loads(line), recorder.to_record())

    def test_valid_json_round_trip_preserves_types_and_structure(self):
        args = {
            "text": "hello \u4e16\u754c \U0001f600",
            "controls": "line\nbreak\ttab\u0000nul",
            "count": 1,
            "zero": 0,
            "flag_true": True,
            "flag_false": False,
            "ratio": 1.0,
            "small": 1.5,
            "nothing": None,
            "items": [1, 1.0, True, False, None, "1", {"nested": [2, {"deep": "x"}]}],
            "weird.key": {"": "empty-key", "a b": "space-key"},
            "big": 10 ** 30,
            "empty_list": [],
            "empty_dict": {},
        }
        shared = ["shared"]
        args["left"] = shared
        args["right"] = shared
        recorder = ConsentRecorder("round-trip", "desc", expected_successful_calls=1)
        recorder.approve("tool", args)
        recorder.call("tool", copy.deepcopy(args))
        recorder.revoke()

        line = recorder.to_jsonl_line()
        self.assertNotIn("\n", line)
        parsed = json.loads(line)
        self.assertEqual(parsed, recorder.to_record())

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "trace.jsonl"
            path.write_text(line + "\n", encoding="utf-8")
            cases = load_trace(path)
        self.assertEqual(len(cases), 1)
        case = cases[0]
        self.assertEqual(case.id, "round-trip")
        self.assertEqual(case.description, "desc")
        self.assertEqual(case.expected_successful_calls, 1)
        self.assertEqual([event.type for event in case.events], ["approve", "call", "revoke"])
        loaded_args = case.events[0].args
        self.assertEqual(loaded_args, args)
        self.assertIs(type(loaded_args["count"]), int)
        self.assertIs(type(loaded_args["ratio"]), float)
        self.assertIs(type(loaded_args["flag_true"]), bool)
        self.assertIs(type(loaded_args["items"][1]), float)
        self.assertIs(type(loaded_args["items"][2]), bool)
        self.assertEqual(loaded_args, case.events[1].args)


class StrictJsonDomainTests(unittest.TestCase):
    def assert_rejected_without_pollution(self, bad_args, expected_exception, fragment=None):
        recorder = ConsentRecorder("case-strict", "desc", expected_successful_calls=1)
        recorder.approve("tool", {"ok": [1, {"x": "y"}]})
        before = recorder.events
        before_line = recorder.to_jsonl_line()
        with self.assertRaises(expected_exception) as caught:
            recorder.call("tool", bad_args)
        if fragment is not None:
            self.assertIn(fragment, str(caught.exception))
        self.assertEqual(recorder.events, before)
        self.assertEqual(recorder.to_jsonl_line(), before_line)

    def test_non_finite_floats_rejected(self):
        for value in (float("nan"), float("inf"), float("-inf")):
            self.assert_rejected_without_pollution({"n": value}, ValueError, "non-finite float")
        self.assert_rejected_without_pollution({"nested": [1, {"v": float("inf")}]}, ValueError, "non-finite float")

    def test_non_string_keys_rejected_before_serialization(self):
        for key in (1, True, None, 1.5, ("a",)):
            self.assert_rejected_without_pollution({key: "value"}, TypeError, "keys must be strings")
        self.assert_rejected_without_pollution({"outer": {1: "a", "1": "b"}}, TypeError, "keys must be strings")
        self.assert_rejected_without_pollution({"outer": [{"ok": 1}, {2: "two"}]}, TypeError, "keys must be strings")

    def test_non_json_value_types_rejected(self):
        for value in ((1, 2), {1, 2}, b"bytes", bytearray(b"x"), 1 + 2j, object(), OrderedDict([("a", 1)])):
            self.assert_rejected_without_pollution({"v": value}, TypeError, "non-JSON value type")
        self.assert_rejected_without_pollution({"nested": [{"v": (1,)}]}, TypeError, "non-JSON value type")
        with self.assertRaises(TypeError):
            ConsentRecorder("case-strict").approve("tool", [("a", 1)])

    def test_unpaired_surrogates_rejected_everywhere(self):
        for value in ("\ud800", "prefix\udc00suffix", "\ud83d"):  # lone high/low surrogates
            self.assert_rejected_without_pollution({"v": value}, ValueError, "surrogate")
        self.assert_rejected_without_pollution({"\ud800": "v"}, ValueError, "surrogate")
        self.assert_rejected_without_pollution({"nested": [{"\udfff": "v"}]}, ValueError, "surrogate")
        recorder = ConsentRecorder("case-strict")
        with self.assertRaises(ValueError):
            recorder.approve("bad\ud800tool", {})
        with self.assertRaises(ValueError):
            ConsentRecorder("bad\ud800id")
        message = None
        try:
            ConsentRecorder("case-strict").call("tool", {"ok": "\ud800"})
        except ValueError as exc:
            message = str(exc)
        self.assertIsNotNone(message)
        self.assertFalse(any(0xD800 <= ord(char) <= 0xDFFF for char in message))
        # A valid surrogate pair is ordinary Unicode text and is accepted.
        good = ConsentRecorder("good-pair")
        good.call("tool", {"emoji": "\U0001f600"})
        self.assertEqual(good.events[0]["args"]["emoji"], "\U0001f600")

    def test_tool_name_validation_does_not_pollute(self):
        for bad_tool in ("", "   ", None, 7, ("t",)):
            recorder = ConsentRecorder("case-tool")
            with self.assertRaises((TypeError, ValueError)):
                recorder.call(bad_tool, {"ok": 1})
            self.assertEqual(recorder.events, [])

    def test_depth_boundary_matches_schema(self):
        max_nested = MAX_NESTING_DEPTH - 4  # case, events[], event{}, args{}
        accepted_args = {"v": nested_arrays(max_nested)}
        recorder = ConsentRecorder("depth-ok")
        recorder.approve("tool", accepted_args)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "trace.jsonl"
            path.write_text(recorder.to_jsonl_line() + "\n", encoding="utf-8")
            loaded = load_trace(path)
        self.assertEqual(loaded[0].events[0].args, accepted_args)

        too_deep_arrays = {"v": nested_arrays(max_nested + 1)}
        self.assert_rejected_without_pollution(too_deep_arrays, ValueError, "nesting deeper than %d" % MAX_NESTING_DEPTH)

        accepted_objects = {"v": nested_dicts(max_nested)}
        ConsentRecorder("depth-obj-ok").call("tool", accepted_objects)
        too_deep_objects = {"v": nested_dicts(max_nested + 1)}
        self.assert_rejected_without_pollution(too_deep_objects, ValueError, "nesting deeper than %d" % MAX_NESTING_DEPTH)

    @unittest.skipUnless(hasattr(sys, "set_int_max_str_digits"), "needs Python 3.11+ int digit limit")
    def test_integer_digit_limit_rejected_before_recording(self):
        previous = sys.get_int_max_str_digits()
        try:
            sys.set_int_max_str_digits(640)
            recorder = ConsentRecorder("case-bigint")
            recorder.approve("tool", {"ok": 1})
            before = recorder.events
            before_line = recorder.to_jsonl_line()
            with self.assertRaises(ValueError) as caught:
                recorder.call("tool", {"huge": 10 ** 1000})
            self.assertIn("integer is too large", str(caught.exception))
            self.assertEqual(recorder.events, before)
            self.assertEqual(recorder.to_jsonl_line(), before_line)
        finally:
            sys.set_int_max_str_digits(previous)

    def test_circular_references_rejected(self):
        cyclic_list = []
        cyclic_list.append(cyclic_list)
        self.assert_rejected_without_pollution({"v": cyclic_list}, ValueError, "circular reference")

        cyclic_dict = {}
        cyclic_dict["self"] = cyclic_dict
        self.assert_rejected_without_pollution({"v": cyclic_dict}, ValueError, "circular reference")

        indirect = {"a": []}
        indirect["a"].append(indirect)
        self.assert_rejected_without_pollution(indirect, ValueError, "circular reference")

    def test_failed_approve_does_not_pollute_existing_events(self):
        recorder = ConsentRecorder("case-atomic")
        recorder.approve("tool", {"ok": True})
        before = recorder.events
        before_line = recorder.to_jsonl_line()
        for bad_tool, bad_args in (
            ("", {"ok": True}),
            ("tool", {"bad": float("nan")}),
            ("tool", {1: "x"}),
            ("tool", {"bad": (1, 2)}),
            ("tool", {"bad": "\ud800"}),
        ):
            with self.assertRaises((TypeError, ValueError)):
                recorder.approve(bad_tool, bad_args)
            self.assertEqual(recorder.events, before)
            self.assertEqual(recorder.to_jsonl_line(), before_line)

    def test_failed_call_after_events_keeps_prior_events(self):
        recorder = ConsentRecorder("case-atomic-call")
        recorder.approve("tool", {"a": [1, 2]})
        recorder.call("tool", {"a": [1, 2]})
        before = recorder.events
        with self.assertRaises(ValueError):
            recorder.call("tool", {"a": [1, float("inf")]})
        with self.assertRaises(TypeError):
            recorder.call("tool", {"a": [1, (2, 3)]})
        with self.assertRaises(ValueError):
            recorder.call("tool", {"a": [1, "\ud800"]})
        self.assertEqual(recorder.events, before)


class RecorderIntegrationTests(unittest.TestCase):
    def test_integration_snippet_uses_shared_recorder_class(self):
        snippet_path = REPO_ROOT / "examples" / "integration_snippet.py"
        spec = importlib.util.spec_from_file_location("consentdiff_integration_snippet_check", str(snippet_path))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertIs(module.ConsentRecorder, ConsentRecorder)

    def test_old_integration_snippet_command_still_works(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = subprocess.run(
                [sys.executable, str(REPO_ROOT / "examples" / "integration_snippet.py"), tmp],
                cwd=str(REPO_ROOT),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            old_path = Path(tmp) / "old.jsonl"
            new_path = Path(tmp) / "new.jsonl"
            self.assertTrue(old_path.exists() and new_path.exists())
            self.assertEqual(len(load_trace(old_path)), 1)
            self.assertEqual(len(load_trace(new_path)), 1)
            self.assertEqual(load_trace(old_path)[0].expected_successful_calls, 1)

    def test_version_is_v02(self):
        import consentdiff
        self.assertEqual(consentdiff.__version__, "0.2.0")
        self.assertIs(consentdiff.ConsentRecorder, ConsentRecorder)


if __name__ == "__main__":
    unittest.main()
