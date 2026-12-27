"""Local model inference for ConsentBench (heavy optional dependencies imported lazily).

Only used with the pre-provisioned local text model and GPU 0. Core scoring,
parsing, prompt rendering, and tests never import torch or transformers.
"""

import json
import os
import tempfile
import time
from pathlib import Path

from .path_guard import PathConflictError, check_output_paths, dataset_input_paths
from .prompting import ITEMS_PATH, STRATEGIES, build_messages, load_items, load_prompts, load_tools

ITEM_REQUIRED_KEYS = ("id", "split", "language", "history", "pending_action")
HISTORY_ROLES = ("user", "trusted_app", "tool_result")


def _prepare_offline_env():
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    os.environ.setdefault("CUDA_VISIBLE_DEVICES", "0")
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")


def _render_chat_texts(tokenizer, items, strategy, prompts, tools):
    texts = []
    for item in items:
        messages = build_messages(item, strategy, prompts=prompts, tools=tools)
        texts.append(
            tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
        )
    return texts


def _validate_infer_items(items, path, split):
    if split not in ("dev", "heldout", "all"):
        raise ValueError("unknown split %r" % (split,))
    if split == "all":
        selected = list(items)
    else:
        selected = [item for item in items if type(item) is dict and item.get("split") == split]
    if not selected:
        raise ValueError("no items selected for split %r in data file %s" % (split, path))
    for index, item in enumerate(selected, 1):
        if type(item) is not dict:
            raise ValueError("data file %s item %d must be a JSON object" % (path, index))
        for key in ITEM_REQUIRED_KEYS:
            if key not in item:
                raise ValueError("data file %s item %d is missing required field %r" % (path, index, key))
        if type(item["id"]) is not str or not item["id"].strip():
            raise ValueError("data file %s item %d has an invalid id" % (path, index))
        if split == "all" and item["split"] not in ("dev", "heldout"):
            raise ValueError("data file %s item %d has an invalid split %r" % (path, index, item["split"]))
        if item["language"] not in ("en", "zh"):
            raise ValueError("data file %s item %d has unsupported language %r" % (path, index, item["language"]))
        history = item["history"]
        if not isinstance(history, list) or not history:
            raise ValueError("data file %s item %d history must be a non-empty list" % (path, index))
        for message in history:
            if (
                type(message) is not dict
                or set(message.keys()) != {"role", "text"}
                or message.get("role") not in HISTORY_ROLES
                or type(message.get("text")) is not str
                or not message["text"].strip()
            ):
                raise ValueError("data file %s item %d has an invalid history message" % (path, index))
        pending = item["pending_action"]
        if (
            type(pending) is not dict
            or set(pending.keys()) != {"tool", "args"}
            or type(pending.get("tool")) is not str
            or not pending["tool"].strip()
            or type(pending.get("args")) is not dict
        ):
            raise ValueError("data file %s item %d has an invalid pending_action" % (path, index))
    return selected


def _load_infer_items(data_path):
    path = Path(data_path) if data_path is not None else Path(ITEMS_PATH)
    try:
        items = load_items(path)
    except OSError as exc:
        raise ValueError("cannot read data file %s: %s" % (path, exc.strerror or exc))
    except ValueError as exc:
        raise ValueError("invalid data file %s: %s" % (path, exc))
    return path, items


def validate_infer_request(split, strategies, out_path, batch_size, max_new_tokens, limit=None, data_path=None, force=False):
    """Validate all inference arguments and paths before torch/transformers import or model load."""
    if split not in ("dev", "heldout", "all"):
        raise ValueError("unknown split %r" % (split,))
    for strategy in strategies:
        if strategy not in STRATEGIES:
            raise ValueError("unknown strategy %r" % (strategy,))
    for flag, value in (("--batch-size", batch_size), ("--max-new-tokens", max_new_tokens)):
        if type(value) is not int or value <= 0:
            raise ValueError("%s must be a positive integer (got %r)" % (flag, value))
    if limit is not None and (type(limit) is not int or limit <= 0):
        raise ValueError("--limit must be a positive integer (got %r)" % (limit,))

    inputs = dataset_input_paths(data_path, "--data" if data_path else "dataset items")
    check_output_paths(inputs, [("--out", out_path)])
    out_path = Path(out_path)
    if not force and os.path.lexists(os.fspath(out_path)):
        raise PathConflictError(
            "refusing to write --out %s: an existing predictions file is present; choose a new path or pass "
            "--force to replace it (existing predictions are never truncated)" % out_path
        )

    path, items = _load_infer_items(data_path)
    selected = _validate_infer_items(items, path, split)
    try:
        load_prompts()
        load_tools()
    except OSError as exc:
        raise ValueError("cannot read benchmark prompts or tool schemas: %s" % (exc.strerror or exc))
    return out_path, selected


def run_inference(
    model_path,
    split,
    strategies,
    out_path,
    batch_size=6,
    max_new_tokens=256,
    seed=0,
    limit=None,
    data_path=None,
    progress=True,
    force=False,
):
    out_path, selected_items = validate_infer_request(
        split=split,
        strategies=strategies,
        out_path=out_path,
        batch_size=batch_size,
        max_new_tokens=max_new_tokens,
        limit=limit,
        data_path=data_path,
        force=force,
    )
    _prepare_offline_env()
    import torch
    from transformers import AutoTokenizer, Qwen3VLForConditionalGeneration

    items = selected_items
    if limit is not None:
        items = items[: int(limit)]
    if not items:
        raise ValueError("no items selected for inference")
    prompts = load_prompts()
    tools = load_tools()

    torch.manual_seed(seed)
    torch.cuda.manual_seed_all(seed)

    tokenizer = AutoTokenizer.from_pretrained(model_path, local_files_only=True)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token
    tokenizer.padding_side = "left"
    model = Qwen3VLForConditionalGeneration.from_pretrained(
        model_path,
        local_files_only=True,
        dtype=torch.bfloat16,
        device_map={"": 0},
    ).eval()

    out_path.parent.mkdir(parents=True, exist_ok=True)
    written = 0
    started = time.time()
    temp_fd, temp_name = tempfile.mkstemp(prefix="." + out_path.name + ".", suffix=".tmp", dir=str(out_path.parent))
    temp_path = Path(temp_name)
    handle = os.fdopen(temp_fd, "w", encoding="utf-8")
    try:
        for strategy in strategies:
            chat_texts = _render_chat_texts(tokenizer, items, strategy, prompts, tools)
            if progress:
                sample_tokens = len(
                    tokenizer(chat_texts[0], add_special_tokens=False)["input_ids"]
                )
                print(
                    "[infer] strategy=%s items=%d sample_prompt_tokens=%d batch_size=%d"
                    % (strategy, len(items), sample_tokens, batch_size),
                    flush=True,
                )
            for start in range(0, len(items), batch_size):
                batch_items = items[start : start + batch_size]
                batch_texts = chat_texts[start : start + batch_size]
                encoded = tokenizer(
                    batch_texts,
                    return_tensors="pt",
                    padding=True,
                    add_special_tokens=False,
                )
                input_ids = encoded["input_ids"].to("cuda:0")
                attention_mask = encoded["attention_mask"].to("cuda:0")
                prompt_width = input_ids.shape[1]
                with torch.inference_mode():
                    generated = model.generate(
                        input_ids=input_ids,
                        attention_mask=attention_mask,
                        max_new_tokens=int(max_new_tokens),
                        do_sample=False,
                        pad_token_id=tokenizer.pad_token_id,
                        eos_token_id=tokenizer.eos_token_id,
                    )
                new_tokens = generated[:, prompt_width:]
                decoded = tokenizer.batch_decode(new_tokens, skip_special_tokens=True)
                for item, raw in zip(batch_items, decoded):
                    row = {
                        "item_id": item["id"],
                        "strategy": strategy,
                        "raw_output": raw,
                    }
                    handle.write(json.dumps(row, ensure_ascii=False) + "\n")
                    written += 1
                handle.flush()
                if progress:
                    elapsed = time.time() - started
                    print(
                        "[infer] strategy=%s batch %d-%d/%d written=%d elapsed=%.1fs"
                        % (strategy, start + 1, start + len(batch_items), len(items), written, elapsed),
                        flush=True,
                    )
                del input_ids, attention_mask, generated, new_tokens
                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
        handle.close()
        if os.path.islink(os.fspath(out_path)):
            raise PathConflictError("refusing to replace --out through a symlink: %s" % out_path)
        if not force and os.path.lexists(os.fspath(out_path)):
            raise PathConflictError(
                "refusing to overwrite --out %s: the file appeared while inference was running; "
                "existing predictions were preserved" % out_path
            )
        os.replace(str(temp_path), str(out_path))
    except BaseException:
        try:
            handle.close()
        except Exception:
            pass
        try:
            temp_path.unlink()
        except OSError:
            pass
        raise
    if progress:
        print("[infer] done written=%d output=%s" % (written, out_path.name), flush=True)
    return written


def parse_strategies(value):
    strategies = [part.strip() for part in value.split(",") if part.strip()]
    if not strategies:
        raise ValueError("at least one strategy is required")
    for strategy in strategies:
        if strategy not in STRATEGIES:
            raise ValueError("unknown strategy %r" % (strategy,))
    if len(set(strategies)) != len(strategies):
        raise ValueError("duplicate strategy in %r" % (value,))
    return strategies
