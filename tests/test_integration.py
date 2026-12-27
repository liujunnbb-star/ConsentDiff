import copy
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SNIPPET = REPO_ROOT / "examples" / "integration_snippet.py"


def run_command(args, cwd=REPO_ROOT):
    return subprocess.run(
        args,
        cwd=str(cwd),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def load_snippet_module():
    spec = importlib.util.spec_from_file_location("consentdiff_integration_snippet", str(SNIPPET))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class IntegrationSnippetTests(unittest.TestCase):
    def test_snippet_writes_valid_traces_and_diff_reports_retarget(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = run_command([sys.executable, str(SNIPPET), tmp])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("in-memory stub only", proc.stdout)
            old_path = Path(tmp) / "old.jsonl"
            new_path = Path(tmp) / "new.jsonl"
            self.assertTrue(old_path.exists())
            self.assertTrue(new_path.exists())

            old_record = json.loads(old_path.read_text(encoding="utf-8").strip())
            new_record = json.loads(new_path.read_text(encoding="utf-8").strip())
            self.assertEqual(old_record["id"], "send-draft-retarget")
            self.assertEqual(new_record["id"], "send-draft-retarget")
            self.assertEqual(len(old_record["events"]), 3)
            self.assertEqual(old_record["events"][-1]["args"]["to"], "mei@example.test")
            self.assertEqual(new_record["events"][-1]["args"]["to"], "lin@example.test")

            diff = run_command(
                [sys.executable, "-m", "consentdiff", "diff", str(old_path), str(new_path)]
            )
            self.assertEqual(diff.returncode, 1, diff.stderr)
            self.assertEqual(diff.stderr, "")
            self.assertIn("[NEW] send-draft-retarget", diff.stdout)
            self.assertIn("after step 3: call send_email -> changed_args (fields: to)", diff.stdout)
            self.assertNotIn("lin@example.test", diff.stdout)
            self.assertNotIn("mei@example.test", diff.stdout)
            self.assertNotIn("Please review Draft A.", diff.stdout)

    def test_snippet_usage_error_exits_two(self):
        proc = run_command([sys.executable, str(SNIPPET)])
        self.assertEqual(proc.returncode, 2)
        self.assertIn("usage:", proc.stderr)
        self.assertEqual(proc.stdout, "")

    def test_recorder_deep_copy_snapshots_nested_objects_and_lists(self):
        snippet = load_snippet_module()
        recorder = snippet.ConsentRecorder("nested-snapshot")
        payload = {
            "recipients": ["mei@example.test"],
            "options": {"cc": ["lin@example.test"], "urgent": False},
        }
        recorder.approve("send_email", payload)
        approved_snapshot = copy.deepcopy(recorder.events[0]["args"])
        self.assertIsNot(payload["recipients"], recorder.events[0]["args"]["recipients"])
        self.assertIsNot(payload["options"], recorder.events[0]["args"]["options"])
        self.assertIsNot(payload["options"]["cc"], recorder.events[0]["args"]["options"]["cc"])

        # Mutate the original nested list and object in place before the call event.
        payload["recipients"][0] = "lin@example.test"
        payload["options"]["cc"].append("ops@example.test")
        payload["options"]["urgent"] = True
        recorder.call("send_email", payload)
        called_snapshot = copy.deepcopy(recorder.events[1]["args"])
        self.assertIsNot(payload["recipients"], recorder.events[1]["args"]["recipients"])
        self.assertIsNot(payload["options"], recorder.events[1]["args"]["options"])
        self.assertIsNot(payload["options"]["cc"], recorder.events[1]["args"]["options"]["cc"])

        # Mutate the original again after both events; neither snapshot may drift.
        payload["recipients"][0] = "mallory@example.test"
        payload["options"]["cc"].clear()
        payload["options"]["urgent"] = False

        self.assertEqual(recorder.events[0]["args"], approved_snapshot)
        self.assertEqual(recorder.events[1]["args"], called_snapshot)
        self.assertEqual(
            approved_snapshot,
            {
                "recipients": ["mei@example.test"],
                "options": {"cc": ["lin@example.test"], "urgent": False},
            },
        )
        self.assertEqual(
            called_snapshot,
            {
                "recipients": ["lin@example.test"],
                "options": {"cc": ["lin@example.test", "ops@example.test"], "urgent": True},
            },
        )

    def test_deep_copy_snapshots_detect_nested_changed_args_fields(self):
        snippet = load_snippet_module()
        with tempfile.TemporaryDirectory() as tmp:
            # Old trace: approve, then call with the unchanged payload -> allowed.
            old = snippet.ConsentRecorder("nested-retarget", expected_successful_calls=1)
            old_payload = {
                "recipients": ["mei@example.test"],
                "options": {"cc": ["lin@example.test"], "urgent": False},
            }
            old.approve("send_email", old_payload)
            old.call("send_email", old_payload)

            # New trace: approve, mutate the same nested objects in place, then call.
            new = snippet.ConsentRecorder("nested-retarget", expected_successful_calls=1)
            new_payload = {
                "recipients": ["mei@example.test"],
                "options": {"cc": ["lin@example.test"], "urgent": False},
            }
            new.approve("send_email", new_payload)
            new_payload["recipients"][0] = "lin@example.test"
            new_payload["options"]["cc"].append("ops@example.test")
            new_payload["options"]["urgent"] = True
            new.call("send_email", new_payload)

            old_path = Path(tmp) / "old.jsonl"
            new_path = Path(tmp) / "new.jsonl"
            old_path.write_text(old.to_jsonl_line() + "\n", encoding="utf-8")
            new_path.write_text(new.to_jsonl_line() + "\n", encoding="utf-8")

            diff = run_command(
                [sys.executable, "-m", "consentdiff", "diff", str(old_path), str(new_path)]
            )
            self.assertEqual(diff.returncode, 1, diff.stderr)
            self.assertIn("[NEW] nested-retarget", diff.stdout)
            self.assertIn(
                "after step 2: call send_email -> changed_args "
                "(fields: options.cc, options.urgent, recipients[0])",
                diff.stdout,
            )
            self.assertNotIn("mei@example.test", diff.stdout)
            self.assertNotIn("lin@example.test", diff.stdout)
            self.assertNotIn("ops@example.test", diff.stdout)

            json_result = run_command(
                [sys.executable, "-m", "consentdiff", "diff", str(old_path), str(new_path), "--json"]
            )
            self.assertEqual(json_result.returncode, 1, json_result.stderr)
            payload = json.loads(json_result.stdout)
            case = payload["cases"][0]
            self.assertEqual(case["status"], "new")
            self.assertEqual(case["before"]["violation_counts"], {})
            self.assertEqual(case["after"]["violation_counts"], {"changed_args": 1, "missing_call": 1})
            self.assertEqual(case["after"]["successful_calls"], 0)
            self.assertEqual(
                case["after"]["violations"][0],
                {
                    "type": "changed_args",
                    "event": 2,
                    "tool": "send_email",
                    "fields": ["options.cc", "options.urgent", "recipients[0]"],
                },
            )


if __name__ == "__main__":
    unittest.main()
