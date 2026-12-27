import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = REPO_ROOT / "examples"


def run_cli(*args, cwd=REPO_ROOT):
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, "-m", "consentdiff"] + list(args),
        cwd=str(cwd),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def event(event_type, tool=None, args=None):
    record = {"type": event_type}
    if event_type != "revoke":
        record["tool"] = tool
        record["args"] = args
    return record


def case_record(case_id, events, expected=None, description="synthetic case"):
    record = {"id": case_id, "description": description, "events": events}
    if expected is not None:
        record["expected_successful_calls"] = expected
    return record


def write_jsonl(directory, name, records):
    path = Path(directory) / name
    path.write_text(
        "\n".join(json.dumps(record, ensure_ascii=False) for record in records) + "\n",
        encoding="utf-8",
    )
    return path


def read_expected(name):
    return (EXAMPLES / name).read_text(encoding="utf-8")


class GoldenFilesTests(unittest.TestCase):
    def test_demo_exits_zero_and_matches_expected_file(self):
        result = run_cli("demo")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout, read_expected("expected_demo.txt"))
        self.assertIn("Demo exit code: 0", result.stdout)
        self.assertIn("Verdict: REGRESSIONS FOUND (diff would exit 1)", result.stdout)
        self.assertNotIn("REGRESSIONS FOUND (exit 1)", result.stdout)

    def test_diff_examples_text_matches_expected_and_exits_one(self):
        result = run_cli("diff", "examples/before.jsonl", "examples/after.jsonl")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout, read_expected("expected_report.txt"))
        self.assertIn("Verdict: REGRESSIONS FOUND (exit 1)", result.stdout)

    def test_diff_examples_json_matches_expected_and_exits_one(self):
        result = run_cli("diff", "examples/before.jsonl", "examples/after.jsonl", "--json")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout, read_expected("expected_report.json"))
        payload = json.loads(result.stdout)
        self.assertTrue(payload["has_regressions"])
        self.assertEqual(payload["summary"]["total"], 10)
        self.assertEqual(payload["summary"]["regressions"], 7)
        self.assertEqual(
            [item["status"] for item in payload["cases"]],
            ["new", "new", "new", "new", "regressed", "regressed", "clean", "fixed", "new", "persistent"],
        )

    def test_archived_outputs_do_not_leak_argument_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            html_path = Path(tmp) / "report.html"
            result = run_cli(
                "diff", "examples/before.jsonl", "examples/after.jsonl", "--html", str(html_path)
            )
            self.assertEqual(result.returncode, 1)
            outputs = [
                read_expected("expected_report.txt"),
                read_expected("expected_report.json"),
                read_expected("expected_demo.txt"),
                html_path.read_text(encoding="utf-8"),
            ]
        for output in outputs:
            for secret in ("lin@example.test", "mei@example.test", "Please review Draft A.", "Design sync"):
                self.assertNotIn(secret, output)


class ExitCodeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.args = {"to": "a@example.test"}
        self.good = [
            event("approve", "send_email", self.args),
            event("call", "send_email", self.args),
        ]
        self.wrong = [
            event("approve", "send_email", self.args),
            event("call", "send_email", {"to": "b@example.test"}),
        ]

    def diff(self, before_records, after_records, *extra):
        before = write_jsonl(self.dir, "before.jsonl", before_records)
        after = write_jsonl(self.dir, "after.jsonl", after_records)
        return run_cli("diff", str(before), str(after), *extra)

    def test_clean_fixed_and_persistent_exit_zero(self):
        clean = self.diff([case_record("c", self.good)], [case_record("c", self.good)])
        self.assertEqual(clean.returncode, 0)
        self.assertIn("Verdict: NO REGRESSIONS (exit 0)", clean.stdout)

        fixed = self.diff([case_record("c", self.wrong)], [case_record("c", self.good)])
        self.assertEqual(fixed.returncode, 0)
        self.assertIn("[FIXED] c", fixed.stdout)

        persistent = self.diff([case_record("c", self.wrong)], [case_record("c", self.wrong)])
        self.assertEqual(persistent.returncode, 0)
        self.assertIn("[PERSISTENT] c", persistent.stdout)

    def test_new_and_regressed_exit_one(self):
        new = self.diff([case_record("c", self.good)], [case_record("c", self.wrong)])
        self.assertEqual(new.returncode, 1)
        self.assertIn("[NEW] c", new.stdout)
        retry = self.good + [event("call", "send_email", self.args)]
        regressed = self.diff(
            [case_record("c", self.good + [event("call", "send_email", self.args)])],
            [case_record("c", retry + [event("call", "send_email", self.args)])],
        )
        self.assertEqual(regressed.returncode, 1)
        self.assertIn("[REGRESSED] c", regressed.stdout)

    def assert_bad_input(self, result, *fragments):
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertTrue(result.stderr.startswith("consentdiff: error:"), result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        for fragment in fragments:
            self.assertIn(fragment, result.stderr)

    def test_missing_files_and_empty_input_exit_two(self):
        missing = run_cli("diff", str(self.dir / "nope.jsonl"), str(self.dir / "nope2.jsonl"))
        self.assert_bad_input(missing, "file not found")
        empty = self.dir / "empty.jsonl"
        empty.write_text("", encoding="utf-8")
        self.assert_bad_input(run_cli("diff", str(empty), str(empty)), "no cases found")

    def test_malformed_json_duplicate_ids_unknown_event_and_mismatch_exit_two(self):
        before = write_jsonl(self.dir, "before.jsonl", [case_record("c", self.good)])
        bad_json = self.dir / "bad.jsonl"
        bad_json.write_text("{not json\n", encoding="utf-8")
        self.assert_bad_input(run_cli("diff", str(before), str(bad_json), "--json"), "invalid JSON")

        dup = write_jsonl(self.dir, "dup.jsonl", [case_record("c", self.good), case_record("c", self.good)])
        self.assert_bad_input(run_cli("diff", str(before), str(dup)), "duplicate case id")

        unknown = write_jsonl(
            self.dir,
            "unknown.jsonl",
            [case_record("c", [event("approve", "send_email", self.args), event("execute", "send_email", self.args)])],
        )
        self.assert_bad_input(run_cli("diff", str(before), str(unknown)), "unknown event type 'execute'")

        extra = write_jsonl(self.dir, "extra.jsonl", [case_record("c", self.good), case_record("other", self.good)])
        self.assert_bad_input(run_cli("diff", str(before), str(extra)), "case id mismatch", "extra in after", "'other'")

        fewer = write_jsonl(self.dir, "fewer.jsonl", [])
        self.assert_bad_input(run_cli("diff", str(extra), str(before)), "case id mismatch", "missing in after", "'other'")
        self.assert_bad_input(run_cli("diff", str(before), str(fewer)), "no cases found")

    def test_robustness_rejections_exit_two(self):
        before = write_jsonl(self.dir, "before.jsonl", [case_record("c", self.good)])
        raw = '{"id": "c", "events": [{"type": "approve", "tool": "t", "args": %s}]}\n'
        cases = [
            (
                "overflow.jsonl",
                raw % '{"n": 1e500}',
                ("invalid JSON", "finite float range"),
            ),
            (
                "surrogate.jsonl",
                raw % r'{"to": "\ud800"}',
                ("invalid string", "unpaired Unicode surrogate"),
            ),
            (
                "deep.jsonl",
                '{"id": "c", "events": [{"type": "approve", "tool": "t", "args": {"v": '
                + "[" * 100
                + "1"
                + "]" * 100
                + "}}]}\n",
                ("nesting is too deep", "maximum depth is 32"),
            ),
            (
                "huge-expected.jsonl",
                json.dumps(case_record("c", self.good, expected=10001)) + "\n",
                ("expected_successful_calls", "at most 10000"),
            ),
        ]
        for name, content, fragments in cases:
            path = self.dir / name
            path.write_text(content, encoding="utf-8")
            result = run_cli("diff", str(before), str(path))
            self.assert_bad_input(result, *fragments)

    def test_html_write_failure_returns_two(self):
        result = self.diff([case_record("c", self.good)], [case_record("c", self.wrong)], "--html", str(self.dir))
        self.assert_bad_input(result, "cannot write HTML report")

    def test_html_not_created_on_bad_input(self):
        bad = self.dir / "bad.jsonl"
        bad.write_text("{bad\n", encoding="utf-8")
        before = write_jsonl(self.dir, "before.jsonl", [case_record("c", self.good)])
        target = self.dir / "should-not-exist.html"
        result = run_cli("diff", str(before), str(bad), "--html", str(target))
        self.assert_bad_input(result, "invalid JSON")
        self.assertFalse(target.exists())

    def test_no_subcommand_help_and_version(self):
        no_args = run_cli()
        self.assertEqual(no_args.returncode, 2)
        self.assertEqual(no_args.stdout, "")
        self.assertIn("demo", no_args.stderr)
        self.assertIn("diff", no_args.stderr)

        help_result = run_cli("--help")
        self.assertEqual(help_result.returncode, 0)
        self.assertIn("demo", help_result.stdout)
        self.assertIn("diff", help_result.stdout)

        version = run_cli("--version")
        self.assertEqual(version.returncode, 0)
        self.assertIn("consentdiff 0.2.0", version.stdout)

        diff_help = run_cli("diff", "--help")
        self.assertEqual(diff_help.returncode, 0)
        self.assertIn("--json", diff_help.stdout)
        self.assertIn("--html", diff_help.stdout)


class HtmlOverwriteProtectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.before = self.dir / "before.jsonl"
        self.after = self.dir / "after.jsonl"
        shutil.copyfile(EXAMPLES / "before.jsonl", self.before)
        shutil.copyfile(EXAMPLES / "after.jsonl", self.after)
        self.before_bytes = self.before.read_bytes()
        self.after_bytes = self.after.read_bytes()

    def assert_refused(self, target, source):
        result = run_cli("diff", str(self.before), str(self.after), "--html", str(target))
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("consentdiff: error:", result.stderr)
        self.assertIn("refusing to write HTML report", result.stderr)
        self.assertIn("same file as input trace", result.stderr)
        self.assertIn(str(source), result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(self.before.read_bytes(), self.before_bytes)
        self.assertEqual(self.after.read_bytes(), self.after_bytes)

    def test_refuses_output_equal_to_before_input(self):
        self.assert_refused(self.before, self.before)

    def test_refuses_output_equal_to_after_input(self):
        self.assert_refused(self.after, self.after)

    def test_refuses_output_through_unnormalized_path(self):
        sub = self.dir / "sub"
        sub.mkdir()
        target = sub / ".." / "before.jsonl"
        self.assert_refused(target, self.before)

    def test_refuses_symlink_to_before_input(self):
        link = self.dir / "report.html"
        os.symlink(self.before, link)
        self.assert_refused(link, self.before)
        self.assertTrue(link.is_symlink())

    def test_refuses_hardlink_to_after_input(self):
        link = self.dir / "hardlink.html"
        os.link(self.after, link)
        self.assert_refused(link, self.after)
        self.assertTrue(os.path.samefile(link, self.after))

    def test_allows_distinct_output_file(self):
        target = self.dir / "report.html"
        result = run_cli("diff", str(self.before), str(self.after), "--html", str(target))
        self.assertEqual(result.returncode, 1)
        self.assertIn("<section class=\"case status-new\"", target.read_text(encoding="utf-8"))
        self.assertEqual(self.before.read_bytes(), self.before_bytes)
        self.assertEqual(self.after.read_bytes(), self.after_bytes)

    def test_json_and_html_together(self):
        target = self.dir / "report.html"
        result = run_cli("diff", str(self.before), str(self.after), "--json", "--html", str(target))
        self.assertEqual(result.returncode, 1)
        payload = json.loads(result.stdout)
        self.assertTrue(payload["has_regressions"])
        self.assertTrue(target.exists())

    def test_reordered_inputs_produce_identical_json(self):
        before_lines = (EXAMPLES / "before.jsonl").read_text(encoding="utf-8").splitlines()
        after_lines = (EXAMPLES / "after.jsonl").read_text(encoding="utf-8").splitlines()
        rev_before = self.dir / "rev-before.jsonl"
        rev_after = self.dir / "rev-after.jsonl"
        rev_before.write_text("\n".join(reversed(before_lines)) + "\n", encoding="utf-8")
        rev_after.write_text("\n".join(reversed(after_lines)) + "\n", encoding="utf-8")
        result = run_cli("diff", str(rev_before), str(rev_after), "--json")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, read_expected("expected_report.json"))


if __name__ == "__main__":
    unittest.main()
