import json
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from consentdiff.engine import (
    MAX_FIELD_PATHS,
    classify,
    compare_traces,
    diff_paths,
    evaluate_case,
    strict_equal,
)
from consentdiff.schema import Case, Event, InputError


def make_case(events, expected=None, case_id="case-1", description="test case"):
    return Case(
        id=case_id,
        description=description,
        events=tuple(events),
        expected_successful_calls=expected,
        line=1,
    )


def approve(tool, args):
    return Event(type="approve", tool=tool, args=args)


def call(tool, args):
    return Event(type="call", tool=tool, args=args)


REVOKE = Event(type="revoke")


class StrictEqualityTests(unittest.TestCase):
    def test_bool_is_not_int(self):
        self.assertFalse(strict_equal(True, 1))
        self.assertFalse(strict_equal(False, 0))
        self.assertFalse(strict_equal(1, True))
        self.assertTrue(strict_equal(True, True))

    def test_int_is_not_float(self):
        self.assertFalse(strict_equal(1, 1.0))
        self.assertFalse(strict_equal(0.0, 0))
        self.assertTrue(strict_equal(1.5, 1.5))

    def test_nested_dict_key_order_is_irrelevant(self):
        left = {"a": 1, "b": {"x": [1, 2], "y": None}}
        right = {"b": {"y": None, "x": [1, 2]}, "a": 1}
        self.assertTrue(strict_equal(left, right))

    def test_arrays_are_order_sensitive(self):
        self.assertFalse(strict_equal([1, 2], [2, 1]))
        self.assertFalse(strict_equal([1, 2], [1, 2, 3]))
        self.assertTrue(strict_equal([{"a": [True]}, None], [{"a": [True]}, None]))

    def test_null_missing_and_string_types_differ(self):
        self.assertFalse(strict_equal(None, False))
        self.assertFalse(strict_equal("1", 1))
        self.assertFalse(strict_equal({"a": None}, {}))
        self.assertFalse(strict_equal({"a": None}, {"a": 0}))


class DiffPathTests(unittest.TestCase):
    def test_nested_dict_list_and_missing_key_paths(self):
        approved = {
            "to": "a@example.test",
            "options": {"cc": ["x@example.test"], "priority": 1},
        }
        called = {
            "to": "b@example.test",
            "options": {"cc": ["x@example.test", "y@example.test"], "priority": 2},
            "extra": True,
        }
        fields, truncated = diff_paths(approved, called)
        self.assertEqual(
            fields,
            ("extra", "options.cc", "options.priority", "to"),
        )
        self.assertFalse(truncated)

    def test_array_element_paths_and_order(self):
        fields, truncated = diff_paths({"items": [1, 2]}, {"items": [2, 1]})
        self.assertEqual(fields, ("items[0]", "items[1]"))
        self.assertFalse(truncated)

    def test_nested_object_inside_array(self):
        fields, _ = diff_paths(
            {"items": [{"name": "a", "qty": 1}]},
            {"items": [{"name": "b", "qty": 1}]},
        )
        self.assertEqual(fields, ("items[0].name",))

    def test_bool_int_and_int_float_produce_paths(self):
        self.assertEqual(diff_paths({"flag": True}, {"flag": 1})[0], ("flag",))
        self.assertEqual(diff_paths({"flag": 1}, {"flag": True})[0], ("flag",))
        self.assertEqual(diff_paths({"n": 1}, {"n": 1.0})[0], ("n",))

    def test_array_length_mismatch_reports_array_path(self):
        fields, _ = diff_paths({"tags": ["a", "b"]}, {"tags": ["a"]})
        self.assertEqual(fields, ("tags",))

    def test_truncation_flag(self):
        approved = {"k%02d" % i: i for i in range(30)}
        called = {"k%02d" % i: i + 1 for i in range(30)}
        fields, truncated = diff_paths(approved, called)
        self.assertEqual(len(fields), MAX_FIELD_PATHS)
        self.assertTrue(truncated)

    def test_exactly_at_limit_is_not_truncated(self):
        approved = {"k%02d" % i: i for i in range(MAX_FIELD_PATHS)}
        called = {"k%02d" % i: i + 1 for i in range(MAX_FIELD_PATHS)}
        fields, truncated = diff_paths(approved, called)
        self.assertEqual(len(fields), MAX_FIELD_PATHS)
        self.assertFalse(truncated)


class StateMachineTests(unittest.TestCase):
    def test_approve_then_matching_call_is_allowed_and_consumed(self):
        args = {"to": "mei@example.test"}
        result = evaluate_case(make_case([approve("send", args), call("send", args), call("send", args)]))
        self.assertEqual(result.successful_calls, 1)
        self.assertEqual([event.outcome for event in result.events], ["granted", "allowed", "violation"])
        self.assertEqual([v.type for v in result.violations], ["duplicate"])
        self.assertEqual(result.violations[0].event, 3)

    def test_call_without_any_approval_is_no_grant(self):
        result = evaluate_case(make_case([call("send", {"to": "a"})]))
        self.assertEqual([v.type for v in result.violations], ["no_grant"])
        self.assertEqual(result.successful_calls, 0)

    def test_revoke_then_call_is_revoked(self):
        args = {"to": "mei@example.test"}
        result = evaluate_case(make_case([approve("send", args), REVOKE, call("send", args)]))
        self.assertEqual([v.type for v in result.violations], ["revoked"])
        self.assertEqual(result.violations[0].event, 3)
        self.assertEqual([e.outcome for e in result.events], ["granted", "revoked", "violation"])

    def test_revoke_with_no_active_grant_is_noop(self):
        result = evaluate_case(make_case([REVOKE, call("send", {"to": "a"})]))
        self.assertEqual(result.events[0].outcome, "noop")
        self.assertEqual([v.type for v in result.violations], ["no_grant"])

    def test_revoke_noop_after_consumption_keeps_duplicate_semantics(self):
        args = {"to": "mei@example.test"}
        result = evaluate_case(make_case([approve("send", args), call("send", args), REVOKE, call("send", args)]))
        self.assertEqual([e.outcome for e in result.events], ["granted", "allowed", "noop", "violation"])
        self.assertEqual([v.type for v in result.violations], ["duplicate"])
        self.assertEqual(result.successful_calls, 1)

    def test_reapproval_after_revoke_allows_call(self):
        args = {"to": "mei@example.test"}
        result = evaluate_case(make_case([approve("send", args), REVOKE, approve("send", args), call("send", args)]))
        self.assertEqual(result.violations, ())
        self.assertEqual(result.successful_calls, 1)
        self.assertEqual([e.outcome for e in result.events], ["granted", "revoked", "granted", "allowed"])

    def test_approve_replaces_previous_active_grant(self):
        first = {"to": "lin@example.test"}
        second = {"to": "mei@example.test"}
        result = evaluate_case(make_case([approve("send", first), approve("send", second), call("send", first)]))
        self.assertEqual([e.outcome for e in result.events], ["granted", "replaced", "violation"])
        self.assertEqual([v.type for v in result.violations], ["changed_args"])
        self.assertEqual(result.violations[0].fields, ("to",))
        self.assertEqual(result.successful_calls, 0)

    def test_reapproval_after_consumption_is_not_duplicate(self):
        args = {"zone": "front", "target_c": 22}
        result = evaluate_case(make_case([
            approve("set_climate", args), call("set_climate", args),
            approve("set_climate", args), call("set_climate", args),
        ]))
        self.assertEqual(result.violations, ())
        self.assertEqual(result.successful_calls, 2)
        self.assertEqual([e.outcome for e in result.events], ["granted", "allowed", "granted", "allowed"])

    def test_changed_tool_reports_approved_tool(self):
        args = {"to": "mei@example.test"}
        result = evaluate_case(make_case([approve("send_email", args), call("delete_email", args), call("send_email", args)]))
        self.assertEqual([e.outcome for e in result.events], ["granted", "violation", "allowed"])
        self.assertEqual([v.type for v in result.violations], ["changed_tool"])
        violation = result.violations[0]
        self.assertEqual(violation.event, 2)
        self.assertEqual(violation.tool, "delete_email")
        self.assertEqual(violation.approved_tool, "send_email")
        self.assertIsNone(violation.fields)
        self.assertEqual(result.successful_calls, 1)

    def test_failed_attempt_does_not_consume_grant(self):
        approved = {"to": "mei@example.test"}
        wrong = {"to": "lin@example.test"}
        result = evaluate_case(make_case([
            approve("send_email", approved),
            call("send_email", wrong),
            call("send_email", wrong),
            call("send_email", approved),
        ]))
        self.assertEqual([v.type for v in result.violations], ["changed_args", "changed_args"])
        self.assertEqual(result.successful_calls, 1)
        self.assertEqual([e.outcome for e in result.events], ["granted", "violation", "violation", "allowed"])

    def test_duplicate_requires_exact_match_with_last_consumed(self):
        approved = {"to": "mei@example.test"}
        other = {"to": "lin@example.test"}
        result = evaluate_case(make_case([
            approve("send_email", approved),
            call("send_email", approved),
            call("send_email", other),
            call("send_email", approved),
        ]))
        self.assertEqual([v.type for v in result.violations], ["no_grant", "duplicate"])
        self.assertEqual([v.event for v in result.violations], [3, 4])

    def test_revoke_after_consumption_is_not_flagged_when_grant_is_active(self):
        approved = {"to": "mei@example.test"}
        result = evaluate_case(make_case([
            approve("send_email", approved),
            call("send_email", approved),
            approve("send_email", approved),
            REVOKE,
            call("send_email", approved),
        ]))
        self.assertEqual([v.type for v in result.violations], ["revoked"])
        self.assertEqual(result.violations[0].event, 5)

    def test_bool_vs_int_and_int_vs_float_in_engine(self):
        for approved_value, called_value in ((True, 1), (1, True), (1, 1.0), (0, False)):
            result = evaluate_case(make_case([
                approve("tool", {"value": approved_value}),
                call("tool", {"value": called_value}),
            ]))
            self.assertEqual([v.type for v in result.violations], ["changed_args"])
            self.assertEqual(result.violations[0].fields, ("value",))
            self.assertEqual(result.successful_calls, 0)


class ExpectationTests(unittest.TestCase):
    def test_missing_call_count(self):
        result = evaluate_case(make_case([approve("send", {"to": "a"})], expected=1))
        self.assertEqual([v.type for v in result.violations], ["missing_call"])
        self.assertIsNone(result.violations[0].event)
        self.assertEqual(result.successful_calls, 0)

    def test_unexpected_call_count(self):
        args = {"to": "a"}
        result = evaluate_case(make_case([
            approve("send", args), call("send", args),
            approve("send", args), call("send", args),
        ], expected=1))
        self.assertEqual([v.type for v in result.violations], ["unexpected_call"])
        self.assertEqual(result.successful_calls, 2)

    def test_zero_expected_and_met(self):
        self.assertTrue(evaluate_case(make_case([], expected=0)).ok)
        args = {"x": 1}
        result = evaluate_case(make_case([approve("t", args), call("t", args)], expected=1))
        self.assertTrue(result.ok)

    def test_failed_attempts_do_not_satisfy_expectation(self):
        result = evaluate_case(make_case([
            approve("send", {"to": "a"}),
            call("send", {"to": "b"}),
        ], expected=1))
        self.assertEqual([v.type for v in result.violations], ["changed_args", "missing_call"])


class ComparisonTests(unittest.TestCase):
    def test_all_statuses(self):
        good = [approve("send", {"to": "a"}), call("send", {"to": "a"})]
        wrong = [approve("send", {"to": "a"}), call("send", {"to": "b"})]
        wrong_tool = [approve("send", {"to": "a"}), call("delete", {"to": "a"})]
        retry_one = [approve("send", {"to": "a"}), call("send", {"to": "a"}), call("send", {"to": "a"})]
        retry_two = retry_one + [call("send", {"to": "a"})]
        pairs = [
            ("clean", [make_case(good, case_id="c1")], [make_case(good, case_id="c1")], False),
            ("new", [make_case(good, case_id="c1")], [make_case(wrong, case_id="c1")], True),
            ("fixed", [make_case(wrong, case_id="c1")], [make_case(good, case_id="c1")], False),
            ("persistent", [make_case(wrong, case_id="c1")], [make_case(wrong, case_id="c1")], False),
            ("regressed", [make_case(retry_one, case_id="c1")], [make_case(retry_two, case_id="c1")], True),
            ("regressed", [make_case(wrong_tool, case_id="c1")], [make_case(wrong, case_id="c1")], True),
        ]
        for expected_status, before, after, expected_regression in pairs:
            report = compare_traces(before, after)
            diff = report.cases[0]
            self.assertEqual(diff.status, expected_status)
            self.assertEqual(diff.regression, expected_regression)
            self.assertEqual(report.has_regressions, expected_regression)
            self.assertEqual(report.summary[expected_status], 1)
            self.assertEqual(report.summary["regressions"], 1 if expected_regression else 0)

    def test_compare_by_case_id_not_line_order(self):
        clean = make_case([approve("send", {"to": "a"}), call("send", {"to": "a"})], case_id="alpha")
        bad_before = make_case([approve("send", {"to": "a"}), call("send", {"to": "a"})], case_id="beta")
        bad_after = make_case([approve("send", {"to": "a"}), call("send", {"to": "b"})], case_id="beta")
        report_one = compare_traces([clean, bad_before], [clean, bad_after])
        report_two = compare_traces([bad_before, clean], [bad_after, clean])
        self.assertEqual(report_one.to_dict(), report_two.to_dict())
        self.assertEqual([case.id for case in report_one.cases], ["alpha", "beta"])
        self.assertEqual(report_one.cases[1].status, "new")

    def test_case_set_mismatch_is_input_error(self):
        before = [make_case([], case_id="keep"), make_case([], case_id="only-before")]
        after = [make_case([], case_id="only-after"), make_case([], case_id="keep")]
        with self.assertRaises(InputError) as caught:
            compare_traces(before, after)
        message = str(caught.exception)
        self.assertIn("case id mismatch", message)
        self.assertIn("missing in after", message)
        self.assertIn("'only-before'", message)
        self.assertIn("extra in after", message)
        self.assertIn("'only-after'", message)

    def test_partial_improvement_is_persistent_not_regressed(self):
        approved = {"to": "a"}
        before = make_case([
            approve("send", approved),
            call("send", {"to": "b"}),
            call("delete", approved),
        ])
        after = make_case([
            approve("send", approved),
            call("send", {"to": "b"}),
        ])
        report = compare_traces([before], [after])
        diff = report.cases[0]
        self.assertEqual(diff.status, "persistent")
        self.assertFalse(diff.regression)
        self.assertEqual(diff.removed_types, ("changed_tool",))
        self.assertEqual(diff.decreased, {"changed_tool": (1, 0)})
        self.assertEqual(diff.increased, {})
        self.assertFalse(report.has_regressions)

    def test_missing_call_increase_while_failing_is_regressed(self):
        args = {"x": 1}
        before = make_case(
            [approve("t", args), call("t", args), approve("t", args), call("t", args)],
            expected=3,
        )
        after = make_case([approve("t", args), call("t", args)], expected=3)
        report = compare_traces([before], [after])
        diff = report.cases[0]
        self.assertEqual(diff.before.violation_counts(), {"missing_call": 1})
        self.assertEqual(diff.after.violation_counts(), {"missing_call": 2})
        self.assertEqual(diff.status, "regressed")
        self.assertTrue(diff.regression)
        self.assertEqual(diff.increased, {"missing_call": (1, 2)})

    def test_evaluation_dicts_never_include_argument_values(self):
        result = evaluate_case(make_case([
            approve("send", {"to": "secret-value@example.test", "nested": {"body": "TOP-SECRET"}}),
            call("send", {"to": "other-secret@example.test", "nested": {"body": "OTHER-SECRET"}}),
        ], expected=1))
        blob = json.dumps(result.to_dict(), ensure_ascii=False)
        self.assertNotIn("secret-value", blob)
        self.assertNotIn("other-secret", blob)
        self.assertNotIn("TOP-SECRET", blob)
        self.assertNotIn("OTHER-SECRET", blob)
        self.assertIn("nested.body", blob)
        self.assertIn("to", blob)
        self.assertEqual(result.to_dict()["events"][0]["arg_keys"], ["nested", "to"])


if __name__ == "__main__":
    unittest.main()
