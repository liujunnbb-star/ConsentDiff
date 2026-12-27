import json
import sys
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
EXAMPLES = REPO_ROOT / "examples"

from consentdiff.engine import compare_traces
from consentdiff.render import render_html, render_json, render_text
from consentdiff.schema import load_trace

VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}


class BalanceParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.errors = []
        self.tags = []

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        if tag not in VOID_TAGS:
            self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        self.tags.append(tag)

    def handle_endtag(self, tag):
        if tag in VOID_TAGS:
            self.errors.append("closing void tag %s" % tag)
        elif not self.stack:
            self.errors.append("unexpected closing tag %s" % tag)
        elif self.stack[-1] != tag:
            self.errors.append("mismatched closing tag %s (open: %s)" % (tag, self.stack[-1]))
        else:
            self.stack.pop()


class ReportTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_cleanup = self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def write_jsonl(self, name, records):
        path = self.dir / name
        path.write_text(
            "\n".join(json.dumps(record, ensure_ascii=False) for record in records) + "\n",
            encoding="utf-8",
        )
        return path

    def report_from(self, before_records, after_records):
        before = load_trace(self.write_jsonl("before.jsonl", before_records))
        after = load_trace(self.write_jsonl("after.jsonl", after_records))
        return compare_traces(before, after)

    def examples_report(self):
        return compare_traces(
            load_trace(EXAMPLES / "before.jsonl"),
            load_trace(EXAMPLES / "after.jsonl"),
        )

    def assert_balanced_html(self, document):
        parser = BalanceParser()
        parser.feed(document)
        parser.close()
        self.assertEqual(parser.errors, [])
        self.assertEqual(parser.stack, [])
        self.assertIn("html", parser.tags)
        self.assertIn("body", parser.tags)


class HtmlSafetyTests(ReportTestCase):
    def test_html_escapes_every_dynamic_field_and_omits_values(self):
        malicious_id = '<script>alert("id")</script>'
        malicious_desc = '</h2><img src=x onerror=alert("desc")><svg/onload=alert(1)>'
        malicious_tool = 'send<script>alert("tool")</script>'
        malicious_key = '<b onmouseover="alert(1)">to'
        approved_args = {
            malicious_key: "SECRET-VALUE-XYZ",
            "nested": {"<i>": "SECRET-NESTED-VALUE"},
        }
        called_args = {
            malicious_key: "SECRET-OTHER-VALUE",
            "nested": {"<i>": "SECRET-NESTED-VALUE"},
        }
        before = [{
            "id": malicious_id,
            "description": malicious_desc,
            "expected_successful_calls": 1,
            "events": [
                {"type": "approve", "tool": malicious_tool, "args": approved_args},
                {"type": "call", "tool": malicious_tool, "args": approved_args},
            ],
        }]
        after = [{
            "id": malicious_id,
            "description": malicious_desc,
            "expected_successful_calls": 1,
            "events": [
                {"type": "approve", "tool": malicious_tool, "args": approved_args},
                {"type": "call", "tool": malicious_tool, "args": called_args},
            ],
        }]
        report = self.report_from(before, after)
        text = render_text(report)
        json_text = render_json(report)
        html_text = render_html(report)

        for output in (text, json_text, html_text):
            for secret in ("SECRET-VALUE-XYZ", "SECRET-OTHER-VALUE", "SECRET-NESTED-VALUE"):
                self.assertNotIn(secret, output)
        self.assertNotIn("<script", html_text)
        self.assertNotIn("<img", html_text)
        self.assertNotIn("<svg", html_text)
        self.assertNotIn("<b onmouseover", html_text)
        self.assertNotIn("<i>", html_text)
        self.assertIn("&lt;script&gt;", html_text)
        self.assertIn("&lt;/h2&gt;&lt;img src=x onerror=alert(&quot;desc&quot;)&gt;", html_text)
        self.assertIn("&lt;b onmouseover=&quot;alert(1)&quot;&gt;to", html_text)
        self.assertIn("&lt;script&gt;alert(&quot;id&quot;)&lt;/script&gt;", html_text)
        self.assertIn("send&lt;script&gt;alert(&quot;tool&quot;)&lt;/script&gt;", html_text)
        self.assert_balanced_html(html_text)
        parsed = json.loads(json_text)
        self.assertEqual(parsed["cases"][0]["id"], malicious_id)
        self.assertEqual(parsed["cases"][0]["status"], "new")

    def test_text_report_sanitizes_newlines_and_control_characters(self):
        description = "first line\nsecond line\tend\x00<script>x</script>"
        args = {"to": "a@example.test"}
        record = {
            "id": "control-case",
            "description": description,
            "events": [
                {"type": "approve", "tool": "send", "args": args},
                {"type": "call", "tool": "send", "args": args},
            ],
        }
        report = self.report_from([record], [record])
        text = render_text(report)
        self.assertIn("[CLEAN] control-case — first line second line end?<script>x</script>", text)
        self.assertNotIn("\x00", text)
        self.assertNotIn("\nsecond line", text)
        html_text = render_html(report)
        self.assertNotIn("\x00", html_text)
        self.assertNotIn("<script>x</script>", html_text)
        self.assertIn("&lt;script&gt;x&lt;/script&gt;", html_text)
        self.assert_balanced_html(html_text)

    def test_html_is_self_contained_and_offline(self):
        html_text = render_html(self.examples_report())
        self.assertTrue(html_text.startswith("<!doctype html>"))
        self.assertIn('<meta charset="utf-8">', html_text)
        self.assertIn('<html lang="en">', html_text)
        self.assertIn("<style>", html_text)
        for forbidden in ("http://", "https://", "//cdn", "<script", "<link", "@import", "src=", "href=", "url(", "javascript:"):
            self.assertNotIn(forbidden, html_text)
        self.assertGreater(len(html_text), 15000)
        self.assert_balanced_html(html_text)

    def test_html_side_by_side_timeline_and_all_status_badges(self):
        html_text = render_html(self.examples_report())
        self.assertEqual(html_text.count('class="case status-'), 10)
        for badge in ("badge-new", "badge-regressed", "badge-clean", "badge-fixed", "badge-persistent"):
            self.assertIn(badge, html_text)
        for marker in (
            'class="timeline"',
            'aria-label="Side-by-side event timeline"',
            ">Before<",
            ">After<",
            'class="tl-row is-diff"',
            "Side-by-side event timeline",
            "changed_args",
            "changed_tool",
            "approved tool: <code>create_event</code>",
            "fields: <code>event.end</code>, <code>event.start</code>",
            "Expected successful calls",
            "of 1 expected",
            "missing_call",
            "revoked",
            "duplicate",
        ):
            self.assertIn(marker, html_text)
        self.assertNotIn("No regressions — CI exit code 0", html_text)
        self.assertIn("Regressions found — CI exit code 1", html_text)

    def test_html_no_regressions_verdict(self):
        report = compare_traces(
            load_trace(EXAMPLES / "after.jsonl"),
            load_trace(EXAMPLES / "after.jsonl"),
        )
        self.assertFalse(report.has_regressions)
        html_text = render_html(report)
        self.assertIn("No regressions — CI exit code 0", html_text)
        self.assertIn('class="verdict verdict-good"', html_text)
        self.assertNotIn('class="verdict verdict-bad"', html_text)
        self.assertEqual(html_text.count('class="badge badge-clean"'), 2)
        self.assertEqual(html_text.count('class="badge badge-persistent"'), 8)
        self.assert_balanced_html(html_text)

    def test_html_fields_truncation_marker(self):
        approved = {"k%02d" % index: index for index in range(30)}
        called = {"k%02d" % index: index + 1 for index in range(30)}
        clean = {
            "id": "big",
            "events": [
                {"type": "approve", "tool": "t", "args": approved},
                {"type": "call", "tool": "t", "args": approved},
            ],
        }
        changed = {
            "id": "big",
            "events": [
                {"type": "approve", "tool": "t", "args": approved},
                {"type": "call", "tool": "t", "args": called},
            ],
        }
        report = self.report_from([clean], [changed])
        text = render_text(report)
        html_text = render_html(report)
        payload = json.loads(render_json(report))
        self.assertIn("(truncated)", text)
        self.assertIn("(truncated)", html_text)
        violation = payload["cases"][0]["after"]["violations"][0]
        self.assertEqual(len(violation["fields"]), 20)
        self.assertTrue(violation["fields_truncated"])

    def test_empty_events_render_cleanly(self):
        record = {"id": "empty", "events": [], "expected_successful_calls": 0}
        report = self.report_from([record], [record])
        html_text = render_html(report)
        self.assertIn("no events", html_text)
        self.assertIn("[CLEAN] empty", render_text(report))
        self.assert_balanced_html(html_text)


class TextAndJsonReportTests(ReportTestCase):
    def test_text_report_contains_summary_statuses_steps_and_fields(self):
        text = render_text(self.examples_report())
        self.assertIn("Summary: 10 cases | clean 1 | fixed 1 | persistent 1 | new 5 | regressed 2 | regressions 7", text)
        self.assertIn("Verdict: REGRESSIONS FOUND (exit 1)", text)
        self.assertIn("Privacy:", text)
        for marker in (
            "[NEW] 01-mail-retarget",
            "[REGRESSED] 05-calendar-retry-increase",
            "[REGRESSED] 06-calendar-tool-swap",
            "[CLEAN] 07-cabin-reapproval",
            "[FIXED] 08-cabin-reapproval-fix",
            "[PERSISTENT] 10-mail-persistent",
            "after step 3: call send_email -> changed_args (fields: to)",
            "after step 2: call delete_event -> changed_tool (approved tool: create_event)",
            "before step 3: call set_climate -> changed_args (fields: target_c)",
            "after check: missing_call x1 (expected 1, successful 0)",
        ):
            self.assertIn(marker, text)
        for secret in ("lin@example.test", "mei@example.test", "Please review Draft A.", "Design sync"):
            self.assertNotIn(secret, text)

    def test_json_report_structure_and_changes(self):
        payload = json.loads(render_json(self.examples_report()))
        self.assertEqual(payload["consentdiff_version"], "0.2.0")
        self.assertEqual(
            payload["summary"],
            {"total": 10, "clean": 1, "fixed": 1, "persistent": 1, "new": 5, "regressed": 2, "regressions": 7},
        )
        self.assertTrue(payload["has_regressions"])
        by_id = {case["id"]: case for case in payload["cases"]}
        self.assertEqual(
            by_id["05-calendar-retry-increase"]["changes"]["increased"],
            {"duplicate": {"before": 1, "after": 2}},
        )
        self.assertEqual(by_id["06-calendar-tool-swap"]["changes"]["added_types"], ["changed_tool"])
        self.assertEqual(by_id["06-calendar-tool-swap"]["changes"]["removed_types"], ["changed_args"])
        self.assertEqual(by_id["08-cabin-reapproval-fix"]["status"], "fixed")
        self.assertEqual(by_id["08-cabin-reapproval-fix"]["changes"]["successful_calls"], {"before": 0, "after": 1})
        self.assertEqual(by_id["07-cabin-reapproval"]["status"], "clean")
        self.assertEqual(by_id["07-cabin-reapproval"]["before"]["violation_counts"], {})
        self.assertEqual(
            by_id["01-mail-retarget"]["after"]["violations"][0],
            {"type": "changed_args", "event": 3, "tool": "send_email", "fields": ["to"]},
        )
        self.assertEqual(by_id["10-mail-persistent"]["status"], "persistent")
        self.assertFalse(by_id["10-mail-persistent"]["regression"])
        self.assertEqual(by_id["09-cabin-noop"]["after"]["violation_counts"], {"missing_call": 1})
        blob = json.dumps(payload, ensure_ascii=False)
        for secret in ("lin@example.test", "mei@example.test", "Please review Draft A.", "Design sync"):
            self.assertNotIn(secret, blob)


if __name__ == "__main__":
    unittest.main()
