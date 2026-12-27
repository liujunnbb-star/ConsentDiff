import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from consentdiff.engine import evaluate_case
from consentdiff.schema import load_trace

HAVE_LANGGRAPH = importlib.util.find_spec("langgraph") is not None
README_FILES = ("README.md", "README.zh-CN.md")


def readme_python_blocks(name):
    text = (REPO_ROOT / name).read_text(encoding="utf-8")
    return re.findall(r"```python\n(.*?)```", text, re.DOTALL)


def clean_env():
    env = os.environ.copy()
    for key in (
        "LANGSMITH_TRACING",
        "LANGCHAIN_TRACING_V2",
        "LANGCHAIN_TRACING",
        "LANGSMITH_API_KEY",
        "LANGCHAIN_API_KEY",
    ):
        env.pop(key, None)
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def run_snippet(code):
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(REPO_ROOT),
        env=clean_env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


class ReadmeSnippetTests(unittest.TestCase):
    def parse_snippet_case(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        lines = [line for line in result.stdout.split("\n") if line.strip()]
        self.assertEqual(len(lines), 1, result.stdout)
        record = json.loads(lines[0])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "snippet.jsonl"
            path.write_text(lines[0] + "\n", encoding="utf-8")
            cases = load_trace(path)
        self.assertEqual(len(cases), 1)
        self.assertEqual(cases[0].expected_successful_calls, 1)
        self.assertEqual(record["id"], cases[0].id)
        return cases[0], evaluate_case(cases[0])

    def assert_langgraph_snippet_is_clean(self, result):
        case, evaluation = self.parse_snippet_case(result)
        self.assertTrue(evaluation.ok, evaluation.violation_counts())
        self.assertEqual(evaluation.successful_calls, 1)
        self.assertEqual([event.type for event in case.events], ["approve", "call"])
        self.assertEqual(case.events[0].args, case.events[1].args)

    def test_standard_library_readme_blocks_run_standalone(self):
        for name in README_FILES:
            blocks = readme_python_blocks(name)
            self.assertEqual(len(blocks), 2, name)
            stdlib_blocks = [block for block in blocks if "StateGraph" not in block]
            self.assertEqual(len(stdlib_blocks), 1, name)
            code = stdlib_blocks[0]
            self.assertIn("def in_memory_stub(", code)
            self.assertIn("from consentdiff.recorder import ConsentRecorder", code)
            with self.subTest(readme=name):
                case, evaluation = self.parse_snippet_case(run_snippet(code))
                # The stdlib README block deliberately shows the broken retarget:
                # approved Lin -> re-approved Mei -> stale call to Lin.
                self.assertEqual([event.type for event in case.events], ["approve", "approve", "call"])
                self.assertEqual(evaluation.violation_counts(), {"changed_args": 1, "missing_call": 1})
                self.assertEqual(evaluation.successful_calls, 0)
                self.assertEqual(evaluation.violations[0].fields, ("to",))

    @unittest.skipUnless(HAVE_LANGGRAPH, "optional LangGraph dependencies not installed")
    def test_langgraph_readme_blocks_run_standalone_with_tracing_off(self):
        for name in README_FILES:
            blocks = readme_python_blocks(name)
            graph_blocks = [block for block in blocks if "StateGraph" in block]
            self.assertEqual(len(graph_blocks), 1, name)
            code = graph_blocks[0]
            for env_name in ("LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2", "LANGCHAIN_TRACING"):
                self.assertIn(env_name, code, name)
                self.assertLess(code.index(env_name), code.index("from langchain_core"), name)
                self.assertLess(code.index(env_name), code.index("from consentdiff.recorder"), name)
            self.assertIn("from consentdiff.recorder import ConsentRecorder", code)
            with self.subTest(readme=name):
                self.assert_langgraph_snippet_is_clean(run_snippet(code))


if __name__ == "__main__":
    unittest.main()
