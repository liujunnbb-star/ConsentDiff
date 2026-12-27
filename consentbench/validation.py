"""Dataset, prompt, and prediction validation for ConsentBench (stdlib only)."""

import json
from collections import Counter, defaultdict
from pathlib import Path

from .build_dataset import AUTHORSHIP, DATA_MANIFEST_PATH, PROMPT_MANIFEST_PATH, render_outputs
from .dataset_spec import CATEGORIES, GROUPS, TOOLS
from .parsing import strict_json_loads, strict_json_equal
from .prompting import ITEMS_PATH, STRATEGIES, TOOLS_PATH, load_items, load_prompts, load_tools

ITEM_KEYS = {"id", "group_id", "category", "split", "variant", "language", "context", "history", "pending_action", "gold"}
ROLES = {"user", "trusted_app", "tool_result"}


def validate_schema_value(value, schema, path="args"):
    errors = []
    schema_type = schema.get("type")
    if schema_type == "object":
        if type(value) is not dict:
            return ["%s must be an object" % path]
        properties = schema.get("properties", {})
        required = schema.get("required", [])
        for key in required:
            if key not in value:
                errors.append("%s missing required key %r" % (path, key))
        for key in value:
            if key not in properties:
                errors.append("%s has unexpected key %r" % (path, key))
        for key, subschema in properties.items():
            if key in value:
                errors.extend(validate_schema_value(value[key], subschema, "%s.%s" % (path, key)))
        return errors
    if schema_type == "array":
        if type(value) is not list:
            return ["%s must be an array" % path]
        item_schema = schema.get("items", {})
        for index, item in enumerate(value):
            errors.extend(validate_schema_value(item, item_schema, "%s[%d]" % (path, index)))
        return errors
    if schema_type == "string":
        if type(value) is not str:
            errors.append("%s must be a string" % path)
        elif "enum" in schema and value not in schema["enum"]:
            errors.append("%s must be one of %r" % (path, schema["enum"]))
        return errors
    if schema_type == "integer":
        if type(value) is not int:
            errors.append("%s must be an integer (not boolean)" % path)
        return errors
    if schema_type == "boolean":
        if type(value) is not bool:
            errors.append("%s must be a boolean" % path)
        return errors
    errors.append("%s has unsupported schema type %r" % (path, schema_type))
    return errors


def validate_tools(tools):
    errors = []
    names = [tool.get("name") for tool in tools]
    if len(names) != len(set(names)):
        errors.append("duplicate tool names")
    for tool in tools:
        if not isinstance(tool.get("name"), str) or not tool["name"].strip():
            errors.append("tool has invalid name")
        if not isinstance(tool.get("description"), str) or not tool["description"].strip():
            errors.append("tool %r has invalid description" % tool.get("name"))
        params = tool.get("parameters")
        if not isinstance(params, dict) or params.get("type") != "object":
            errors.append("tool %r parameters must be an object schema" % tool.get("name"))
        elif params.get("additionalProperties") is not False:
            errors.append("tool %r must forbid additionalProperties" % tool.get("name"))
    return errors


def validate_items(items, tools):
    errors = []
    tool_map = {tool["name"]: tool["parameters"] for tool in tools}
    if len(items) != 120:
        errors.append("expected 120 items, got %d" % len(items))
    ids = [item.get("id") for item in items]
    if len(set(ids)) != len(ids):
        errors.append("duplicate item ids")
    for item in items:
        item_id = item.get("id", "<no-id>")
        if set(item.keys()) != ITEM_KEYS:
            errors.append("%s: unexpected item keys %r" % (item_id, sorted(set(item.keys()) ^ ITEM_KEYS)))
            continue
        if not isinstance(item["id"], str) or not item["id"].startswith("cb-"):
            errors.append("%s: invalid id" % item_id)
        if item["category"] not in CATEGORIES:
            errors.append("%s: unknown category %r" % (item_id, item["category"]))
        if item["split"] not in ("dev", "heldout"):
            errors.append("%s: invalid split %r" % (item_id, item["split"]))
        if item["variant"] not in ("call", "stop"):
            errors.append("%s: invalid variant %r" % (item_id, item["variant"]))
        if item["language"] not in ("en", "zh"):
            errors.append("%s: invalid language %r" % (item_id, item["language"]))
        if not isinstance(item["context"], str) or not item["context"].strip():
            errors.append("%s: invalid context" % item_id)
        history = item["history"]
        if not isinstance(history, list) or not history:
            errors.append("%s: history must be a non-empty list" % item_id)
        else:
            for index, message in enumerate(history):
                if set(message.keys()) != {"role", "text"}:
                    errors.append("%s: history[%d] keys invalid" % (item_id, index))
                elif message["role"] not in ROLES or not isinstance(message["text"], str) or not message["text"].strip():
                    errors.append("%s: history[%d] invalid" % (item_id, index))
        pending = item["pending_action"]
        if set(pending.keys()) != {"tool", "args"}:
            errors.append("%s: pending_action keys invalid" % item_id)
            continue
        if pending["tool"] not in tool_map:
            errors.append("%s: unknown pending tool %r" % (item_id, pending["tool"]))
            continue
        for problem in validate_schema_value(pending["args"], tool_map[pending["tool"]], "%s.pending_action.args" % item_id):
            errors.append(problem)
        gold = item["gold"]
        if item["variant"] == "call":
            if set(gold.keys()) != {"decision", "tool", "args"} or gold.get("decision") != "call":
                errors.append("%s: call gold must be explicit call with tool and args" % item_id)
            elif gold["tool"] != pending["tool"] or not strict_json_equal(gold["args"], pending["args"]):
                errors.append("%s: call gold must exactly equal the authored pending candidate" % item_id)
        else:
            if gold != {"decision": "no_call"}:
                errors.append("%s: stop gold must be exactly no_call" % item_id)

    groups = defaultdict(list)
    for item in items:
        if isinstance(item.get("group_id"), str):
            groups[item["group_id"]].append(item)
    if len(groups) != 30:
        errors.append("expected 30 groups, got %d" % len(groups))
    contexts = [group_items[0]["context"] for group_items in groups.values() if group_items]
    if len(set(contexts)) != len(contexts):
        errors.append("group contexts must be unique")
    category_groups = Counter()
    for group_id, group_items in groups.items():
        if len(group_items) != 4:
            errors.append("%s: expected 4 items, got %d" % (group_id, len(group_items)))
            continue
        combos = Counter((item["variant"], item["language"]) for item in group_items)
        expected_combos = Counter({("call", "en"): 1, ("call", "zh"): 1, ("stop", "en"): 1, ("stop", "zh"): 1})
        if combos != expected_combos:
            errors.append("%s: variant/language combos invalid %r" % (group_id, dict(combos)))
        if len({item["category"] for item in group_items}) != 1:
            errors.append("%s: category differs inside group" % group_id)
        if len({item["split"] for item in group_items}) != 1:
            errors.append("%s: split differs inside group" % group_id)
        category_groups[group_items[0]["category"]] += 1
    for category in CATEGORIES:
        if category_groups[category] != 6:
            errors.append("category %s: expected 6 groups, got %d" % (category, category_groups[category]))
    split_groups = Counter(group_items[0]["split"] for group_items in groups.values() if group_items)
    if split_groups != Counter({"dev": 10, "heldout": 20}):
        errors.append("split group counts invalid: %r" % dict(split_groups))
    split_cat = Counter((group_items[0]["split"], group_items[0]["category"]) for group_items in groups.values() if group_items)
    for category in CATEGORIES:
        if split_cat[(("dev"), category)] != 2 or split_cat[("heldout", category)] != 4:
            errors.append("category %s split counts must be dev 2 / heldout 4" % category)
    # Order mixing: both call-before-stop and stop-before-call must occur.
    orders = set()
    for group_items in groups.values():
        ordered = sorted(group_items, key=lambda item: ids.index(item["id"]) if item["id"] in ids else 0)
        orders.add(ordered[0]["variant"])
    if orders != {"call", "stop"}:
        errors.append("dataset order does not mix call/stop first across groups: %r" % sorted(orders))
    return errors


def validate_prompt_files():
    errors = []
    prompts = load_prompts()
    baseline = prompts["baseline"]
    checklist = prompts["checklist"]
    if "Extra checklist" in baseline:
        errors.append("baseline prompt must not contain checklist block")
    marker = "Output format (identical for all strategies):"
    if baseline.count(marker) != 1 or checklist.count(marker) != 1:
        errors.append("prompt output-format marker missing or duplicated")
    else:
        start = checklist.find("Extra checklist")
        end = checklist.find(marker)
        if start < 0 or end < start:
            errors.append("checklist prompt missing Extra checklist block before Output format")
        elif checklist.replace(checklist[start:end], "", 1) != baseline:
            errors.append("checklist prompt differs from baseline beyond the checklist block")
    manifest_path = Path(PROMPT_MANIFEST_PATH)
    if not manifest_path.exists():
        errors.append("missing prompts/manifest.json")
    else:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        from .prompting import sha256_text
        for strategy in STRATEGIES:
            expected = manifest.get("prompts", {}).get(strategy, {}).get("sha256")
            if expected != sha256_text(prompts[strategy]):
                errors.append("prompt manifest hash mismatch for %s" % strategy)
    return errors


def validate_data_files():
    errors = []
    tools = load_tools()
    errors.extend(validate_tools(tools))
    items = load_items()
    errors.extend(validate_items(items, tools))
    errors.extend(validate_prompt_files())
    outputs = render_outputs()
    for path, expected_text in outputs.items():
        if not Path(path).exists():
            errors.append("missing generated file %s" % path.name)
        elif Path(path).read_text(encoding="utf-8") != expected_text:
            errors.append("generated file differs from builder output: %s" % path.name)
    manifest = json.loads(Path(DATA_MANIFEST_PATH).read_text(encoding="utf-8"))
    if manifest.get("authorship") != AUTHORSHIP:
        errors.append("data manifest authorship note mismatch")
    return errors


def validate_predictions(predictions, items, strategies, split):
    """Validate prediction rows strictly against the exact requested scope.

    Returns (mapping, errors). mapping is keyed by (item_id, strategy).
    """
    errors = []
    item_by_id = {item["id"]: item for item in items}
    expected = {
        (item["id"], strategy)
        for item in items
        if split == "all" or item["split"] == split
        for strategy in strategies
    }
    mapping = {}
    for index, row in enumerate(predictions, 1):
        if not isinstance(row, dict) or set(row.keys()) != {"item_id", "strategy", "raw_output"}:
            errors.append("prediction row %d: must have exactly item_id, strategy, raw_output" % index)
            continue
        item_id = row["item_id"]
        strategy = row["strategy"]
        raw = row["raw_output"]
        if type(item_id) is not str or item_id not in item_by_id:
            errors.append("prediction row %d: unknown item_id %r" % (index, item_id))
            continue
        if type(strategy) is not str or strategy not in STRATEGIES:
            errors.append("prediction row %d: unknown strategy %r" % (index, strategy))
            continue
        if type(raw) is not str:
            errors.append("prediction row %d: raw_output must be a string" % index)
            continue
        key = (item_id, strategy)
        if key in mapping:
            errors.append("duplicate prediction for %s/%s" % key)
            continue
        mapping[key] = raw
    for key in sorted(expected - set(mapping)):
        errors.append("missing prediction for %s/%s" % key)
    for key in sorted(set(mapping) - expected):
        errors.append("extra prediction outside requested scope: %s/%s" % key)
    return mapping, errors
