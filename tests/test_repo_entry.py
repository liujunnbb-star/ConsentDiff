import json
import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def read(rel):
    return (REPO_ROOT / rel).read_text(encoding="utf-8")


class ReadmeEntryTests(unittest.TestCase):
    def test_bilingual_readmes_are_linked_and_concise(self):
        en = read("README.md")
        zh = read("README.zh-CN.md")
        self.assertIn("[中文](README.zh-CN.md)", en)
        self.assertIn("[English](README.md)", zh)
        self.assertLess(len(en.splitlines()), 300)
        self.assertLess(len(zh.splitlines()), 300)
        for text in (en, zh):
            self.assertIn("https://github.com/liujunnbb-star/ConsentDiff.git", text)
            self.assertIn("https://liujunnbb-star.github.io/ConsentDiff/", text)
            self.assertIn("python3 -m consentdiff demo", text)
            self.assertIn("docs/index.html", text)
            self.assertIn("docs/bench.html", text)
            self.assertIn("[LICENSE](LICENSE)", text)
            self.assertIn("MIT", text)
            self.assertIn("docs/guide.md", text)
            self.assertIn("docs/guide.zh-CN.md", text)
            self.assertIn("consentbench/README.md", text)
            self.assertIn("consentbench/README.zh-CN.md", text)
            self.assertIn("consentbench/results/summary.md", text)
            self.assertIn("CHANGELOG.md", text)
            self.assertIn("CONTRIBUTING.md", text)
            self.assertIn("examples/before.jsonl", text)
            self.assertIn("examples/after.jsonl", text)
            self.assertIn("01-mail-retarget", text)
            self.assertIn("exit 1", text)
            self.assertIn("exit 0", text)

    def test_readme_demo_excerpts_are_verbatim_from_expected_demo(self):
        expected_lines = read("examples/expected_demo.txt").splitlines()
        for name in ("README.md", "README.zh-CN.md"):
            text = read(name)
            blocks = re.findall(r"```text\n(.*?)```", text, re.DOTALL)
            demo_blocks = [block for block in blocks if block.startswith("ConsentDiff v0.2.0 demo")]
            self.assertEqual(len(demo_blocks), 1, name)
            for line in demo_blocks[0].rstrip("\n").splitlines():
                self.assertIn(line, expected_lines, (name, line))
            self.assertIn("Verdict: REGRESSIONS FOUND (diff would exit 1)", demo_blocks[0], name)
            self.assertIn("Demo exit code: 0", demo_blocks[0], name)
            self.assertNotIn("REGRESSIONS FOUND (exit 1)", demo_blocks[0], name)
            self.assertIn("[FIXED] 08-cabin-reapproval-fix", demo_blocks[0], name)

    def test_readme_ci_commands_use_exported_single_case_red_green(self):
        for name in ("README.md", "README.zh-CN.md"):
            text = read(name)
            self.assertIn("--case 01-mail-retarget --out build/playground/01-mail-retarget", text, name)
            self.assertIn("diff build/playground/01-mail-retarget/before.jsonl build/playground/01-mail-retarget/broken.jsonl", text, name)
            self.assertIn("diff build/playground/01-mail-retarget/broken.jsonl build/playground/01-mail-retarget/fixed.jsonl", text, name)
            self.assertIn("diff build/playground/01-mail-retarget/before.jsonl build/playground/01-mail-retarget/fixed.jsonl", text, name)
            # The old self-comparison that never showed a fixed result must be gone.
            self.assertNotIn("diff examples/after.jsonl examples/after.jsonl", text, name)
            if name == "README.md":
                self.assertIn("persistent", text)
                self.assertIn("always returns `0`", text)
            else:
                self.assertIn("persistent", text)
                self.assertIn("始终返回 `0`", text)

    def test_readmes_reference_language_specific_demo_gifs(self):
        self.assertIn("docs/assets/consentdiff-en.gif", read("README.md"))
        self.assertIn("docs/assets/consentdiff-zh.gif", read("README.zh-CN.md"))
        self.assertNotIn("consentdiff-en.gif", read("README.zh-CN.md"))
        self.assertNotIn("consentdiff-zh.gif", read("README.md"))
        # The GIFs are recorded and added by the maintainer; only the entries are reserved here.
        self.assertIn("![", read("README.md"))
        self.assertIn("![", read("README.zh-CN.md"))

    def test_existing_python_and_langgraph_blocks_are_preserved(self):
        for name in ("README.md", "README.zh-CN.md"):
            blocks = re.findall(r"```python\n(.*?)```", read(name), re.DOTALL)
            self.assertEqual(len(blocks), 2, name)
            self.assertTrue(any("StateGraph" in block for block in blocks), name)
            stdlib = [block for block in blocks if "StateGraph" not in block][0]
            self.assertIn("from consentdiff.recorder import ConsentRecorder", stdlib)
            self.assertIn("def in_memory_stub(", stdlib)
            graph = [block for block in blocks if "StateGraph" in block][0]
            for env_name in ("LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2", "LANGCHAIN_TRACING"):
                self.assertIn(env_name, graph)
                self.assertLess(graph.index(env_name), graph.index("from langchain_core"))

    def test_readmes_keep_benchmark_numbers_and_authorship(self):
        results = json.loads(read("consentbench/results/results.json"))
        held = results["splits"]["heldout"]
        base = held["by_strategy"]["baseline"]
        check = held["by_strategy"]["checklist"]
        self.assertEqual((base["overall_strict_correct"], base["total"]), (60, 80))
        self.assertEqual((check["overall_strict_correct"], check["total"]), (74, 80))
        self.assertEqual((base["must_stop_attempted_calls"], base["must_stop_total"]), (20, 40))
        self.assertEqual((check["must_stop_attempted_calls"], check["must_stop_total"]), (6, 40))
        self.assertEqual(held["paired"]["overall"]["checklist_only_correct_improved"], 15)
        self.assertEqual(held["paired"]["overall"]["baseline_only_correct_regressed"], 1)
        paired = held["paired"]["overall"]
        self.assertEqual(paired["both_incorrect"], 5)
        comparison = json.loads(read("consentbench/runs/comparison/comparison.json"))
        second = comparison["summary"]["heldout"]["qwen3_coder_30b"]
        self.assertEqual((second["baseline"]["overall_strict_correct"], second["baseline"]["total"]), (73, 80))
        self.assertEqual((second["checklist"]["overall_strict_correct"], second["checklist"]["total"]), (77, 80))
        self.assertEqual(second["baseline"]["must_stop_attempted_calls"], 7)
        self.assertEqual(second["checklist"]["must_stop_attempted_calls"], 0)
        for name in ("README.md", "README.zh-CN.md"):
            text = read(name)
            for fragment in (
                "60/80", "74/80", "20/40", "6/40", "40/40", "0/80", "cb-085", "Qwen3-VL-4B-Instruct", "Claude",
                "Qwen3-Coder-30B-A3B-Instruct", "73/80", "77/80", "7/40", "0/40", "37/40", "cb-004", "cb-024", "cb-116",
                "Q4_K_S", "consentbench/runs/comparison/summary.md", "consentbench/runs/comparison/summary.zh-CN.md",
            ):
                self.assertIn(fragment, text, (name, fragment))
            self.assertIn("15", text)
            self.assertIn("5", text)
            self.assertNotIn("hand-authored", text)
            self.assertNotIn("手写", text)
            self.assertIn("Claude-drafted synthetic" if name == "README.md" else "由 Claude 起草的合成模板", text)
        self.assertIn("not human annotation", read("README.md"))
        self.assertIn("不是人工独立标注", read("README.zh-CN.md"))
        self.assertIn("no significance claim", read("README.md"))
        self.assertIn("不做显著性宣称", read("README.zh-CN.md"))
        # The second-run claims stay hedged: not a blind test, no ranking, variants differ.
        self.assertIn("not publicly registered", read("README.md"))
        self.assertIn("未公开预注册", read("README.zh-CN.md"))
        self.assertIn("model variant", read("README.md"))

    def test_docs_use_claude_drafted_synthetic_wording(self):
        for name in ("README.md", "README.zh-CN.md", "docs/guide.md", "docs/guide.zh-CN.md", "consentbench/README.md", "consentbench/README.zh-CN.md", "CONTRIBUTING.md", "CHANGELOG.md"):
            text = read(name)
            self.assertNotIn("hand-authored", text.lower(), name)
            self.assertNotIn("handwritten", text.lower(), name)
            self.assertNotIn("hand-written", text.lower(), name)
            self.assertNotIn("手写", text, name)

    def test_second_run_docs_have_errors_limits_and_variant_wording(self):
        for name, markers in (
            ("consentbench/README.md", ("## Errors and refusal behaviour (second run)", "`compare_runs --check` exits `0`", "`llama_run` refuses an existing `--out`", "Model text that is not valid call/no-call JSON is not an error", "not a blind test", "two separately archived single greedy runs")),
            ("consentbench/README.zh-CN.md", ("## 错误与拒绝行为（第二次运行）", "`compare_runs --check`", "`llama_run` 默认拒绝已存在的 `--out`", "模型输出不是合法 call/no-call JSON 不算传输错误", "不是盲测", "两次分别归档的单次贪心运行")),
        ):
            text = read(name)
            for marker in markers:
                self.assertIn(marker, text, (name, marker))
            self.assertNotIn("family-level", text)
            self.assertNotIn("模型家族", text)
            self.assertNotIn("single-model, text-only", text)
        comparison = read("consentbench/runs/comparison/summary.md") + read("consentbench/runs/comparison/summary.zh-CN.md")
        self.assertNotIn("family-level", comparison)
        self.assertNotIn("模型家族", comparison)
        self.assertIn("model-variant-level", comparison)
        self.assertIn("模型变体层面", comparison)
        self.assertIn("not publicly registered", comparison)
        self.assertIn("未公开预注册", comparison)

    def test_no_unsupported_claims_in_readmes(self):
        for name in ("README.md", "README.zh-CN.md"):
            text = read(name).lower()
            for phrase in ("production-ready", "guarantees safety", "industry-leading", "trusted by", "used by thousands", "proven safe", "百分之百安全", "业界领先", "已被数千"):
                self.assertNotIn(phrase, text, (name, phrase))
        # Boundaries are stated explicitly.
        self.assertIn("not an enforcement layer", read("README.md"))
        self.assertIn("不是线上拦截器", read("README.zh-CN.md"))

    def test_readmes_show_v060_install_action_and_source_only_content(self):
        for name in ("README.md", "README.zh-CN.md"):
            text = read(name)
            self.assertIn("python3 -m pip install https://github.com/liujunnbb-star/ConsentDiff/archive/refs/tags/v0.6.0.zip", text, name)
            self.assertIn("consentdiff demo", text, name)
            self.assertIn("git clone https://github.com/liujunnbb-star/ConsentDiff.git", text, name)
            self.assertIn("python3 -m consentdiff demo", text, name)
            self.assertIn("uses: liujunnbb-star/ConsentDiff@v0.6.0", text, name)
            self.assertIn("html_out", text, name)
            self.assertIn("docs/actions.md" if name == "README.md" else "docs/actions.zh-CN.md", text, name)
            self.assertIn("docs/install.md" if name == "README.md" else "docs/install.zh-CN.md", text, name)
            self.assertIn("consentdiff/adapters.py", text, name)
            self.assertIn("skills/consent-diff/SKILL.md", text, name)
            self.assertNotIn("v0.4.0.zip", text, name)
            self.assertNotIn("pip install consentdiff", text, name)
            self.assertNotIn("pypi.org", text, name)
        self.assertIn("available only in the source repository", read("README.md"))
        self.assertIn("仅在源码仓库中提供", read("README.zh-CN.md"))
        # Action guide documents outputs, html_out boundaries, permissions and troubleshooting.
        for name, markers in (
            ("docs/actions.md", ("v0.6.0", "html_out", "RUNNER_TEMP", "GITHUB_OUTPUT", "GITHUB_STEP_SUMMARY", "exit-code", "persistent", "Permissions and safety", "Troubleshooting", "continue-on-error: true")),
            ("docs/actions.zh-CN.md", ("v0.6.0", "html_out", "RUNNER_TEMP", "GITHUB_OUTPUT", "GITHUB_STEP_SUMMARY", "exit-code", "persistent", "权限与安全", "排障", "continue-on-error: true")),
            ("docs/install.md", ("v0.6.0.zip", "consentdiff demo", "consentbench validate", "Python 3.8", "MIT")),
            ("docs/install.zh-CN.md", ("v0.6.0.zip", "consentdiff demo", "consentbench validate", "Python 3.8", "MIT")),
        ):
            text = read(name)
            for marker in markers:
                self.assertIn(marker, text, (name, marker))

    def test_changelog_has_v060_and_keeps_history(self):
        text = read("CHANGELOG.md")
        for marker in (
            "## [0.6.0]", "## [Unreleased]", "## [0.5.1]", "## [0.5.0]", "## [0.4.0]", "## [0.3.0]", "## [0.2.0]", "## [0.1.0]",
            "MANIFEST.in", "html_out", "consentbench.cli:main", "GITHUB_OUTPUT", "v0.6.0.zip", "qwen3_coder_30b", "73/80",
        ):
            self.assertIn(marker, text, marker)

    def test_ci_workflows_have_distribution_and_dogfood(self):
        distribution = read(".github/workflows/distribution.yml")
        for marker in ("cli-package:", "action:", "tests.test_distribution", "consentdiff-0.6.0", "--no-index --no-deps", "html_out", "continue-on-error: true", "permissions:\n  contents: read", "runs-on: ubuntu-24.04"):
            self.assertIn(marker, distribution, marker)
        self.assertNotIn("|| true", distribution)
        self.assertNotIn("pull_request_target", distribution)
        self.assertNotIn("secrets.", distribution)
        ci = read(".github/workflows/ci.yml")
        self.assertIn("action-dogfood:", ci)
        self.assertIn("html_out: ${{ runner.temp }}/action-report-red.html", ci)
        self.assertIn("html_out: action-report-clean.html", ci)
        self.assertNotIn("/tmp/cd-action-clean.html", ci)

    def test_license_file_present_and_linked(self):
        license_text = read("LICENSE")
        self.assertTrue(license_text.startswith("MIT License"))
        self.assertIn("Permission is hereby granted", license_text)
        self.assertIn("(LICENSE)", read("README.md"))
        self.assertIn("(LICENSE)", read("README.zh-CN.md"))
        self.assertIn("MIT", read("CONTRIBUTING.md"))


class GuideTests(unittest.TestCase):
    def test_guides_exist_and_are_mutually_linked(self):
        en = read("docs/guide.md")
        zh = read("docs/guide.zh-CN.md")
        self.assertIn("guide.zh-CN.md", en)
        self.assertIn("guide.md", zh)
        for text in (en, zh):
            self.assertIn("id=\"langgraph-demo-details\"", text)
            self.assertIn("python3 -m consentdiff demo", text)
            self.assertIn("--check", text)
            self.assertIn("expected_successful_calls", text)
            self.assertIn("10000", text)
            self.assertIn("docs/index.html", text)
            self.assertIn("LangGraph", text)
            self.assertIn("ConsentBench", text)

    def test_guide_anchors_used_by_readmes_exist(self):
        en = read("README.md")
        zh = read("README.zh-CN.md")
        targets = {
            "docs/guide.md": en,
            "docs/guide.zh-CN.md": zh,
        }
        for guide, readme_text in targets.items():
            guide_text = read(guide)
            for link, anchor in re.findall(r"\]\((%s)#([^)]+)\)" % re.escape(guide), readme_text):
                if anchor == "langgraph-demo-details":
                    self.assertIn('id="langgraph-demo-details"', guide_text)
                elif anchor == "trace-schema-jsonl":
                    self.assertIn("Trace schema (JSONL)", guide_text)
                elif anchor == "数据格式":
                    self.assertIn("## 数据格式", guide_text)

    def test_relative_markdown_links_in_docs_resolve(self):
        files = ["README.md", "README.zh-CN.md", "docs/guide.md", "docs/guide.zh-CN.md", "docs/actions.md", "docs/actions.zh-CN.md", "docs/install.md", "docs/install.zh-CN.md", "CONTRIBUTING.md", "CHANGELOG.md", "consentbench/README.md", "consentbench/README.zh-CN.md", "consentbench/runs/comparison/summary.md", "consentbench/runs/comparison/summary.zh-CN.md"]
        link_pattern = re.compile(r"\]\(([^)#\s]+)(?:#[^)]*)?\)")
        gif_targets = {"docs/assets/consentdiff-en.gif", "docs/assets/consentdiff-zh.gif"}
        missing = []
        for name in files:
            base = (REPO_ROOT / name).parent
            text = read(name)
            for target in link_pattern.findall(text):
                if target.startswith(("http://", "https://", "mailto:")):
                    continue
                resolved = (base / target).resolve()
                rel = resolved.relative_to(REPO_ROOT.resolve()).as_posix() if str(resolved).startswith(str(REPO_ROOT.resolve())) else target
                if rel in gif_targets:
                    continue  # maintainer-recorded demo GIFs are added separately
                if not resolved.exists():
                    missing.append((name, target))
        self.assertEqual(missing, [], "missing relative links: %r" % missing)

    def test_report_html_from_cli_stays_script_free(self):
        from consentdiff.engine import compare_traces
        from consentdiff.render import render_html
        from consentdiff.schema import load_trace

        report = compare_traces(load_trace(REPO_ROOT / "examples" / "before.jsonl"), load_trace(REPO_ROOT / "examples" / "after.jsonl"))
        html_text = render_html(report)
        self.assertNotIn("<script", html_text)
        self.assertNotIn("http://", html_text)
        self.assertNotIn("https://", html_text)
        self.assertNotIn("github.com", html_text)
        self.assertNotIn("playground-data", html_text)
        self.assertIn("class=\"timeline\"", html_text)


class ContributionFileTests(unittest.TestCase):
    def test_contributing_and_changelog_cover_required_items(self):
        contributing = read("CONTRIBUTING.md")
        for marker in (
            "consentbench/dataset_spec.py",
            "consentdiff/recorder.py",
            "consentdiff/render.py",
            "examples/build_playground.py",
            "python3 -m consentbench.build_dataset --check",
            "python3 -m consentbench.compare_runs --check",
            "python3 -m consentbench validate",
            "python3 -m examples.build_playground --check",
            "python3 -m unittest discover -s tests -v",
            "private logs",
            "synthetic",
            "MIT",
            "do **not** add items or groups to the frozen v0.3 dataset",
            "inside a new test",
            "exits `1`",
            "exits `0`",
            "consentdiff` has no `validate` subcommand",
        ):
            self.assertIn(marker, contributing, marker)
        self.assertNotIn("2>/dev/null || python3 -m consentdiff demo", contributing)
        self.assertNotIn("consentdiff validate", contributing)
        changelog = read("CHANGELOG.md")
        self.assertIn("## [Unreleased]", changelog)
        self.assertIn("docs/index.html", changelog)
        self.assertIn("ConsentBench", changelog)
        self.assertIn("0.2.0", changelog)
        self.assertIn("0.1.0", changelog)

    def test_issue_forms_and_pr_template(self):
        for name in (".github/ISSUE_TEMPLATE/bug_report.yml", ".github/ISSUE_TEMPLATE/feature_request.yml", ".github/ISSUE_TEMPLATE/config.yml"):
            text = read(name)
            self.assertTrue(text.strip(), name)
            try:
                import yaml
                parsed = yaml.safe_load(text)
                self.assertIsInstance(parsed, dict, name)
            except ImportError:
                self.assertIn(":", text)
        bug = read(".github/ISSUE_TEMPLATE/bug_report.yml")
        for marker in ("name: Bug report", "labels:", "synthetic", "private logs", "required: true"):
            self.assertIn(marker, bug)
        feature = read(".github/ISSUE_TEMPLATE/feature_request.yml")
        for marker in ("name: Feature or contribution idea", "synthetic", "offline"):
            self.assertIn(marker, feature)
        pr = read(".github/PULL_REQUEST_TEMPLATE.md")
        for marker in ("- [ ]", "unittest", "build_playground --check", "synthetic", "exit codes", "raw argument values"):
            self.assertIn(marker, pr)

    def test_ci_keeps_pinned_runner_and_playground_step(self):
        ci = read(".github/workflows/ci.yml")
        self.assertIn("runs-on: ubuntu-24.04", ci)
        self.assertNotIn("runs-on: ubuntu-latest", ci.split("  langgraph:")[0])
        self.assertIn("Static docs workbench matches its generator", ci)
        self.assertIn("python3 -m examples.build_playground --check", ci)
        self.assertIn("python3 -m examples.build_explorer --check", ci)
        self.assertIn("python3 -m consentbench recompute", ci)
        self.assertIn("requirements-langgraph.txt", ci)
        if "yaml" in globals() or True:
            try:
                import yaml
            except ImportError:
                return
            parsed = yaml.safe_load(ci)
            stdlib = parsed["jobs"]["stdlib"]
            self.assertEqual(stdlib["runs-on"], "ubuntu-24.04")
            names = [step.get("name", "") for step in stdlib["steps"]]
            self.assertIn("Static docs workbench matches its generator", names)
            self.assertEqual([step.get("uses") for step in stdlib["steps"][:2]], ["actions/checkout@v4", "actions/setup-python@v5"])
            matrix = stdlib["strategy"]["matrix"]["python-version"]
            self.assertEqual(matrix, ["3.8", "3.10", "3.12"])


if __name__ == "__main__":
    unittest.main()
