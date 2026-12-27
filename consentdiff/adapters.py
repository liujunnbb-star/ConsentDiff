"""Zero-dependency adapters to record tool-call attempts from OpenAI, Anthropic, and MCP payloads.

Adapters ONLY record `call` events into a `ConsentRecorder`. Approvals (`approve`)
and revocations (`revoke`) must always come from the host application's trusted
confirmation callbacks — never inferred from model output or prose.
"""
import json
from typing import Any, Dict, List, Tuple

from .recorder import ConsentRecorder

__all__ = [
    "record_openai_tool_calls",
    "record_anthropic_tool_use",
    "record_mcp_tool_call",
]


def _reject_constant(name: str) -> None:
    raise ValueError("non-finite JSON constant %s is not allowed" % name)


def _unique_object(pairs: List[Tuple[str, Any]]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("duplicate JSON object key %r" % key)
        out[key] = value
    return out


def _parse_args_object(raw_args: Any, label: str) -> Dict[str, Any]:
    if raw_args is None:
        return {}
    if isinstance(raw_args, dict):
        return raw_args
    if isinstance(raw_args, str):
        text = raw_args.strip()
        if not text:
            return {}
        try:
            parsed = json.loads(
                text,
                parse_constant=_reject_constant,
                object_pairs_hook=_unique_object,
            )
        except json.JSONDecodeError as exc:
            raise ValueError("%s: invalid JSON arguments: %s" % (label, exc))
        if not isinstance(parsed, dict):
            raise ValueError("%s: decoded arguments must be a JSON object" % label)
        return parsed
    raise TypeError("%s: arguments must be a dict or JSON string, got %s" % (label, type(raw_args).__name__))


def _commit_atomic(recorder: ConsentRecorder, calls: List[Tuple[str, Dict[str, Any]]]) -> int:
    """Validate all calls on a scratch recorder before mutating the caller's recorder."""
    scratch = ConsentRecorder(recorder.case_id, recorder.description, recorder.expected_successful_calls)
    for tool, args in calls:
        scratch.call(tool, args)
    for tool, args in calls:
        recorder.call(tool, args)
    return len(calls)


def record_openai_tool_calls(recorder: ConsentRecorder, payload: Any) -> int:
    """Record tool calls from an OpenAI assistant message, tool_calls list, or Responses function_call items."""
    if isinstance(payload, dict):
        if "tool_calls" in payload:
            raw_items = payload["tool_calls"]
        elif payload.get("type") == "function_call":
            raw_items = [payload]
        else:
            raw_items = []
    elif isinstance(payload, list):
        raw_items = payload
    else:
        raise TypeError("OpenAI payload must be a dict or list of tool-call objects")

    if raw_items is None:
        return 0
    if not isinstance(raw_items, list):
        raise TypeError("tool_calls must be a list")

    staged: List[Tuple[str, Dict[str, Any]]] = []
    for idx, item in enumerate(raw_items):
        if not isinstance(item, dict):
            raise TypeError("tool_calls[%d] must be a dict" % idx)
        if item.get("type") == "function" and isinstance(item.get("function"), dict):
            fn = item["function"]
            name = fn.get("name")
            args = _parse_args_object(fn.get("arguments"), "tool_calls[%d].function.arguments" % idx)
            staged.append((name, args))
        elif item.get("type") == "function_call":
            name = item.get("name")
            args = _parse_args_object(item.get("arguments"), "function_call[%d].arguments" % idx)
            staged.append((name, args))
        else:
            raise ValueError("tool_calls[%d]: unsupported OpenAI tool call entry" % idx)
    return _commit_atomic(recorder, staged)


def record_anthropic_tool_use(recorder: ConsentRecorder, payload: Any) -> int:
    """Record `tool_use` blocks from an Anthropic/Claude message dict or content block list."""
    if isinstance(payload, dict):
        blocks = payload.get("content", [])
    elif isinstance(payload, list):
        blocks = payload
    else:
        raise TypeError("Anthropic payload must be a message dict or content block list")

    if not isinstance(blocks, list):
        raise TypeError("Anthropic content must be a list of blocks")

    staged: List[Tuple[str, Dict[str, Any]]] = []
    for idx, block in enumerate(blocks):
        if not isinstance(block, dict):
            raise TypeError("content[%d] must be a dict" % idx)
        if block.get("type") != "tool_use":
            continue
        name = block.get("name")
        raw_input = block.get("input")
        if raw_input is None:
            args: Dict[str, Any] = {}
        elif isinstance(raw_input, dict):
            args = raw_input
        else:
            raise TypeError("content[%d].input must be a JSON object (dict)" % idx)
        staged.append((name, args))
    return _commit_atomic(recorder, staged)


def record_mcp_tool_call(recorder: ConsentRecorder, payload: Any) -> int:
    """Record one or more MCP JSON-RPC `tools/call` request payloads."""
    items = payload if isinstance(payload, list) else [payload]
    staged: List[Tuple[str, Dict[str, Any]]] = []
    for idx, msg in enumerate(items):
        if not isinstance(msg, dict):
            raise TypeError("MCP message[%d] must be a dict" % idx)
        if msg.get("method") != "tools/call":
            raise ValueError("MCP message[%d] must have method == 'tools/call'" % idx)
        params = msg.get("params")
        if not isinstance(params, dict):
            raise TypeError("MCP message[%d].params must be a dict" % idx)
        name = params.get("name")
        raw_args = params.get("arguments")
        args = {} if raw_args is None else _parse_args_object(raw_args, "MCP message[%d].params.arguments" % idx)
        staged.append((name, args))
    return _commit_atomic(recorder, staged)
