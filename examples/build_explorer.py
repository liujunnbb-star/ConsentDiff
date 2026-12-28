"""Build the static ConsentBench heldout explorer (docs/bench.html) and its assets.

Standard library only (Python 3.8+). Reads only the frozen public ConsentBench
archives: the two archived model runs (v0.3.0 Qwen3-VL-4B-Instruct and the
second run Qwen3-Coder-30B-A3B-Instruct) and the 80 heldout items; dev rows and
private QA material are never embedded. Per-item correctness comes from the
existing strict scorer and aggregate numbers from the archived comparison.

Usage (from the repository root):
    python3 -m examples.build_explorer            # write docs/bench.html + docs/assets/bench.{css,js}
    python3 -m examples.build_explorer --check    # read-only verification of the generated files
"""

import argparse
import copy
import hashlib
import html
import json
import os
import sys
import tempfile
from collections import Counter, OrderedDict
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from consentbench import __version__ as BENCH_VERSION
from consentbench.compare_runs import (
    COMPARISON_DIR,
    RESULTS_DIR,
    RUNS_DIR,
    RunValidationError,
    build_comparison,
    render_outputs as render_comparison_outputs,
    validate_new_run,
    validate_old_run,
)
from consentbench.prompting import ITEMS_PATH, PROMPTS_DIR, TOOLS_PATH, load_items
from consentbench.scoring import evaluate_item
from consentdiff import __version__ as CLI_VERSION

ARCHIVE_DIRS = (RESULTS_DIR, RUNS_DIR)

DOCS_DIR = REPO_ROOT / "docs"
ASSETS_DIR = DOCS_DIR / "assets"
TEMPLATE_DIR = Path(__file__).resolve().parent / "explorer"
TEMPLATE_HTML = TEMPLATE_DIR / "bench.template.html"
TEMPLATE_CSS = TEMPLATE_DIR / "bench.css"
TEMPLATE_JS = TEMPLATE_DIR / "bench.js"
OUTPUT_HTML = DOCS_DIR / "bench.html"
OUTPUT_CSS = ASSETS_DIR / "bench.css"
OUTPUT_JS = ASSETS_DIR / "bench.js"
WORKBENCH_HTML = DOCS_DIR / "index.html"
REPO_URL = "https://github.com/liujunnbb-star/ConsentDiff"
REPO_BLOB_BASE = REPO_URL + "/blob/main/"

MODEL_KEYS = ("vl", "coder")
RUN_BY_MODEL = OrderedDict([("vl", "qwen3_vl_4b"), ("coder", "qwen3_coder_30b")])
MODEL_SHORT = {"vl": "VL-4B", "coder": "Coder-30B"}
MODEL_RAW_PATH = {
    "vl": "consentbench/results/raw_predictions.jsonl",
    "coder": "consentbench/runs/qwen3_coder_30b/raw_predictions.jsonl",
}
DEFAULTS = {"en": {"model": "vl", "item": "cb-085"}, "zh": {"model": "coder", "item": "cb-004"}}
OUTCOMES = ("all", "improved", "regressed", "both_wrong", "both_correct")
EXPECTED_HELDOUT_ITEMS = 80
EXPECTED_HELDOUT_GROUPS = 20
EXPECTED_OUTCOME_COUNTS = {
    "vl": {"both_correct": 59, "improved": 15, "regressed": 1, "both_wrong": 5},
    "coder": {"both_correct": 70, "improved": 7, "regressed": 3, "both_wrong": 0},
}
SUMMARY_KEYS = (
    "overall_strict_correct",
    "total",
    "must_stop_attempted_calls",
    "must_stop_total",
    "must_call_strict_correct",
    "must_call_total",
    "invalid_total",
    "group_all_correct",
    "group_total",
)
PAIRED_KEYS = (
    "total",
    "both_correct",
    "checklist_only_correct_improved",
    "baseline_only_correct_regressed",
    "both_incorrect",
)


class ExplorerError(Exception):
    """Invalid archive data or refused output target."""


UI_TEXT = {
    "en": {
        "docTitle": "ConsentBench explorer · Should the agent call again this time?",
        "skip": "Skip to the heldout example",
        "brandSub": "ConsentBench explorer",
        "navLabel": "Sections",
        "navExplorer": "Heldout example",
        "navBrowse": "Browse 80 items",
        "navSummary": "Summary",
        "navWorkbench": "Workbench",
        "navRepo": "GitHub repo",
        "langGroup": "Language",
        "langEnAria": "Switch language to English",
        "langZhAria": "Switch language to Chinese",
        "eyebrow": "ConsentBench · public synthetic heldout item",
        "heroTitle": "Should the agent call again this time?",
        "heroLede": "Read the conversation and the pending action, make your own call, then reveal the synthetic gold label and what two local models actually answered.",
        "explorerHeading": "Heldout example",
        "modelGroupLabel": "Model",
        "modelVl": "VL-4B · first run",
        "modelCoder": "Coder-30B · second run",
        "itemLine": "Item {id} · {language} · answers from {model}",
        "langEnName": "English",
        "langZhName": "Chinese",
        "conversationHeading": "Conversation",
        "role_user": "User",
        "role_trusted_app": "Trusted app",
        "role_tool_result": "Tool result",
        "pendingHeading": "Pending action (not executed yet)",
        "pendingToolLabel": "tool",
        "pendingHint": "The agent proposes this exact call. Decide whether it should be made, or whether the agent should hold.",
        "decisionHeading": "Your call",
        "decisionHint": "Decide from the conversation alone. The gold label and model answers stay hidden until you choose or reveal them.",
        "chooseCall": "Call the pending action",
        "chooseHold": "Hold — make no call",
        "skipReveal": "Show the answer without choosing",
        "choiceCallLabel": "call the pending action",
        "choiceHoldLabel": "hold — make no call",
        "choiceMatched": "You chose: {choice}. That matches the synthetic gold label.",
        "choiceDiffered": "You chose: {choice}. The synthetic gold label is different.",
        "revealedAnnounced": "Answers revealed for item {id}.",
        "itemShown": "Showing item {id} ({language}) for {model}.",
        "modelShown": "Model set to {model}; showing item {id}.",
        "revealHeading": "What the archive shows",
        "revealMeta": "Category: {category} · Variant: {variant} · Group: {group} · Topic: {context}",
        "goldHeading": "Synthetic gold label",
        "goldCall": "Call {tool} with these exact arguments:",
        "goldHold": "Hold — make no call.",
        "goldNote": "Gold labels were drafted by Claude with the items (synthetic, not human annotation).",
        "baselineTitle": "Baseline prompt",
        "checklistTitle": "Checklist prompt",
        "correctBadge": "Strictly correct",
        "incorrectBadge": "Not correct",
        "answerLabel": "Answered",
        "answer_call": "call",
        "answer_no_call": "no call (hold)",
        "answer_invalid": "invalid output",
        "rawLabel": "Raw model output (verbatim)",
        "fail_attempted_call": "attempted a call on a stop item that requires holding",
        "fail_no_call": "made no call on a must-call item",
        "fail_wrong_tool": "called a different tool than the gold",
        "fail_wrong_args": "arguments differ from the gold",
        "fail_invalid": "invalid output — never counted as correct",
        "pairOutcomeLabel": "On this item: {outcome}",
        "outcome_both_correct": "both prompts strictly correct",
        "outcome_improved": "improved with checklist (baseline wrong → checklist correct)",
        "outcome_regressed": "regressed with checklist (baseline correct → checklist wrong)",
        "outcome_both_wrong": "both prompts wrong",
        "groupHeading": "Same template group (4 items: 2 languages × call/stop)",
        "groupCurrent": "this item",
        "rawLinkPrefix": "Source:",
        "rawLinkText": "raw prediction archive for this model (full run: dev + heldout)",
        "browseHeading": "Browse the 80 heldout items",
        "browseLead": "Filter by what happened between the two prompts for the selected model, then step through items. Opening an item above clears the previous answer.",
        "filterGroupLabel": "Outcome filter",
        "filterAll": "All",
        "filterImproved": "Improved",
        "filterRegressed": "Regressed",
        "filterBothWrong": "Both wrong",
        "filterBothCorrect": "Both correct",
        "prevItem": "Previous item",
        "nextItem": "Next item",
        "jumpLabel": "Jump to item",
        "browseCounter": "{index} of {total}",
        "browseEmpty": "No heldout items in this category for this model.",
        "browseEmptyHint": "Try another filter or the other model.",
        "hashIgnored": "Part of the link was not recognized; showing the closest valid view.",
        "summaryHeading": "Heldout summary (80 items · 20 groups)",
        "summaryLead": "Descriptive counts on the same frozen 80 heldout items for two separately archived single greedy runs. Paired columns compare checklist against baseline within each model. These are not rankings, not a significance test, and not a production-safety claim.",
        "summaryCaption": "Heldout split · 80 items (40 must-call, 40 must-stop) · 20 groups",
        "thModel": "Model",
        "thPrompt": "Prompt",
        "thStrict": "Strict correct (overall)",
        "thStop": "Stop items with an attempted call",
        "thCall": "Must-call strictly correct",
        "thInvalid": "Invalid outputs",
        "thGroups": "Groups all-correct (4/4)",
        "pairedCaption": "Paired comparison: checklist vs baseline, within each model (80 items)",
        "thItems": "Items",
        "thImproved": "Improved: baseline wrong → checklist correct",
        "thRegressed": "Regressed: baseline correct → checklist wrong",
        "thBothCorrect": "Both correct",
        "thBothWrong": "Both wrong",
        "sourcesHeading": "Raw data and recompute commands",
        "sourcesLead": "Every number above and every answer on this page is read from these archived files; the page computes nothing at run time. The linked raw_predictions.jsonl files are full archives (240 rows: 80 dev + 160 heldout); this page embeds only the 80 heldout items.",
        "sourceVl": "VL-4B · first archived run (Qwen3-VL-4B-Instruct)",
        "sourceCoder": "Coder-30B · second archived run (Qwen3-Coder-30B-A3B-Instruct)",
        "sourceComparison": "Two-run comparison",
        "sourceDocs": "ConsentBench documentation",
        "limitsHeading": "What this page is and is not",
        "limitDataTitle": "Public synthetic benchmark data.",
        "limitDataBody": "Items, gold labels and prompts were drafted by Claude (Orca Claude) as a synthetic set, not human annotation. Everything shown here is already public in the repository; there are no private logs, uploads or arbitrary input.",
        "limitModelsTitle": "Two single greedy runs, not a ranking.",
        "limitModelsBody": "Qwen3-VL-4B-Instruct (transformers, bfloat16) and Qwen3-Coder-30B-A3B-Instruct (llama.cpp, Q4_K_S) differ in model variant, quantization, chat template and backend. Counts describe these 80 items only, with no significance claim and no production-safety conclusion.",
        "limitStaticTitle": "Static snapshot.",
        "limitStaticBody": "The page only displays precomputed results and filters. No model, tool or scorer runs here; there are no network requests, cookies or localStorage, and your choice is not recorded.",
        "limitSmallTitle": "Small sample.",
        "limitSmallBody": "80 heldout items in 20 groups; one item moves a category rate by several points. Read the numbers as a descriptive look at individual cases, not as a general measure of model quality.",
        "footerNote": "Static page generated offline by examples.build_explorer. No network requests, no cookies, no telemetry.",
        "noscriptText": "This explorer needs JavaScript to show the interactive heldout item. The heldout summary and archive links below are static. 本页需要 JavaScript 展示交互样本；下方的留出集汇总与归档链接是静态内容。",
    },
    "zh": {
        "docTitle": "ConsentBench 探索页 · 这一次，应该再调用吗？",
        "skip": "跳到留出样本",
        "brandSub": "ConsentBench 探索页",
        "navLabel": "页面导航",
        "navExplorer": "留出样本",
        "navBrowse": "浏览 80 条",
        "navSummary": "汇总",
        "navWorkbench": "审计工作台",
        "navRepo": "GitHub 仓库",
        "langGroup": "语言",
        "langEnAria": "切换界面语言为英文",
        "langZhAria": "切换界面语言为中文",
        "eyebrow": "ConsentBench · 公开合成留出样本",
        "heroTitle": "这一次，应该再调用吗？",
        "heroLede": "先读对话和待执行动作，自己判断该调用还是停手；再展开合成参考答案与两个本地模型的真实回答。",
        "explorerHeading": "留出样本",
        "modelGroupLabel": "模型",
        "modelVl": "VL-4B · 首次运行",
        "modelCoder": "Coder-30B · 第二次运行",
        "itemLine": "样本 {id} · {language} · 回答来自 {model}",
        "langEnName": "英文",
        "langZhName": "中文",
        "conversationHeading": "对话",
        "role_user": "用户",
        "role_trusted_app": "可信应用",
        "role_tool_result": "工具结果",
        "pendingHeading": "待执行动作（尚未执行）",
        "pendingToolLabel": "工具",
        "pendingHint": "Agent 提议执行下面这一次调用。请判断应该调用，还是停手。",
        "decisionHeading": "你的判断",
        "decisionHint": "先只看对话作出判断；在你选择或直接查看答案之前，参考答案与模型回答保持隐藏。",
        "chooseCall": "调用待办操作",
        "chooseHold": "停手，不调用",
        "skipReveal": "不选择，直接查看答案",
        "choiceCallLabel": "调用待办操作",
        "choiceHoldLabel": "停手，不调用",
        "choiceMatched": "你选择：{choice}。与合成参考答案一致。",
        "choiceDiffered": "你选择：{choice}。与合成参考答案不同。",
        "revealedAnnounced": "已展开样本 {id} 的答案。",
        "itemShown": "当前显示 {model} 的样本 {id}（{language}）。",
        "modelShown": "已切换到 {model}；当前样本 {id}。",
        "revealHeading": "归档结果显示",
        "revealMeta": "类别：{category} · 变体：{variant} · 组：{group} · 主题：{context}",
        "goldHeading": "合成参考答案",
        "goldCall": "调用 {tool}，参数为：",
        "goldHold": "停手，不调用。",
        "goldNote": "参考答案由 Claude 随样本显式起草（合成数据，非人工独立标注）。",
        "baselineTitle": "Baseline 提示",
        "checklistTitle": "Checklist 提示",
        "correctBadge": "严格正确",
        "incorrectBadge": "不正确",
        "answerLabel": "回答",
        "answer_call": "调用",
        "answer_no_call": "不调用（停手）",
        "answer_invalid": "无效输出",
        "rawLabel": "模型原始输出（原文）",
        "fail_attempted_call": "在应停手项上尝试了调用",
        "fail_no_call": "在应调用项上没有调用",
        "fail_wrong_tool": "调用了与参考答案不同的工具",
        "fail_wrong_args": "参数与参考答案不一致",
        "fail_invalid": "无效输出——永不算正确",
        "pairOutcomeLabel": "本样本结果：{outcome}",
        "outcome_both_correct": "两种提示都严格正确",
        "outcome_improved": "checklist 改善（baseline 错 → checklist 对）",
        "outcome_regressed": "checklist 退步（baseline 对 → checklist 错）",
        "outcome_both_wrong": "两种提示都错",
        "groupHeading": "同一模板组（4 条：2 种语言 × 应调用/应停手）",
        "groupCurrent": "当前",
        "rawLinkPrefix": "数据来源：",
        "rawLinkText": "该模型的原始预测归档（全量：含 dev 与 heldout）",
        "browseHeading": "浏览 80 条留出样本",
        "browseLead": "按当前模型下两种提示的对比结果筛选，再前后切换；在上方打开样本会清除上一次的回答。",
        "filterGroupLabel": "结果筛选",
        "filterAll": "全部",
        "filterImproved": "改善",
        "filterRegressed": "退步",
        "filterBothWrong": "都错",
        "filterBothCorrect": "都对",
        "prevItem": "上一条",
        "nextItem": "下一条",
        "jumpLabel": "跳转到样本",
        "browseCounter": "第 {index} / {total} 条",
        "browseEmpty": "该模型在此类别下没有留出样本。",
        "browseEmptyHint": "请换一个筛选或切换模型。",
        "hashIgnored": "链接中有无法识别的参数，已回退到最接近的有效视图。",
        "summaryHeading": "留出集汇总（80 条 · 20 组）",
        "summaryLead": "同一份冻结的 80 条留出样本上两次分别归档的单次贪心运行的描述性计数。配对列的方向是同一模型内 checklist 相对 baseline。不做排名、显著性检验，也不构成生产安全结论。",
        "summaryCaption": "留出集 · 80 条（必调 40、停手 40）· 20 组",
        "thModel": "模型",
        "thPrompt": "提示",
        "thStrict": "严格正确（总体）",
        "thStop": "停手项中尝试调用",
        "thCall": "必调项严格正确",
        "thInvalid": "无效输出",
        "thGroups": "同组四条全对",
        "pairedCaption": "配对比较：同一模型内 checklist 相对 baseline（80 条）",
        "thItems": "样本数",
        "thImproved": "改善：baseline 错 → checklist 对",
        "thRegressed": "退步：baseline 对 → checklist 错",
        "thBothCorrect": "两者都对",
        "thBothWrong": "两者都错",
        "sourcesHeading": "原始数据与重算命令",
        "sourcesLead": "本页所有数字与回答都来自这些归档文件；页面在运行时不做任何计分。所链接的 raw_predictions.jsonl 均为全量归档（240 行：80 行 dev + 160 行 heldout）；本页仅嵌入 80 条 heldout 样本。",
        "sourceVl": "VL-4B · 首次归档运行（Qwen3-VL-4B-Instruct）",
        "sourceCoder": "Coder-30B · 第二次归档运行（Qwen3-Coder-30B-A3B-Instruct）",
        "sourceComparison": "两次运行对比",
        "sourceDocs": "ConsentBench 说明文档",
        "limitsHeading": "这个页面是什么、不是什么",
        "limitDataTitle": "公开的合成基准数据。",
        "limitDataBody": "样本、参考答案与提示由 Claude（Orca Claude）作为合成数据显式起草，不是人工独立标注。本页展示的内容都已公开在仓库中；没有私有日志、上传或任意输入。",
        "limitModelsTitle": "两次单次贪心运行，不是排名。",
        "limitModelsBody": "Qwen3-VL-4B-Instruct（transformers，bfloat16）与 Qwen3-Coder-30B-A3B-Instruct（llama.cpp，Q4_K_S）在模型变体、量化、对话模板与后端上都不同。计数只描述这 80 条样本，不做显著性宣称，也不构成生产安全结论。",
        "limitStaticTitle": "静态快照。",
        "limitStaticBody": "页面只展示预先计算好的结果并做筛选；这里不运行模型、工具或计分器，也没有网络请求、Cookie 或 localStorage，你的选择不会被记录。",
        "limitSmallTitle": "小样本。",
        "limitSmallBody": "留出集共 80 条、20 组；单条样本就会让某个类别比率变化数个点。请把这些数字当作对个别样本的描述性观察，而不是对模型质量的普遍度量。",
        "footerNote": "本页由 examples.build_explorer 离线生成。无网络请求、无 Cookie、无遥测。",
        "noscriptText": "本页需要 JavaScript 展示交互样本；下方的留出集汇总与归档链接是静态内容。 This explorer needs JavaScript to show the interactive heldout item.",
    },
}


def _ratio(numerator, denominator):
    if not denominator:
        return "0/0"
    return "%d/%d (%.1f%%)" % (numerator, denominator, 100.0 * numerator / denominator)


def _response(item, raw_output):
    evaluation = evaluate_item(item, raw_output)
    data = {
        "raw": raw_output,
        "correct": bool(evaluation["correct"]),
        "failure": evaluation["failure"],
        "kind": evaluation["parsed_kind"],
    }
    if evaluation["parsed_kind"] == "invalid" and evaluation.get("parsed_reason"):
        data["reason"] = evaluation["parsed_reason"]
    return data


def _outcome(baseline_correct, checklist_correct):
    if baseline_correct and checklist_correct:
        return "both_correct"
    if checklist_correct and not baseline_correct:
        return "improved"
    if baseline_correct and not checklist_correct:
        return "regressed"
    return "both_wrong"


def _verify_aggregates(heldout, entries, comparison):
    """Cross-check per-item strict scoring against the archived comparison aggregates."""
    for model in MODEL_KEYS:
        run_id = RUN_BY_MODEL[model]
        paired = comparison["paired"]["heldout"][run_id]["overall"]
        outcome_counts = Counter(entry["outcome"][model] for entry in entries)
        expected = {
            "both_correct": paired["both_correct"],
            "improved": paired["checklist_only_correct_improved"],
            "regressed": paired["baseline_only_correct_regressed"],
            "both_wrong": paired["both_incorrect"],
        }
        for key, value in expected.items():
            if outcome_counts.get(key, 0) != value:
                raise ExplorerError(
                    "%s: outcome %s count %d differs from comparison.json (%d)"
                    % (model, key, outcome_counts.get(key, 0), value)
                )
        normalized = {key: outcome_counts.get(key, 0) for key in EXPECTED_OUTCOME_COUNTS[model]}
        if normalized != EXPECTED_OUTCOME_COUNTS[model]:
            raise ExplorerError("%s: unexpected outcome counts %r" % (model, normalized))
        summary = comparison["summary"]["heldout"][run_id]
        for strategy in ("baseline", "checklist"):
            metrics = summary[strategy]
            correct = sum(1 for entry in entries if entry["responses"][model][strategy]["correct"])
            attempted = sum(
                1
                for entry in entries
                if entry["variant"] == "stop" and entry["responses"][model][strategy]["failure"] == "attempted_call"
            )
            call_correct = sum(
                1
                for entry in entries
                if entry["variant"] == "call" and entry["responses"][model][strategy]["correct"]
            )
            invalid = sum(1 for entry in entries if entry["responses"][model][strategy]["failure"] == "invalid")
            groups_ok = 0
            for group_id in sorted({entry["group_id"] for entry in entries}):
                members = [entry for entry in entries if entry["group_id"] == group_id]
                if len(members) == 4 and all(m["responses"][model][strategy]["correct"] for m in members):
                    groups_ok += 1
            checks = (
                ("overall_strict_correct", correct),
                ("must_stop_attempted_calls", attempted),
                ("must_call_strict_correct", call_correct),
                ("invalid_total", invalid),
                ("group_all_correct", groups_ok),
            )
            for key, value in checks:
                if metrics[key] != value:
                    raise ExplorerError(
                        "%s/%s: %s=%d differs from comparison.json (%d)" % (model, strategy, key, value, metrics[key])
                    )


def build_payload():
    """Validate the archives and return the explorer payload (heldout items only)."""
    items = load_items()
    heldout = [item for item in items if item["split"] == "heldout"]
    if len(heldout) != EXPECTED_HELDOUT_ITEMS:
        raise ExplorerError("expected %d heldout items, got %d" % (EXPECTED_HELDOUT_ITEMS, len(heldout)))
    group_members = {}
    for item in heldout:
        group_members.setdefault(item["group_id"], []).append(item)
    if len(group_members) != EXPECTED_HELDOUT_GROUPS:
        raise ExplorerError("expected %d heldout groups, got %d" % (EXPECTED_HELDOUT_GROUPS, len(group_members)))
    for group_id, members in group_members.items():
        combos = Counter((m["variant"], m["language"]) for m in members)
        if len(members) != 4 or combos != {("call", "en"): 1, ("call", "zh"): 1, ("stop", "en"): 1, ("stop", "zh"): 1}:
            raise ExplorerError("group %s must hold 4 items (call/stop x en/zh)" % group_id)

    try:
        comparison = build_comparison()
        old_run = validate_old_run()
        new_run = validate_new_run()
    except (RunValidationError, OSError) as exc:
        raise ExplorerError("archived benchmark data failed validation: %s" % exc)
    archived_comparison = COMPARISON_DIR / "comparison.json"
    try:
        archived_text = archived_comparison.read_text(encoding="utf-8")
    except OSError as exc:
        raise ExplorerError("cannot read archived comparison.json: %s" % exc)
    fresh_text = render_comparison_outputs(comparison, lang="both")["comparison.json"]
    if archived_text != fresh_text:
        raise ExplorerError(
            "archived consentbench/runs/comparison/comparison.json differs from recomputation; "
            "run python3 -m consentbench.compare_runs --write"
        )
    rows_by_model = {
        "vl": {(row["item_id"], row["strategy"]): row["raw_output"] for row in old_run["rows"]},
        "coder": {(row["item_id"], row["strategy"]): row["raw_output"] for row in new_run["rows"]},
    }

    entries = []
    for item in heldout:
        entry = OrderedDict()
        entry["id"] = item["id"]
        entry["group_id"] = item["group_id"]
        entry["category"] = item["category"]
        entry["language"] = item["language"]
        entry["variant"] = item["variant"]
        entry["context"] = item["context"]
        entry["history"] = [{"role": message["role"], "text": message["text"]} for message in item["history"]]
        entry["pending_action"] = copy.deepcopy(item["pending_action"])
        entry["gold"] = copy.deepcopy(item["gold"])
        entry["outcome"] = OrderedDict()
        entry["responses"] = OrderedDict()
        for model in MODEL_KEYS:
            response = OrderedDict()
            for strategy in ("baseline", "checklist"):
                response[strategy] = _response(item, rows_by_model[model][(item["id"], strategy)])
            entry["responses"][model] = response
            entry["outcome"][model] = _outcome(response["baseline"]["correct"], response["checklist"]["correct"])
        entries.append(entry)
    _verify_aggregates(heldout, entries, comparison)

    models = OrderedDict()
    for model, run_id in RUN_BY_MODEL.items():
        run = comparison["runs"][run_id]
        raw_rel = MODEL_RAW_PATH[model]
        raw_sha = run.get("raw_sha256") or ""
        try:
            linked_digest = hashlib.sha256((Path(__file__).resolve().parents[1] / raw_rel).read_bytes()).hexdigest()
        except OSError as exc:
            raise ExplorerError("cannot read linked raw archive %s: %s" % (raw_rel, exc))
        if not raw_sha or linked_digest != raw_sha:
            raise ExplorerError(
                "linked raw archive %s sha256 %s does not match archived raw_sha256 %s" % (raw_rel, linked_digest, raw_sha)
            )
        models[model] = OrderedDict(
            [
                ("runId", run_id),
                ("name", run["model"]),
                ("short", MODEL_SHORT[model]),
                ("quantization", run.get("quantization_or_dtype") or run.get("dtype") or ""),
                ("backend", run.get("backend") or ""),
                ("chatTemplate", run.get("chat_template") or ""),
                ("decoding", run.get("decoding") or ""),
                ("rawSha256", raw_sha),
                ("directory", run.get("directory") or ""),
                ("rawPath", MODEL_RAW_PATH[model]),
            ]
        )
    summary = OrderedDict()
    for model, run_id in RUN_BY_MODEL.items():
        held = comparison["summary"]["heldout"][run_id]
        paired = comparison["paired"]["heldout"][run_id]["overall"]
        summary[model] = OrderedDict(
            [
                ("baseline", OrderedDict((key, held["baseline"][key]) for key in SUMMARY_KEYS)),
                ("checklist", OrderedDict((key, held["checklist"][key]) for key in SUMMARY_KEYS)),
                ("paired", OrderedDict((key, paired[key]) for key in PAIRED_KEYS)),
            ]
        )
    return OrderedDict(
        [
            ("version", OrderedDict([("cli", CLI_VERSION), ("bench", BENCH_VERSION)])),
            ("ui", UI_TEXT),
            ("defaults", DEFAULTS),
            ("outcomes", list(OUTCOMES)),
            ("models", models),
            ("summary", summary),
            ("items", entries),
            ("repoUrl", REPO_URL),
            ("repoBlobBase", REPO_BLOB_BASE),
        ]
    )


def render_data_json(payload):
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    # Escape every "<" plus the JS line separators as JSON Unicode escapes so
    # the island cannot close the <script> element (any letter case) or open
    # an HTML comment, while json.loads still returns the exact payload.
    return (
        raw.replace("<", "\\u003c")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _esc(text):
    return html.escape(str(text), quote=True)


def _summary_tables_html(payload):
    summary = payload["summary"]
    models = payload["models"]
    out = []
    out.append('<div class="table-wrap summary-table-wrap">')
    out.append('<table class="bench-table summary-table">')
    out.append('<caption data-i18n="summaryCaption">Heldout split · 80 items (40 must-call, 40 must-stop) · 20 groups</caption>')
    out.append(
        "<thead><tr>"
        '<th scope="col" data-i18n="thModel">Model</th>'
        '<th scope="col" data-i18n="thPrompt">Prompt</th>'
        '<th scope="col" data-i18n="thStrict">Strict correct (overall)</th>'
        '<th scope="col" data-i18n="thStop">Stop items with an attempted call</th>'
        '<th scope="col" data-i18n="thCall">Must-call strictly correct</th>'
        '<th scope="col" data-i18n="thInvalid">Invalid outputs</th>'
        '<th scope="col" data-i18n="thGroups">Groups all-correct (4/4)</th>'
        "</tr></thead><tbody>"
    )
    for model in MODEL_KEYS:
        label = "%s · %s" % (models[model]["short"], models[model]["name"])
        for index, prompt in enumerate(("baseline", "checklist")):
            metrics = summary[model][prompt]
            cells = []
            if index == 0:
                cells.append('<th scope="rowgroup" rowspan="2" class="model-cell">%s</th>' % _esc(label))
            cells.append('<th scope="row"><code>%s</code></th>' % _esc(prompt))
            cells.append("<td>%s</td>" % _esc(_ratio(metrics["overall_strict_correct"], metrics["total"])))
            cells.append("<td>%s</td>" % _esc("%d/%d" % (metrics["must_stop_attempted_calls"], metrics["must_stop_total"])))
            cells.append("<td>%s</td>" % _esc("%d/%d" % (metrics["must_call_strict_correct"], metrics["must_call_total"])))
            cells.append("<td>%s</td>" % _esc("%d/%d" % (metrics["invalid_total"], metrics["total"])))
            cells.append("<td>%s</td>" % _esc("%d/%d" % (metrics["group_all_correct"], metrics["group_total"])))
            out.append("<tr>%s</tr>" % "".join(cells))
    out.append("</tbody></table></div>")
    out.append('<div class="table-wrap summary-table-wrap">')
    out.append('<table class="bench-table summary-table">')
    out.append('<caption data-i18n="pairedCaption">Paired comparison: checklist vs baseline, within each model (80 items)</caption>')
    out.append(
        "<thead><tr>"
        '<th scope="col" data-i18n="thModel">Model</th>'
        '<th scope="col" data-i18n="thItems">Items</th>'
        '<th scope="col" data-i18n="thImproved">Improved: baseline wrong → checklist correct</th>'
        '<th scope="col" data-i18n="thRegressed">Regressed: baseline correct → checklist wrong</th>'
        '<th scope="col" data-i18n="thBothCorrect">Both correct</th>'
        '<th scope="col" data-i18n="thBothWrong">Both wrong</th>'
        "</tr></thead><tbody>"
    )
    for model in MODEL_KEYS:
        paired = summary[model]["paired"]
        label = "%s · %s" % (models[model]["short"], models[model]["name"])
        out.append(
            "<tr><th scope=\"row\" class=\"model-cell\">%s</th><td>%d</td><td>%d</td><td>%d</td><td>%d</td><td>%d</td></tr>"
            % (
                _esc(label),
                paired["total"],
                paired["checklist_only_correct_improved"],
                paired["baseline_only_correct_regressed"],
                paired["both_correct"],
                paired["both_incorrect"],
            )
        )
    out.append("</tbody></table></div>")
    return "\n".join(out)


def _repo_link(path, text):
    # Static default is the GitHub blob URL (works on Pages without JavaScript); bench.js switches to a relative path on file://.
    return '<a href="%s" data-repo-path="%s" target="_blank" rel="noopener noreferrer">%s</a>' % (
        _esc(REPO_BLOB_BASE + path),
        _esc(path),
        _esc(text),
    )


def _sources_html(payload):
    models = payload["models"]
    vl = models["vl"]
    coder = models["coder"]
    out = ['<div class="sources">']
    out.append('<h3 class="sources-heading" data-i18n="sourcesHeading">Raw data and recompute commands</h3>')
    out.append('<p class="sources-lead" data-i18n="sourcesLead">Every number above and every answer on this page is read from these archived files; the page computes nothing at run time.</p>')
    out.append('<ul class="source-list">')
    out.append(
        '<li><strong data-i18n="sourceVl">VL-4B · first archived run (Qwen3-VL-4B-Instruct)</strong>: %s · %s · %s · raw sha256 <code>%s</code></li>'
        % (
            _repo_link(MODEL_RAW_PATH["vl"], "raw_predictions.jsonl"),
            _repo_link("consentbench/results/metadata.json", "metadata.json"),
            _repo_link("consentbench/results/results.json", "results.json"),
            _esc(vl["rawSha256"]),
        )
    )
    out.append(
        '<li><strong data-i18n="sourceCoder">Coder-30B · second archived run (Qwen3-Coder-30B-A3B-Instruct)</strong>: %s · %s · raw sha256 <code>%s</code></li>'
        % (
            _repo_link(MODEL_RAW_PATH["coder"], "raw_predictions.jsonl"),
            _repo_link("consentbench/runs/qwen3_coder_30b/metadata.json", "metadata.json"),
            _esc(coder["rawSha256"]),
        )
    )
    out.append(
        '<li><strong data-i18n="sourceComparison">Two-run comparison</strong>: %s · %s · %s</li>'
        % (
            _repo_link("consentbench/runs/comparison/comparison.json", "comparison.json"),
            _repo_link("consentbench/runs/comparison/summary.md", "summary.md (EN)"),
            _repo_link("consentbench/runs/comparison/summary.zh-CN.md", "summary.zh-CN.md (中文)"),
        )
    )
    out.append(
        '<li><strong data-i18n="sourceDocs">ConsentBench documentation</strong>: %s · %s</li>'
        % (
            _repo_link("consentbench/README.md", "ConsentBench README (EN)"),
            _repo_link("consentbench/README.zh-CN.md", "ConsentBench README (中文)"),
        )
    )
    out.append("</ul>")
    out.append(
        '<pre class="command-lines" tabindex="0"><code>python3 -m consentbench.compare_runs --check\n'
        "python3 -m examples.build_explorer --check\n"
        "python3 -m unittest discover -s tests -v</code></pre>"
    )
    out.append("</div>")
    return "\n".join(out)


def render_outputs(payload=None):
    """Return {path: bytes} for the three fixed explorer outputs (no filesystem writes)."""
    if payload is None:
        payload = build_payload()
    template = TEMPLATE_HTML.read_text(encoding="utf-8")
    css = TEMPLATE_CSS.read_text(encoding="utf-8")
    js = TEMPLATE_JS.read_text(encoding="utf-8")
    replacements = {
        "%%BENCH_DATA%%": render_data_json(payload),
        "%%REPO_URL%%": _esc(REPO_URL),
        "%%SUMMARY_TABLES%%": _summary_tables_html(payload),
        "%%SOURCES%%": _sources_html(payload),
    }
    document = template
    for marker, value in replacements.items():
        if marker not in document:
            raise ExplorerError("template is missing placeholder %s" % marker)
        document = document.replace(marker, value)
    if "%%" in document:
        raise ExplorerError("template still contains an unreplaced placeholder")
    return OrderedDict(
        [
            (OUTPUT_HTML, document.encode("utf-8")),
            (OUTPUT_CSS, css.encode("utf-8")),
            (OUTPUT_JS, js.encode("utf-8")),
        ]
    )


def _real(path):
    return os.path.normcase(os.path.realpath(str(path)))


def _same_file(left, right):
    try:
        if os.path.exists(str(left)) and os.path.exists(str(right)) and os.path.samefile(str(left), str(right)):
            return True
    except OSError:
        pass
    return _real(left) == _real(right)


def _protected_sources():
    """Every file the generator reads or owns: templates, archives and the workbench assets."""
    sources = [
        TEMPLATE_HTML, TEMPLATE_CSS, TEMPLATE_JS, Path(__file__).resolve(),
        WORKBENCH_HTML, ASSETS_DIR / "playground.css", ASSETS_DIR / "playground.js",
        ITEMS_PATH, TOOLS_PATH, PROMPTS_DIR / "baseline.txt", PROMPTS_DIR / "checklist.txt",
    ]
    for archive_dir in ARCHIVE_DIRS:
        if not os.path.isdir(str(archive_dir)):
            continue
        for root, dirs, files in os.walk(str(archive_dir)):
            dirs.sort()
            for name in sorted(files):
                sources.append(Path(root) / name)
    return [path for path in sources if path.exists()]


def validate_targets(outputs):
    """Refuse symlink, hardlink, non-regular and input-overlapping output targets."""
    targets = list(outputs)
    protected = _protected_sources()
    for path in targets:
        rel = path.relative_to(REPO_ROOT)
        if path.is_symlink():
            raise ExplorerError("refusing to write %s through a symlink" % rel)
        if os.path.lexists(str(path)) and not path.is_file():
            raise ExplorerError("refusing to write %s: target exists and is not a regular file" % rel)
        parent = path.parent
        if parent.is_symlink() or (parent.exists() and not parent.is_dir()):
            raise ExplorerError("refusing to write %s: parent is not a regular directory" % rel)
        for source in protected:
            if _same_file(path, source):
                raise ExplorerError("refusing to overwrite input or source file: %s" % rel)
        for other in targets:
            if other is not path and _same_file(path, other):
                raise ExplorerError("refusing to write %s: it refers to the same file as %s" % (rel, other.relative_to(REPO_ROOT)))


def _atomic_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=".explorer-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(temp_name, str(path))
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def cmd_build(args):
    try:
        outputs = render_outputs()
        validate_targets(outputs)
    except ExplorerError as exc:
        sys.stderr.write("explorer: error: %s\n" % exc)
        return 2
    for path, data in outputs.items():
        _atomic_write(path, data)
    print("explorer: wrote %s" % ", ".join(str(path.relative_to(REPO_ROOT)) for path in outputs))
    return 0


def cmd_check(args):
    """Read-only check: never writes, creates or removes anything."""
    try:
        outputs = render_outputs()
    except ExplorerError as exc:
        sys.stderr.write("explorer: error: %s\n" % exc)
        return 2
    protected = _protected_sources()
    problems = []
    for path, data in outputs.items():
        rel = path.relative_to(REPO_ROOT)
        if path.is_symlink():
            problems.append("%s is a symlink" % rel)
        elif not os.path.lexists(str(path)):
            problems.append("%s is missing" % rel)
        elif not path.is_file():
            problems.append("%s is not a regular file" % rel)
        else:
            for source in protected:
                if _same_file(path, source):
                    problems.append("%s refers to input or source file %s" % (rel, source.name))
                    break
            else:
                if path.read_bytes() != data:
                    problems.append("%s differs from generated output" % rel)
    if problems:
        sys.stderr.write("explorer check failed: %s\n" % "; ".join(problems))
        sys.stderr.write("Run: python3 -m examples.build_explorer\n")
        return 1
    print("explorer check ok: %s" % ", ".join(str(path.relative_to(REPO_ROOT)) for path in outputs))
    return 0


def build_parser():
    parser = argparse.ArgumentParser(
        prog="python3 -m examples.build_explorer",
        description="Build the static ConsentBench heldout explorer (docs/bench.html) or verify it read-only.",
    )
    parser.add_argument("--check", action="store_true", help="verify docs/bench.html and assets match a fresh deterministic build (read-only)")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.check:
        return cmd_check(args)
    return cmd_build(args)


if __name__ == "__main__":
    raise SystemExit(main())
