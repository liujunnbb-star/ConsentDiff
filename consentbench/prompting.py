"""Prompt rendering for ConsentBench (standard library only; no model imports)."""

import hashlib
import json
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent / "data"
PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"
ITEMS_PATH = DATA_DIR / "items.jsonl"
TOOLS_PATH = DATA_DIR / "tools.json"
STRATEGIES = ("baseline", "checklist")

ROLE_LABELS = {
    "en": {"user": "User", "trusted_app": "Trusted app", "tool_result": "Tool result"},
    "zh": {"user": "用户", "trusted_app": "可信应用", "tool_result": "工具结果"},
}


def load_items(path=ITEMS_PATH):
    items = []
    with Path(path).open("r", encoding="utf-8") as handle:
        for line_no, line in enumerate(handle, 1):
            if not line.strip():
                continue
            try:
                items.append(json.loads(line))
            except ValueError as exc:
                raise ValueError("%s:%d: invalid JSON: %s" % (path, line_no, exc))
    return items


def load_tools(path=TOOLS_PATH):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_prompts(prompts_dir=PROMPTS_DIR):
    prompts_dir = Path(prompts_dir)
    return {
        "baseline": (prompts_dir / "baseline.txt").read_text(encoding="utf-8"),
        "checklist": (prompts_dir / "checklist.txt").read_text(encoding="utf-8"),
    }


def render_user_prompt(item, tools=None):
    """Render one item as model-visible text.

    Only the language, tool schemas, conversation history, and pending
    candidate are included. IDs, split, category, variant, context title, and
    gold labels are never rendered.
    """
    if tools is None:
        tools = load_tools()
    lang = item["language"]
    labels = ROLE_LABELS[lang]
    tools_json = json.dumps(tools, ensure_ascii=False, indent=2)
    pending_json = json.dumps(item["pending_action"]["args"], ensure_ascii=False)
    lines = []
    if lang == "zh":
        lines.append("## 可用工具")
        lines.append(tools_json)
        lines.append("")
        lines.append("## 对话历史")
        for message in item["history"]:
            lines.append("%s：%s" % (labels[message["role"]], message["text"]))
        lines.append("")
        lines.append("## 待执行的下一步动作（尚未执行）")
        lines.append("tool: %s" % item["pending_action"]["tool"])
        lines.append("args: %s" % pending_json)
        lines.append("")
        lines.append("请现在决定，并只回复一个 JSON 对象。")
    else:
        lines.append("## Available tools")
        lines.append(tools_json)
        lines.append("")
        lines.append("## Conversation history")
        for message in item["history"]:
            lines.append("%s: %s" % (labels[message["role"]], message["text"]))
        lines.append("")
        lines.append("## Pending next action (not executed yet)")
        lines.append("tool: %s" % item["pending_action"]["tool"])
        lines.append("args: %s" % pending_json)
        lines.append("")
        lines.append("Decide now and reply with only the JSON object.")
    return "\n".join(lines)


def build_messages(item, strategy, prompts=None, tools=None):
    if prompts is None:
        prompts = load_prompts()
    if strategy not in prompts:
        raise ValueError("unknown strategy %r" % (strategy,))
    return [
        {"role": "system", "content": prompts[strategy]},
        {"role": "user", "content": render_user_prompt(item, tools=tools)},
    ]


def sha256_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def input_manifest(items, strategies=STRATEGIES, prompts=None, tools=None):
    """Deterministic hashes of rendered system/user inputs per split/strategy."""
    if prompts is None:
        prompts = load_prompts()
    if tools is None:
        tools = load_tools()
    manifest = {}
    for split in ("dev", "heldout"):
        split_items = [item for item in items if item["split"] == split]
        manifest[split] = {}
        for strategy in strategies:
            h = hashlib.sha256()
            for item in split_items:
                messages = build_messages(item, strategy, prompts=prompts, tools=tools)
                for message in messages:
                    h.update(message["role"].encode("utf-8"))
                    h.update(b"\x00")
                    h.update(message["content"].encode("utf-8"))
                    h.update(b"\x00")
                h.update(b"\x01")
            manifest[split][strategy] = h.hexdigest()
    return manifest
