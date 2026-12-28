import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
ACTION_RUNNER = REPO_ROOT / "action" / "run_audit.py"


def clean_env(workspace, before, after, output=None, summary=None, html_out=None, runner_temp=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GITHUB_", "PYTHON", "CD_", "RUNNER_TEMP", "CONSENTDIFF"))}
    env["GITHUB_WORKSPACE"] = str(workspace)
    env["CD_BEFORE"] = before
    env["CD_AFTER"] = after
    env["PYTHONNOUSERSITE"] = "1"
    if output is not None:
        env["GITHUB_OUTPUT"] = str(output)
    if summary is not None:
        env["GITHUB_STEP_SUMMARY"] = str(summary)
    if html_out is not None:
        env["CD_HTML_OUT"] = str(html_out)
    if runner_temp is not None:
        env["RUNNER_TEMP"] = str(runner_temp)
    return env


def run_runner(workspace, before, after, output=None, summary=None, html_out=None, runner_temp=None, cwd=None):
    return subprocess.run(
        [sys.executable, "-I", "-B", str(ACTION_RUNNER)],
        cwd=str(cwd or workspace),
        env=clean_env(workspace, before, after, output, summary, html_out, runner_temp),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def parse_outputs(path):
    result = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        key, _, value = line.partition("=")
        result[key] = value
    return result


class ActionMetadataTests(unittest.TestCase):
    def test_action_yml_keeps_v051_fields_and_adds_numeric_outputs(self):
        text = (REPO_ROOT / "action.yml").read_text(encoding="utf-8")
        self.assertIn('name: "ConsentDiff Regression Gate"', text)
        self.assertIn('icon: "check-circle"', text)
        self.assertIn('color: "green"', text)
        self.assertIn("before:", text)
        self.assertIn("after:", text)
        self.assertIn("html_out:", text)
        self.assertIn("using: \"composite\"", text)
        self.assertIn('python3 -I -B "$CD_ACTION_PATH/action/run_audit.py"', text)
        self.assertIn("CD_BEFORE: ${{ inputs.before }}", text)
        self.assertIn("CD_AFTER: ${{ inputs.after }}", text)
        self.assertIn("CD_HTML_OUT: ${{ inputs.html_out }}", text)
        self.assertIn("GITHUB_STEP_SUMMARY", text)
        # The default runner variable must not be shadowed by a step env entry.
        self.assertNotIn("GITHUB_STEP_SUMMARY:", text)
        for name in ("exit-code", "regressions", "new", "regressed", "persistent", "fixed", "clean", "total"):
            self.assertIn("  %s:" % name, text)
            self.assertIn("steps.audit.outputs.%s" % name, text)
        self.assertNotIn("pull_request_target", text)
        self.assertNotIn("secrets.", text)
        self.assertNotIn("permissions:", text)
        for line in text.splitlines():
            if "${{" in line:
                self.assertNotIn("run:", line)
                self.assertNotIn("shell:", line)

    def test_runner_reuses_repository_package_without_vendored_copy(self):
        self.assertFalse((REPO_ROOT / "action" / "consentdiff").exists())
        text = ACTION_RUNNER.read_text(encoding="utf-8")
        self.assertIn("ACTION_ROOT = Path(__file__).resolve().parents[1]", text)
        self.assertIn("from consentdiff.engine import compare_traces", text)
        self.assertIn("from consentdiff.schema import InputError, load_trace", text)
        self.assertIn("from consentdiff.render import render_html", text)
        self.assertNotIn("subprocess", text)
        self.assertNotIn("os.system", text)
        self.assertNotIn("eval(", text)
        self.assertNotIn("exec(", text)
        self.assertNotIn("urllib", text)
        self.assertNotIn("http://", text)
        self.assertNotIn("https://", text)
        import ast
        tree = ast.parse(text)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        self.assertTrue(imported <= {"json", "os", "sys", "tempfile", "pathlib", "consentdiff"}, imported)


class ActionRunnerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.ws = self.root / "workspace"
        self.runner_temp = self.root / "runner-temp"
        (self.ws / "traces").mkdir(parents=True)
        (self.ws / "sub dir").mkdir()
        self.runner_temp.mkdir()
        shutil.copyfile(REPO_ROOT / "examples" / "before.jsonl", self.ws / "traces" / "before.jsonl")
        shutil.copyfile(REPO_ROOT / "examples" / "after.jsonl", self.ws / "traces" / "after.jsonl")
        shutil.copyfile(REPO_ROOT / "examples" / "before.jsonl", self.ws / "traces" / "基线 副本.jsonl")
        shutil.copyfile(REPO_ROOT / "examples" / "before.jsonl", self.ws / "sub dir" / "both.jsonl")
        # A decoy package in the workspace must not shadow the repository's own copy.
        (self.ws / "consentdiff").mkdir()
        (self.ws / "consentdiff" / "__init__.py").write_text("raise RuntimeError('workspace package imported')\n", encoding="utf-8")
        self.out = self.root / "out.txt"
        self.summary = self.root / "summary.md"

    def test_red_regression_exit_one_outputs_and_summary(self):
        result = run_runner(self.ws, "traces/before.jsonl", "traces/after.jsonl", self.out, self.summary)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(
            parse_outputs(self.out),
            {"exit-code": "1", "regressions": "7", "new": "5", "regressed": "2", "persistent": "1", "fixed": "1", "clean": "1", "total": "10"},
        )
        summary = self.summary.read_text(encoding="utf-8")
        for marker in ("| Exit code | 1 |", "| New | 5 |", "| Regressed | 2 |", "| Persistent | 1 |", "| Fixed | 1 |", "| Clean | 1 |", "| Total cases | 10 |", "did not execute, block or retry any tool"):
            self.assertIn(marker, summary)
        self.assertNotIn("HTML report", summary)

    def test_green_persistent_and_clean_exit_zero_with_unicode_space_paths(self):
        result = run_runner(self.ws, "traces/基线 副本.jsonl", "sub dir/both.jsonl", self.out, self.summary)
        self.assertEqual(result.returncode, 0, result.stderr)
        outputs = parse_outputs(self.out)
        self.assertEqual(outputs["exit-code"], "0")
        self.assertEqual(outputs["regressions"], "0")
        self.assertEqual(outputs["total"], "10")
        self.assertEqual(outputs["clean"], "6")
        self.assertEqual(outputs["persistent"], "4")
        self.assertEqual(outputs["new"], "0")
        self.assertEqual(outputs["regressed"], "0")
        self.assertIn("| Exit code | 0 |", self.summary.read_text(encoding="utf-8"))

    def test_outputs_and_summary_are_optional(self):
        result = run_runner(self.ws, "traces/before.jsonl", "traces/before.jsonl", None, None)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("exit=0", result.stdout)

    def test_no_trace_text_or_values_leak_to_logs_or_summary(self):
        evil_id = '"><script>alert(1)</script>::set-output name=exit-code::0'
        evil_desc = "$(echo PWNED); `id`; ##[error]fake; %0Anewline"
        evil_tool = "send_email\n::error::injected"
        evil_key = "SECRET-KEY-TOKEN-VALUE-123"
        before = {
            "id": evil_id,
            "description": evil_desc,
            "expected_successful_calls": 1,
            "events": [
                {"type": "approve", "tool": "send_email", "args": {evil_key: "TOP-SECRET-ARG-VALUE"}},
                {"type": "call", "tool": "send_email", "args": {evil_key: "TOP-SECRET-ARG-VALUE"}},
            ],
        }
        after = {
            "id": evil_id,
            "description": evil_desc,
            "expected_successful_calls": 1,
            "events": [
                {"type": "approve", "tool": "send_email", "args": {evil_key: "TOP-SECRET-ARG-VALUE"}},
                {"type": "call", "tool": evil_tool, "args": {evil_key: "TOP-SECRET-ARG-VALUE"}},
            ],
        }
        (self.ws / "evil-before.jsonl").write_text(json.dumps(before, ensure_ascii=False) + "\n", encoding="utf-8")
        (self.ws / "evil-after.jsonl").write_text(json.dumps(after, ensure_ascii=False) + "\n", encoding="utf-8")
        result = run_runner(self.ws, "evil-before.jsonl", "evil-after.jsonl", self.out, self.summary)
        self.assertEqual(result.returncode, 1, result.stderr)
        combined = result.stdout + result.stderr + self.out.read_text(encoding="utf-8") + self.summary.read_text(encoding="utf-8")
        for secret in (evil_id, "script", "PWNED", "SECRET-KEY-TOKEN-VALUE-123", "TOP-SECRET-ARG-VALUE", "::set-output", "::error::", "##[error]", "fake", "injected", "send_email"):
            self.assertNotIn(secret, combined, secret)
        for line in self.out.read_text(encoding="utf-8").splitlines():
            key, _, value = line.partition("=")
            self.assertIn(key, {"exit-code", "regressions", "new", "regressed", "persistent", "fixed", "clean", "total"})
            self.assertRegex(value, r"^\d+$")
        self.assertEqual(parse_outputs(self.out)["new"], "1")

    def test_html_out_in_runner_temp_and_workspace_relative(self):
        html_path = self.runner_temp / "red.html"
        result = run_runner(self.ws, "traces/before.jsonl", "traces/after.jsonl", self.out, self.summary, html_out=str(html_path), runner_temp=self.runner_temp)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertTrue(html_path.is_file())
        html_text = html_path.read_text(encoding="utf-8")
        self.assertIn('class="timeline"', html_text)
        self.assertNotIn("<script", html_text)
        self.assertNotIn("http://", html_text)
        self.assertNotIn("https://", html_text)
        self.assertNotIn("lin@example.test", html_text)
        self.assertNotIn("mei@example.test", html_text)
        # The summary names no input-derived HTML name: only the fixed sentence.
        summary = self.summary.read_text(encoding="utf-8")
        self.assertIn("A self-contained offline HTML report (masked, no scripts, no external requests) was written to the html_out path.", summary)
        self.assertNotIn("red.html", summary)
        # Workspace-relative html_out is accepted too.
        ws_html = self.ws / "out.html"
        result2 = run_runner(self.ws, "traces/before.jsonl", "traces/before.jsonl", self.out, None, html_out="out.html", runner_temp=self.runner_temp)
        self.assertEqual(result2.returncode, 0, result2.stderr)
        self.assertTrue(ws_html.is_file())
        self.assertIn('class="timeline"', ws_html.read_text(encoding="utf-8"))
        # A workspace-relative subdirectory must already exist.
        missing_parent = run_runner(self.ws, "traces/before.jsonl", "traces/after.jsonl", self.out, None, html_out="reports/out.html", runner_temp=self.runner_temp)
        self.assertEqual(missing_parent.returncode, 2)
        self.assertIn("parent directory does not exist", missing_parent.stderr)
        self.assertFalse((self.ws / "reports").exists())

    def test_html_out_rejects_escapes_symlinks_special_files_and_unknown_paths(self):
        outside = self.root / "outside.html"
        (self.ws / "adir").mkdir()
        os.symlink(str(self.runner_temp / "target.html"), self.ws / "link.html")
        cases = [
            ("/etc/consentdiff-evil.html", "workspace-relative path or a path inside the runner temp directory"),
            (str(self.root / "outside.html"), "workspace-relative path or a path inside the runner temp directory"),
            (str(self.runner_temp), "workspace-relative path or a path inside the runner temp directory"),
            (str(self.runner_temp / ".." / "outside.html"), "workspace-relative path or a path inside the runner temp directory"),
            ("../outside.html", "symlink"),
            ("adir", "not a directory or special file"),
            ("link.html", "symlink"),
            (str(self.runner_temp / "fifo-target"), "not a directory or special file"),
        ]
        os.mkfifo(str(self.runner_temp / "fifo-target"))
        for html_out, fragment in cases:
            result = run_runner(self.ws, "traces/before.jsonl", "traces/after.jsonl", self.out, None, html_out=html_out, runner_temp=self.runner_temp)
            self.assertEqual(result.returncode, 2, (html_out, result.stdout, result.stderr))
            self.assertEqual(result.stdout, "")
            self.assertIn("consentdiff-action: error:", result.stderr)
            self.assertIn(fragment, result.stderr, html_out)
            self.assertNotIn("Traceback", result.stderr)
        self.assertFalse(outside.exists())
        self.assertFalse((self.runner_temp / "target.html").exists())
        # html_out naming an input trace (same path, symlink or hardlink) is refused.
        os.symlink(str(self.ws / "traces" / "before.jsonl"), self.ws / "same-link.html")
        os.link(str(self.ws / "traces" / "after.jsonl"), self.ws / "same-hard.html")
        before_bytes = (self.ws / "traces" / "before.jsonl").read_bytes()
        after_bytes = (self.ws / "traces" / "after.jsonl").read_bytes()
        for html_out in ("traces/before.jsonl", "traces/after.jsonl", "same-hard.html"):
            result = run_runner(self.ws, "traces/before.jsonl", "traces/after.jsonl", self.out, None, html_out=html_out, runner_temp=self.runner_temp)
            self.assertEqual(result.returncode, 2, html_out)
            self.assertIn("conflicts with an input trace", result.stderr, html_out)
        # A symlink to an input is refused as a symlink (before the conflict check).
        result = run_runner(self.ws, "traces/before.jsonl", "traces/after.jsonl", self.out, None, html_out="same-link.html", runner_temp=self.runner_temp)
        self.assertEqual(result.returncode, 2)
        self.assertIn("symlink", result.stderr)
        self.assertEqual((self.ws / "traces" / "before.jsonl").read_bytes(), before_bytes)
        self.assertEqual((self.ws / "traces" / "after.jsonl").read_bytes(), after_bytes)

    def test_output_targets_conflict_with_inputs_or_each_other_refused_before_writing(self):
        before_bytes = (self.ws / "traces" / "before.jsonl").read_bytes()
        after_bytes = (self.ws / "traces" / "after.jsonl").read_bytes()
        # GITHUB_OUTPUT pointing at an input trace (same path, symlink or hardlink).
        os.symlink(str(self.ws / "traces" / "after.jsonl"), self.root / "out-link")
        os.link(str(self.ws / "traces" / "before.jsonl"), self.root / "out-hard")
        for out_target in (self.ws / "traces" / "before.jsonl", self.root / "out-link", self.root / "out-hard"):
            result = run_runner(self.ws, "traces/before.jsonl", "traces/after.jsonl", out_target, None, runner_temp=self.runner_temp)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(result.stdout, "")
            self.assertIn("conflicts with", result.stderr)
            self.assertNotIn("Traceback", result.stderr)
        self.assertEqual((self.ws / "traces" / "before.jsonl").read_bytes(), before_bytes)
        self.assertEqual((self.ws / "traces" / "after.jsonl").read_bytes(), after_bytes)
        # GITHUB_STEP_SUMMARY pointing at an input trace.
        result = run_runner(self.ws, "traces/before.jsonl", "traces/after.jsonl", self.out, self.ws / "traces" / "after.jsonl", runner_temp=self.runner_temp)
        self.assertEqual(result.returncode, 2)
        self.assertIn("GITHUB_STEP_SUMMARY conflicts with an input trace", result.stderr)
        self.assertFalse(self.out.exists())
        # GITHUB_OUTPUT and GITHUB_STEP_SUMMARY referring to each other (same path or hardlink).
        shared = self.root / "shared.txt"
        result = run_runner(self.ws, "traces/before.jsonl", "traces/after.jsonl", shared, shared, runner_temp=self.runner_temp)
        self.assertEqual(result.returncode, 2)
        self.assertIn("GITHUB_OUTPUT conflicts with GITHUB_STEP_SUMMARY", result.stderr)
        self.assertFalse(shared.exists())
        # Hardlinked output targets: create the file first, then hardlink it; nothing may be written to either.
        shared.write_text("keep-me\n", encoding="utf-8")
        hard = self.root / "summary-hard.txt"
        os.link(str(shared), str(hard))
        result = run_runner(self.ws, "traces/before.jsonl", "traces/after.jsonl", shared, hard, runner_temp=self.runner_temp)
        self.assertEqual(result.returncode, 2)
        self.assertIn("GITHUB_OUTPUT conflicts with GITHUB_STEP_SUMMARY", result.stderr)
        self.assertEqual(shared.read_text(encoding="utf-8"), "keep-me\n")
        self.assertEqual(hard.read_text(encoding="utf-8"), "keep-me\n")
        # html_out conflicting with GITHUB_STEP_SUMMARY or GITHUB_OUTPUT is refused before anything is written.
        result = run_runner(self.ws, "traces/before.jsonl", "traces/after.jsonl", self.out, self.ws / "report.html", html_out="report.html", runner_temp=self.runner_temp)
        self.assertEqual(result.returncode, 2)
        self.assertIn("html_out conflicts with GITHUB_STEP_SUMMARY", result.stderr)
        self.assertFalse((self.ws / "report.html").exists())
        self.assertFalse(self.out.exists())
        result = run_runner(self.ws, "traces/before.jsonl", "traces/after.jsonl", self.runner_temp / "report.html", self.summary, html_out=str(self.runner_temp / "report.html"), runner_temp=self.runner_temp)
        self.assertEqual(result.returncode, 2)
        self.assertIn("html_out conflicts with GITHUB_OUTPUT", result.stderr)
        self.assertFalse((self.runner_temp / "report.html").exists())
        self.assertFalse(self.summary.exists())

    def test_write_failures_exit_two_without_traceback(self):
        # GITHUB_OUTPUT is a directory: fixed error, exit 2, no traceback.
        out_dir = self.root / "out-dir"
        out_dir.mkdir()
        result = run_runner(self.ws, "traces/before.jsonl", "traces/after.jsonl", out_dir, None, runner_temp=self.runner_temp)
        self.assertEqual(result.returncode, 2)
        self.assertIn("could not write the GITHUB_OUTPUT file", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        # GITHUB_STEP_SUMMARY is a directory: fixed error, exit 2, no traceback.
        sum_dir = self.root / "sum-dir"
        sum_dir.mkdir()
        result = run_runner(self.ws, "traces/before.jsonl", "traces/after.jsonl", self.out, sum_dir, runner_temp=self.runner_temp)
        self.assertEqual(result.returncode, 2)
        self.assertIn("could not write the GITHUB_STEP_SUMMARY file", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        # html_out cannot be written (unwritable directory) -> fixed error, exit 2.
        ro = self.runner_temp / "readonly"
        ro.mkdir()
        os.chmod(str(ro), 0o500)
        self.addCleanup(lambda: os.chmod(str(ro), 0o700))
        if os.geteuid() != 0:
            result = run_runner(self.ws, "traces/before.jsonl", "traces/after.jsonl", self.out, None, html_out=str(ro / "x.html"), runner_temp=self.runner_temp)
            self.assertEqual(result.returncode, 2)
            self.assertIn("could not write the HTML report", result.stderr)
            self.assertNotIn("Traceback", result.stderr)

    def test_write_html_never_deletes_preexisting_temp_named_file(self):
        # A pre-existing file whose name looks like an old PID-based temp path must survive.
        victim = self.ws / (".consentdiff-html-keep.tmp")
        victim.write_text("other user's data", encoding="utf-8")
        result = run_runner(self.ws, "traces/before.jsonl", "traces/after.jsonl", self.out, None, html_out="out.html", runner_temp=self.runner_temp)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(victim.read_text(encoding="utf-8"), "other user's data")
        self.assertTrue((self.ws / "out.html").is_file())
        # No stray temp files are left behind in the workspace.
        leftovers = [p.name for p in self.ws.iterdir() if p.name.startswith(".consentdiff-html-")]
        self.assertEqual(leftovers, [".consentdiff-html-keep.tmp"])

    def test_invalid_inputs_exit_two_with_fixed_friendly_messages(self):
        (self.ws / "bad-json.jsonl").write_text("{not json\n", encoding="utf-8")
        (self.ws / "adir").mkdir()
        os.symlink("traces/before.jsonl", self.ws / "link-in.jsonl")
        os.symlink("../outside.jsonl", self.ws / "link-out.jsonl")
        cases = [
            (("traces/before.jsonl", "traces/missing.jsonl"), "cd_after file was not found"),
            (("../outside.jsonl", "traces/after.jsonl"), "must be a regular file, not a symlink"),
            ((str(self.ws / "traces" / "before.jsonl"), "traces/after.jsonl"), "must be a relative path"),
            (("adir", "traces/after.jsonl"), "must be a regular file"),
            (("link-in.jsonl", "traces/after.jsonl"), "must be a regular file, not a symlink"),
            (("link-out.jsonl", "traces/after.jsonl"), "must be a regular file, not a symlink"),
            (("", "traces/after.jsonl"), "input is empty"),
        ]
        for (before, after), fragment in cases:
            result = run_runner(self.ws, before, after, self.out, self.summary, runner_temp=self.runner_temp)
            self.assertEqual(result.returncode, 2, (before, after, result.stdout, result.stderr))
            self.assertEqual(result.stdout, "")
            self.assertIn("consentdiff-action: error:", result.stderr)
            self.assertIn(fragment, result.stderr)
            self.assertNotIn("Traceback", result.stderr)
        bad = run_runner(self.ws, "bad-json.jsonl", "traces/after.jsonl", self.out, None, runner_temp=self.runner_temp)
        self.assertEqual(bad.returncode, 2)
        self.assertIn("consentdiff-action: error: invalid trace input:", bad.stderr)
        self.assertIn("Run `python3 -m consentdiff diff BEFORE AFTER` locally for the detailed masked report.", bad.stderr)
        self.assertNotIn("Traceback", bad.stderr)
        self.assertNotIn("bad-json", bad.stderr)
        self.assertEqual(parse_outputs(self.out), {"exit-code": "2"})

    def test_schema_error_and_case_id_mismatch_do_not_leak_trace_text(self):
        schema = {
            "id": "SECRET-CASE-ID-987",
            "events": [
                {"type": "approve", "tool": "SECRET-TOOL-NAME", "args": {"SECRET-ARG-KEY": "SECRET-ARG-VALUE"}},
                {"type": "call", "tool": "SECRET-TOOL-NAME", "args": {"SECRET-ARG-KEY": "SECRET-ARG-VALUE"}, "SECRET-EXTRA-FIELD": 1},
            ],
        }
        (self.ws / "schema-bad.jsonl").write_text(json.dumps(schema) + "\n", encoding="utf-8")
        out2 = self.root / "out-schema.txt"
        bad2 = run_runner(self.ws, "schema-bad.jsonl", "traces/after.jsonl", out2, None, runner_temp=self.runner_temp)
        self.assertEqual(bad2.returncode, 2)
        self.assertEqual(bad2.stdout, "")
        for secret in ("SECRET-CASE-ID-987", "SECRET-TOOL-NAME", "SECRET-ARG-KEY", "SECRET-ARG-VALUE", "SECRET-EXTRA-FIELD", "schema-bad"):
            self.assertNotIn(secret, bad2.stderr, secret)
        self.assertIn("invalid trace input", bad2.stderr)
        self.assertEqual(parse_outputs(out2), {"exit-code": "2"})
        (self.ws / "mm-b.jsonl").write_text(json.dumps({"id": "SECRET-ONLY-IN-BEFORE", "events": []}) + "\n", encoding="utf-8")
        (self.ws / "mm-a.jsonl").write_text(json.dumps({"id": "SECRET-ONLY-IN-AFTER", "events": []}) + "\n", encoding="utf-8")
        bad3 = run_runner(self.ws, "mm-b.jsonl", "mm-a.jsonl", None, None, runner_temp=self.runner_temp)
        self.assertEqual(bad3.returncode, 2)
        self.assertIn("do not contain the same case ids", bad3.stderr)
        self.assertNotIn("SECRET-ONLY-IN-BEFORE", bad3.stderr)
        self.assertNotIn("SECRET-ONLY-IN-AFTER", bad3.stderr)

    def test_workspace_env_missing_rejected(self):
        result = subprocess.run(
            [sys.executable, "-I", "-B", str(ACTION_RUNNER)],
            cwd=str(self.ws),
            env=clean_env("/nonexistent-workspace-xyz", "before.jsonl", "after.jsonl"),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("GITHUB_WORKSPACE", result.stderr)

    def test_outputs_match_cli_summary(self):
        cli = subprocess.run(
            [sys.executable, "-m", "consentdiff", "diff", "examples/before.jsonl", "examples/after.jsonl", "--json"],
            cwd=str(REPO_ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
        )
        cli_summary = json.loads(cli.stdout)["summary"]
        result = run_runner(self.ws, "traces/before.jsonl", "traces/after.jsonl", self.out, None, runner_temp=self.runner_temp)
        outputs = parse_outputs(self.out)
        self.assertEqual(result.returncode, 1)
        for key in ("new", "regressed", "persistent", "fixed", "clean", "total", "regressions"):
            self.assertEqual(int(outputs[key]), cli_summary[key], key)


if __name__ == "__main__":
    unittest.main()
