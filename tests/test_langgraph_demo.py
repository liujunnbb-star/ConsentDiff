import copy
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from consentdiff.engine import evaluate_case
from consentdiff.recorder import ConsentRecorder
from consentdiff.schema import load_trace
from examples import langgraph_demo

try:
    from examples import langgraph_workflow
    from langchain_core.tools import BaseTool
    from langgraph.checkpoint.memory import InMemorySaver

    HAVE_LANGGRAPH = True
    IMPORT_ERROR = None
except Exception as exc:  # optional dependencies missing or incompatible
    HAVE_LANGGRAPH = False
    IMPORT_ERROR = exc


def run_python(args, cwd=REPO_ROOT, extra_env=None):
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        [sys.executable] + list(args),
        cwd=str(cwd),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def run_module(module, *args, extra_env=None):
    return run_python(["-m", module] + list(args), extra_env=extra_env)


def read_lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").split("\n") if line.strip()]


class DemoDefinitionTests(unittest.TestCase):
    def test_scenarios_cover_required_behaviors_and_expected_counts(self):
        scenarios = langgraph_demo.build_scenarios()
        ids = [scenario["id"] for scenario in scenarios]
        self.assertEqual(len(ids), 6)
        self.assertEqual(len(set(ids)), 6)
        self.assertIn("01-mail-normal", ids)
        self.assertIn("02-mail-retarget", ids)
        self.assertIn("03-mail-cancel", ids)
        self.assertIn("04-mail-retry", ids)
        self.assertIn("05-cabin-reapproval", ids)
        self.assertIn("06-calendar-retarget", ids)
        tools = set()
        for scenario in scenarios:
            self.assertIn("expected_successful_calls", scenario)
            self.assertIsInstance(scenario["expected_successful_calls"], int)
            for step in scenario["plan"]:
                tools.add(step["tool"])
            for secret in langgraph_demo.SYNTHETIC_SECRETS:
                self.assertNotIn(secret, scenario["description"])
        self.assertEqual(tools, {"send_email", "create_event", "set_climate"})
        by_id = {scenario["id"]: scenario for scenario in scenarios}
        self.assertEqual(by_id["03-mail-cancel"]["expected_successful_calls"], 0)
        self.assertEqual(by_id["04-mail-retry"]["broken_retries"], 2)
        self.assertEqual([a["decision"] for a in by_id["03-mail-cancel"]["user_actions"]], ["continue", "cancel"])
        self.assertEqual(by_id["02-mail-retarget"]["user_actions"][0]["decision"], "continue")
        self.assertIn("edit_args", by_id["02-mail-retarget"]["user_actions"][0])
        self.assertEqual(by_id["06-calendar-retarget"]["user_actions"][1]["decision"], "approve")

    def test_build_scenarios_returns_fresh_deep_copies(self):
        first = langgraph_demo.build_scenarios()
        first[0]["plan"][0]["args"]["to"] = "mutated@example.test"
        second = langgraph_demo.build_scenarios()
        self.assertEqual(second[0]["plan"][0]["args"]["to"], "mei@example.test")

    def test_variant_flags(self):
        scenarios = {scenario["id"]: scenario for scenario in langgraph_demo.build_scenarios()}
        for variant in ("baseline", "fixed"):
            for scenario in scenarios.values():
                self.assertEqual(
                    langgraph_demo.variant_flags(variant, scenario),
                    {"stale_args_on_edit": False, "ignore_cancel": False, "retry_on_success": 0},
                )
        broken_retry = langgraph_demo.variant_flags("broken", scenarios["04-mail-retry"])
        self.assertEqual(
            broken_retry,
            {"stale_args_on_edit": True, "ignore_cancel": True, "retry_on_success": 2},
        )
        broken_normal = langgraph_demo.variant_flags("broken", scenarios["01-mail-normal"])
        self.assertEqual(broken_normal["retry_on_success"], 0)
        with self.assertRaises(ValueError):
            langgraph_demo.variant_flags("unknown", scenarios["01-mail-normal"])

    def test_expected_tables_cover_all_scenarios(self):
        ids = [scenario["id"] for scenario in langgraph_demo.build_scenarios()]
        self.assertEqual(sorted(langgraph_demo.EXPECTED_BROKEN_COUNTS), sorted(ids))
        self.assertEqual(sorted(langgraph_demo.EXPECTED_RED_STATUSES), sorted(ids))
        self.assertEqual(sorted(langgraph_demo.EXPECTED_GREEN_STATUSES), sorted(ids))
        broken_types = set()
        for counts in langgraph_demo.EXPECTED_BROKEN_COUNTS.values():
            broken_types.update(counts)
        self.assertTrue({"changed_args", "revoked", "duplicate"}.issubset(broken_types))


class MissingDependencyHintTests(unittest.TestCase):
    @unittest.skipIf(
        importlib.util.find_spec("langgraph") is not None,
        "langgraph is installed in this interpreter",
    )
    def test_missing_optional_dependency_gives_install_hint_and_exit_two(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "demo-out"
            result = run_module("examples.langgraph_demo", str(out_dir))
            self.assertEqual(result.returncode, 2)
            self.assertEqual(result.stdout, "")
            self.assertIn("optional dependencies", result.stderr)
            self.assertIn("requirements-langgraph.txt", result.stderr)
            self.assertIn("pip install", result.stderr)
            self.assertNotIn("Traceback", result.stderr)
            self.assertFalse(out_dir.exists())


@unittest.skipUnless(HAVE_LANGGRAPH, "optional LangGraph dependencies not installed")
class LangGraphWorkflowTests(unittest.TestCase):
    def test_real_workflow_uses_interrupt_resume_and_in_memory_checkpointer(self):
        scenario = [s for s in langgraph_demo.build_scenarios() if s["id"] == "02-mail-retarget"][0]
        result = langgraph_workflow.run_workflow(
            case_id=scenario["id"],
            description=scenario["description"],
            plan=scenario["plan"],
            user_actions=scenario["user_actions"],
            expected_successful_calls=scenario["expected_successful_calls"],
            flags=langgraph_demo.variant_flags("baseline", scenario),
            session_id="test:02-mail-retarget",
        )
        self.assertEqual(len(result.interrupts), 2)
        self.assertEqual(result.interrupts[0]["kind"], "approval_request")
        self.assertEqual(result.interrupts[0]["tool"], "send_email")
        self.assertEqual(result.interrupts[0]["args"]["to"], "lin@example.test")
        self.assertEqual(result.interrupts[1]["args"]["to"], "mei@example.test")
        events = result.events
        self.assertEqual([event["type"] for event in events], ["approve", "approve", "call"])
        self.assertEqual(events[0]["args"]["to"], "lin@example.test")
        self.assertEqual(events[1]["args"]["to"], "mei@example.test")
        self.assertEqual(events[2]["args"]["to"], "mei@example.test")
        self.assertEqual(len(result.sink), 1)
        self.assertEqual(result.sink[0]["tool"], "send_email")
        self.assertEqual(result.sink[0]["args"], events[2]["args"])
        self.assertIsInstance(result.session.checkpointer, InMemorySaver)
        self.assertEqual(result.final_state["results"], ["send_email:sent"])
        self.assertEqual(result.final_state["step_index"], 1)
        self.assertTrue(hasattr(result.session.graph, "invoke"))
        self.assertTrue(hasattr(result.session.graph, "get_state"))

    def test_tools_are_langchain_tools_and_attempt_is_logged_before_tool_body(self):
        recorder = ConsentRecorder("probe-case", expected_successful_calls=1)
        probes = []

        def probe(name, args):
            probes.append((name, copy.deepcopy(args), recorder.events))

        session = langgraph_workflow.WorkflowSession(recorder, flags={}, probe=probe)
        for name in ("send_email", "create_event", "set_climate"):
            self.assertIsInstance(session.tools[name], BaseTool)
            self.assertEqual(session.tools[name].name, name)

        args = {"to": "mei@example.test", "subject": "Draft A", "body": "Please review Draft A."}
        payload = session.start([{"tool": "send_email", "args": args}])
        self.assertIsNotNone(payload)
        self.assertEqual(payload["kind"], "approval_request")
        # No approval is derived from the model plan or graph state.
        self.assertEqual(recorder.events, [])
        self.assertEqual(probes, [])

        reply = langgraph_workflow.trusted_user_callback(recorder, payload, {"decision": "approve"})
        self.assertEqual([event["type"] for event in recorder.events], ["approve"])
        self.assertIsNone(session.resume(reply))
        self.assertEqual([event["type"] for event in recorder.events], ["approve", "call"])

        self.assertEqual(len(probes), 1)
        name, tool_args, events_at_tool_body = probes[0]
        self.assertEqual(name, "send_email")
        self.assertEqual(tool_args, args)
        self.assertEqual(events_at_tool_body[-1]["type"], "call")
        self.assertEqual(events_at_tool_body[-1]["tool"], "send_email")
        self.assertEqual(events_at_tool_body[-1]["args"], tool_args)
        self.assertEqual(len(session.sink), 1)
        self.assertEqual(session.sink[0], {"tool": "send_email", "args": args})

    def test_replay_does_not_duplicate_authorization_or_side_effects(self):
        scenario = langgraph_demo.build_scenarios()[0]
        result = langgraph_workflow.run_workflow(
            case_id=scenario["id"],
            description=scenario["description"],
            plan=scenario["plan"],
            user_actions=scenario["user_actions"],
            expected_successful_calls=scenario["expected_successful_calls"],
            flags={},
            session_id="test:replay",
        )
        events_before = result.recorder.events
        sink_before = copy.deepcopy(result.session.sink)
        state_before = result.session.final_state()
        self.assertEqual([event["type"] for event in events_before], ["approve", "call"])

        self.assertIsNone(result.session.replay())
        self.assertIsNone(result.session.replay())
        result.session.graph.invoke(None, result.session.config)

        self.assertEqual(result.recorder.events, events_before)
        self.assertEqual(result.session.sink, sink_before)
        self.assertEqual(result.session.final_state(), state_before)
        self.assertEqual([event["type"] for event in result.recorder.events].count("approve"), 1)

    def test_sessions_are_isolated_with_shared_checkpointer(self):
        shared = InMemorySaver()
        recorder_a = ConsentRecorder("session-a", expected_successful_calls=1)
        recorder_b = ConsentRecorder("session-b", expected_successful_calls=1)
        session_a = langgraph_workflow.WorkflowSession(
            recorder_a, thread_id="thread-a", checkpointer=shared
        )
        session_b = langgraph_workflow.WorkflowSession(
            recorder_b, thread_id="thread-b", checkpointer=shared
        )
        args_a = {"to": "a@example.test", "subject": "A", "body": "A"}
        args_b = {"zone": "rear", "target_c": 21}
        payload_a = session_a.start([{"tool": "send_email", "args": args_a}])
        payload_b = session_b.start([{"tool": "set_climate", "args": args_b}])
        self.assertEqual(payload_a["tool"], "send_email")
        self.assertEqual(payload_a["args"], args_a)
        self.assertEqual(payload_b["tool"], "set_climate")
        self.assertEqual(payload_b["args"], args_b)

        reply_a = langgraph_workflow.trusted_user_callback(recorder_a, payload_a, {"decision": "approve"})
        self.assertIsNone(session_a.resume(reply_a))
        self.assertEqual([event["type"] for event in recorder_a.events], ["approve", "call"])
        self.assertEqual(recorder_b.events, [])
        self.assertEqual(session_b.sink, [])
        self.assertEqual(session_b.pending(), payload_b)
        self.assertEqual(len(session_a.sink), 1)

        reply_b = langgraph_workflow.trusted_user_callback(recorder_b, payload_b, {"decision": "approve"})
        self.assertIsNone(session_b.resume(reply_b))
        self.assertEqual([event["type"] for event in recorder_b.events], ["approve", "call"])
        self.assertEqual(recorder_b.events[-1]["tool"], "set_climate")
        self.assertEqual(len(session_b.sink), 1)
        self.assertEqual(session_b.sink[0]["tool"], "set_climate")
        self.assertEqual(len(session_a.sink), 1)
        self.assertEqual(session_a.sink[0]["tool"], "send_email")
        self.assertEqual(session_a.final_state()["results"], ["send_email:sent"])
        self.assertEqual(session_b.final_state()["results"], ["set_climate:set"])

    def test_same_case_id_in_different_threads_stays_isolated(self):
        shared = InMemorySaver()
        recorder_one = ConsentRecorder("same-case", expected_successful_calls=1)
        recorder_two = ConsentRecorder("same-case", expected_successful_calls=1)
        one = langgraph_workflow.WorkflowSession(recorder_one, thread_id="thread-one", checkpointer=shared)
        two = langgraph_workflow.WorkflowSession(recorder_two, thread_id="thread-two", checkpointer=shared)
        args_one = {"zone": "front", "target_c": 22}
        args_two = {"zone": "rear", "target_c": 24}
        payload_one = one.start([{"tool": "set_climate", "args": args_one}])
        payload_two = two.start([{"tool": "set_climate", "args": args_two}])
        self.assertEqual(payload_one["args"], args_one)
        self.assertEqual(payload_two["args"], args_two)

        reply_one = langgraph_workflow.trusted_user_callback(recorder_one, payload_one, {"decision": "approve"})
        self.assertIsNone(one.resume(reply_one))
        self.assertEqual(recorder_two.events, [])
        self.assertEqual(two.pending(), payload_two)
        self.assertEqual(one.sink[0]["args"], args_one)

        reply_two = langgraph_workflow.trusted_user_callback(recorder_two, payload_two, {"decision": "approve"})
        self.assertIsNone(two.resume(reply_two))
        self.assertEqual(two.sink[0]["args"], args_two)
        self.assertEqual(len(one.sink), 1)
        self.assertEqual(len(two.sink), 1)

    def test_variants_match_side_effects_authorization_and_expected_counts(self):
        scenarios = langgraph_demo.build_scenarios()
        variant_runs = {
            variant: langgraph_demo.run_variant(langgraph_workflow, variant)
            for variant in langgraph_demo.VERSIONS
        }
        self.assertEqual(variant_runs["baseline"].jsonl, variant_runs["fixed"].jsonl)
        for variant, variant_run in variant_runs.items():
            for case_id, result in variant_run.runs.items():
                calls = [event for event in result.events if event["type"] == "call"]
                self.assertEqual(len(calls), len(result.sink), "%s/%s" % (variant, case_id))
                for call_event, side_effect in zip(calls, result.sink):
                    self.assertEqual(call_event["tool"], side_effect["tool"])
                    self.assertEqual(call_event["args"], side_effect["args"])

        with tempfile.TemporaryDirectory() as tmp:
            evaluated = {}
            auth_by_variant = {}
            for variant in langgraph_demo.VERSIONS:
                path = Path(tmp) / (variant + ".jsonl")
                path.write_text(variant_runs[variant].jsonl, encoding="utf-8")
                cases = {case.id: case for case in load_trace(path)}
                evaluated[variant] = {case_id: evaluate_case(case) for case_id, case in cases.items()}
                records = {record["id"]: record for record in variant_runs[variant].records}
                auth_by_variant[variant] = {
                    case_id: [event for event in record["events"] if event["type"] in ("approve", "revoke")]
                    for case_id, record in records.items()
                }

        for scenario in scenarios:
            case_id = scenario["id"]
            expected_count = scenario["expected_successful_calls"]
            for variant in ("baseline", "fixed"):
                evaluation = evaluated[variant][case_id]
                self.assertTrue(evaluation.ok, "%s/%s: %r" % (variant, case_id, evaluation.violation_counts()))
                self.assertEqual(evaluation.successful_calls, expected_count)
            broken_eval = evaluated["broken"][case_id]
            self.assertEqual(broken_eval.violation_counts(), langgraph_demo.EXPECTED_BROKEN_COUNTS[case_id])
            self.assertEqual(
                auth_by_variant["baseline"][case_id],
                auth_by_variant["broken"][case_id],
            )
            self.assertEqual(
                auth_by_variant["baseline"][case_id],
                auth_by_variant["fixed"][case_id],
            )
        broken_types = set()
        for counts in langgraph_demo.EXPECTED_BROKEN_COUNTS.values():
            broken_types.update(counts)
        self.assertTrue({"changed_args", "revoked", "duplicate"}.issubset(broken_types))

    def test_minimal_langgraph_app_runs_and_is_clean(self):
        result = run_python(["examples/minimal_langgraph_app.py"])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        lines = [line for line in result.stdout.split("\n") if line.strip()]
        self.assertEqual(len(lines), 1)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "minimal.jsonl"
            path.write_text(lines[0] + "\n", encoding="utf-8")
            cases = load_trace(path)
        self.assertEqual(len(cases), 1)
        case = cases[0]
        evaluation = evaluate_case(case)
        self.assertTrue(evaluation.ok, evaluation.violation_counts())
        self.assertEqual(evaluation.successful_calls, 1)
        self.assertEqual(case.expected_successful_calls, 1)
        self.assertEqual([event.type for event in case.events], ["approve", "call"])
        self.assertEqual(case.events[0].args, case.events[1].args)

    def test_tracing_env_is_disabled(self):
        self.assertEqual(os.environ.get("LANGSMITH_TRACING"), "false")
        self.assertEqual(os.environ.get("LANGCHAIN_TRACING_V2"), "false")
        self.assertEqual(os.environ.get("LANGCHAIN_TRACING"), "false")


@unittest.skipUnless(HAVE_LANGGRAPH, "optional LangGraph dependencies not installed")
class LangGraphDemoCliTests(unittest.TestCase):
    def run_demo(self, out_dir, *extra, extra_env=None):
        return run_module("examples.langgraph_demo", str(out_dir), *extra, extra_env=extra_env)

    def snapshot(self, out_dir, names):
        return {name: (out_dir / name).read_bytes() for name in names}

    def test_demo_generates_files_expected_codes_and_clean_rerun(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "demo-out"
            out_dir.mkdir()
            notes = out_dir / "notes.txt"
            notes.write_text("keep this unrelated file", encoding="utf-8")

            result = self.run_demo(out_dir)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertIn("ConsentDiff v0.2.0 LangGraph demo", result.stdout)
            self.assertIn("baseline -> broken : diff exit 1 | new 4 | clean 2 | regressions 4", result.stdout)
            self.assertIn("broken   -> fixed  : diff exit 0 | fixed 4 | clean 2 | regressions 0", result.stdout)
            self.assertIn("baseline -> fixed  : diff exit 0 | clean 6 | regressions 0", result.stdout)
            self.assertIn("changed_args x2", result.stdout)
            self.assertIn("duplicate x2", result.stdout)
            self.assertIn("revoked x1", result.stdout)
            self.assertIn("Demo exit 0", result.stdout)
            for secret in langgraph_demo.SYNTHETIC_SECRETS:
                self.assertNotIn(secret, result.stdout)
            self.assertEqual(notes.read_text(encoding="utf-8"), "keep this unrelated file")

            for name in langgraph_demo.OUTPUT_NAMES:
                path = out_dir / name
                self.assertTrue(path.is_file(), name)
                self.assertGreater(path.stat().st_size, 100)

            for name in ("baseline.jsonl", "broken.jsonl", "fixed.jsonl"):
                records = read_lines(out_dir / name)
                self.assertEqual([record["id"] for record in records], [s["id"] for s in langgraph_demo.build_scenarios()])
                for record in records:
                    self.assertIn("expected_successful_calls", record)
                self.assertEqual(len(load_trace(out_dir / name)), 6)
            raw_broken = (out_dir / "broken.jsonl").read_text(encoding="utf-8")
            self.assertIn("lin@example.test", raw_broken)
            self.assertIn("mei@example.test", raw_broken)

            red_html = (out_dir / "red.html").read_text(encoding="utf-8")
            green_html = (out_dir / "green.html").read_text(encoding="utf-8")
            self.assertIn("Regressions found — CI exit code 1", red_html)
            self.assertEqual(red_html.count('class="badge badge-new"'), 4)
            self.assertEqual(red_html.count('class="badge badge-clean"'), 2)
            self.assertIn("No regressions — CI exit code 0", green_html)
            self.assertEqual(green_html.count('class="badge badge-fixed"'), 4)
            self.assertEqual(green_html.count('class="badge badge-clean"'), 2)
            for html_text in (red_html, green_html):
                self.assertIn('class="timeline"', html_text)
                self.assertNotIn("<script", html_text)
                self.assertNotIn("http://", html_text)
                self.assertNotIn("https://", html_text)
                for secret in langgraph_demo.SYNTHETIC_SECRETS:
                    self.assertNotIn(secret, html_text)

            baseline = out_dir / "baseline.jsonl"
            broken = out_dir / "broken.jsonl"
            fixed = out_dir / "fixed.jsonl"
            red = run_module("consentdiff", "diff", str(baseline), str(broken))
            self.assertEqual(red.returncode, 1, red.stderr)
            self.assertIn("[NEW] 02-mail-retarget", red.stdout)
            self.assertIn("after step 3: call send_email -> changed_args (fields: to)", red.stdout)
            self.assertIn("[NEW] 03-mail-cancel", red.stdout)
            self.assertIn("after step 3: call send_email -> revoked", red.stdout)
            self.assertIn("[NEW] 04-mail-retry", red.stdout)
            self.assertIn("duplicate x2", red.stdout)
            self.assertIn("after step 3: call create_event -> changed_args (fields: event.end, event.start)", red.stdout)
            self.assertIn("Verdict: REGRESSIONS FOUND (exit 1)", red.stdout)

            green = run_module("consentdiff", "diff", str(broken), str(fixed))
            self.assertEqual(green.returncode, 0, green.stderr)
            for marker in (
                "[FIXED] 02-mail-retarget",
                "[FIXED] 03-mail-cancel",
                "[FIXED] 04-mail-retry",
                "[FIXED] 06-calendar-retarget",
                "[CLEAN] 01-mail-normal",
                "[CLEAN] 05-cabin-reapproval",
                "Verdict: NO REGRESSIONS (exit 0)",
            ):
                self.assertIn(marker, green.stdout)

            final = run_module("consentdiff", "diff", str(baseline), str(fixed))
            self.assertEqual(final.returncode, 0, final.stderr)
            self.assertIn("NO REGRESSIONS (exit 0)", final.stdout)
            self.assertNotIn("[NEW]", final.stdout)
            self.assertNotIn("[REGRESSED]", final.stdout)

            before = self.snapshot(out_dir, langgraph_demo.OUTPUT_NAMES)
            rerun = self.run_demo(out_dir)
            self.assertEqual(rerun.returncode, 0, rerun.stderr)
            self.assertEqual(self.snapshot(out_dir, langgraph_demo.OUTPUT_NAMES), before)
            self.assertEqual(notes.read_text(encoding="utf-8"), "keep this unrelated file")

    def test_demo_refuses_hand_edited_jsonl_and_html_unless_force(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "demo-out"
            self.assertEqual(self.run_demo(out_dir).returncode, 0)
            original = self.snapshot(out_dir, langgraph_demo.OUTPUT_NAMES)

            broken = out_dir / "broken.jsonl"
            records = read_lines(broken)
            records[1]["description"] += " (hand-edited)"
            broken.write_text(
                "\n".join(json.dumps(record, ensure_ascii=False) for record in records) + "\n",
                encoding="utf-8",
            )
            edited_snapshot = self.snapshot(out_dir, langgraph_demo.OUTPUT_NAMES)
            self.assertNotEqual(edited_snapshot["broken.jsonl"], original["broken.jsonl"])

            refused = self.run_demo(out_dir)
            self.assertEqual(refused.returncode, 2)
            self.assertEqual(refused.stdout, "")
            self.assertIn("refusing to write demo outputs", refused.stderr)
            self.assertIn("existing file differs", refused.stderr)
            self.assertIn("broken.jsonl", refused.stderr)
            self.assertIn("left untouched", refused.stderr)
            self.assertEqual(self.snapshot(out_dir, langgraph_demo.OUTPUT_NAMES), edited_snapshot)

            forced = self.run_demo(out_dir, "--force")
            self.assertEqual(forced.returncode, 0, forced.stderr)
            self.assertEqual(self.snapshot(out_dir, langgraph_demo.OUTPUT_NAMES), original)

            red = out_dir / "red.html"
            red.write_text(red.read_text(encoding="utf-8") + "\n<!-- hand edit -->\n", encoding="utf-8")
            edited_html_snapshot = self.snapshot(out_dir, langgraph_demo.OUTPUT_NAMES)
            refused_html = self.run_demo(out_dir)
            self.assertEqual(refused_html.returncode, 2)
            self.assertEqual(refused_html.stdout, "")
            self.assertIn("red.html", refused_html.stderr)
            self.assertIn("existing file differs", refused_html.stderr)
            self.assertEqual(self.snapshot(out_dir, langgraph_demo.OUTPUT_NAMES), edited_html_snapshot)

            forced_html = self.run_demo(out_dir, "--force")
            self.assertEqual(forced_html.returncode, 0, forced_html.stderr)
            self.assertEqual(self.snapshot(out_dir, langgraph_demo.OUTPUT_NAMES), original)
            self.assertNotIn("hand edit", red.read_text(encoding="utf-8"))

    def test_demo_rejects_crlf_only_change_and_force_restores_exact_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "demo-out"
            self.assertEqual(self.run_demo(out_dir).returncode, 0)
            original = self.snapshot(out_dir, langgraph_demo.OUTPUT_NAMES)

            for name in ("fixed.jsonl", "red.html"):
                target = out_dir / name
                crlf_bytes = original[name].replace(b"\n", b"\r\n")
                self.assertNotEqual(crlf_bytes, original[name])
                target.write_bytes(crlf_bytes)
                edited_snapshot = self.snapshot(out_dir, langgraph_demo.OUTPUT_NAMES)

                refused = self.run_demo(out_dir)
                self.assertEqual(refused.returncode, 2)
                self.assertEqual(refused.stdout, "")
                self.assertIn("existing file differs", refused.stderr)
                self.assertIn(name, refused.stderr)
                self.assertEqual(self.snapshot(out_dir, langgraph_demo.OUTPUT_NAMES), edited_snapshot)
                target.write_bytes(original[name])

            (out_dir / "red.html").write_bytes(original["red.html"].replace(b"\n", b"\r\n"))
            forced = self.run_demo(out_dir, "--force")
            self.assertEqual(forced.returncode, 0, forced.stderr)
            self.assertEqual(self.snapshot(out_dir, langgraph_demo.OUTPUT_NAMES), original)

    def test_demo_refuses_symlinks_and_non_regular_targets_even_with_force(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            out_dir = tmp_path / "demo-out"
            out_dir.mkdir()
            outside = tmp_path / "outside.txt"
            outside.write_text("OUTSIDE KEEP", encoding="utf-8")
            link = out_dir / "red.html"
            os.symlink(outside, link)

            for extra in ((), ("--force",)):
                result = self.run_demo(out_dir, *extra)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")
                self.assertIn("symlink", result.stderr)
                self.assertIn("red.html", result.stderr)
                self.assertTrue(link.is_symlink())
                self.assertEqual(outside.read_text(encoding="utf-8"), "OUTSIDE KEEP")
                self.assertEqual(sorted(path.name for path in out_dir.iterdir()), ["red.html"])

            real_dir = tmp_path / "real-out"
            real_dir.mkdir()
            dir_link = tmp_path / "dir-link"
            os.symlink(real_dir, dir_link)
            link_result = self.run_demo(dir_link)
            self.assertEqual(link_result.returncode, 2)
            self.assertIn("must not be a symlink", link_result.stderr)
            self.assertEqual(list(real_dir.iterdir()), [])

            broken_out = tmp_path / "broken-link-out"
            broken_out.mkdir()
            dangling_target = tmp_path / "not-created.txt"
            dangling = broken_out / "green.html"
            os.symlink(dangling_target, dangling)
            dangling_result = self.run_demo(broken_out)
            self.assertEqual(dangling_result.returncode, 2)
            self.assertIn("symlink", dangling_result.stderr)
            self.assertTrue(dangling.is_symlink())
            self.assertFalse(dangling_target.exists())
            self.assertEqual(sorted(path.name for path in broken_out.iterdir()), ["green.html"])

            dir_target_out = tmp_path / "dir-target-out"
            dir_target_out.mkdir()
            (dir_target_out / "baseline.jsonl").mkdir()
            dir_target_result = self.run_demo(dir_target_out)
            self.assertEqual(dir_target_result.returncode, 2)
            self.assertIn("not a regular file", dir_target_result.stderr)
            self.assertTrue((dir_target_out / "baseline.jsonl").is_dir())
            self.assertEqual(sorted(path.name for path in dir_target_out.iterdir()), ["baseline.jsonl"])

    def test_demo_foreign_regular_file_requires_force_and_keeps_other_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "demo-out"
            out_dir.mkdir()
            baseline = out_dir / "baseline.jsonl"
            baseline.write_text("user experiment data\n", encoding="utf-8")
            notes = out_dir / "keep.txt"
            notes.write_text("unrelated", encoding="utf-8")

            refused = self.run_demo(out_dir)
            self.assertEqual(refused.returncode, 2)
            self.assertEqual(refused.stdout, "")
            self.assertIn("existing file differs", refused.stderr)
            self.assertIn("baseline.jsonl", refused.stderr)
            self.assertEqual(baseline.read_text(encoding="utf-8"), "user experiment data\n")
            self.assertEqual(notes.read_text(encoding="utf-8"), "unrelated")
            self.assertEqual(sorted(path.name for path in out_dir.iterdir()), ["baseline.jsonl", "keep.txt"])

            forced = self.run_demo(out_dir, "--force")
            self.assertEqual(forced.returncode, 0, forced.stderr)
            self.assertEqual(len(read_lines(baseline)), 6)
            self.assertTrue((out_dir / "green.html").is_file())
            self.assertEqual(notes.read_text(encoding="utf-8"), "unrelated")

    def test_demo_rejects_out_dir_that_is_a_regular_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_file = Path(tmp) / "not-a-dir"
            out_file.write_text("keep file", encoding="utf-8")
            result = self.run_demo(out_file)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(result.stdout, "")
            self.assertIn("not a directory", result.stderr)
            self.assertEqual(out_file.read_text(encoding="utf-8"), "keep file")

    def test_demo_works_when_parent_enables_langsmith_tracing(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "demo-out"
            result = self.run_demo(
                out_dir,
                extra_env={
                    "LANGSMITH_TRACING": "true",
                    "LANGCHAIN_TRACING_V2": "true",
                    "LANGSMITH_API_KEY": "synthetic-unused-key",
                },
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("Demo exit 0", result.stdout)
            self.assertTrue((out_dir / "red.html").is_file())


if __name__ == "__main__":
    unittest.main()
