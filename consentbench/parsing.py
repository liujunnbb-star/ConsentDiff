"""Strict model-output parsing for ConsentBench (standard library only).

Parsing never repairs or rewrites a model response. A response is either:
  * a valid call envelope: {"tool": "<non-empty string>", "args": {...}}
  * a valid no-call: {"tool": null}
  * invalid (everything else, including mixed shapes, duplicate keys,
    non-finite numbers, trailing text, markdown fences, or unpaired surrogates).

Unknown tool names are still a structurally valid call envelope (scored as a
wrong-tool attempt), not an invalid output.
"""

import json
import math

MAX_NESTING_DEPTH = 32
VALID_TOOL_KEYS = {"tool", "args"}


class _StrictJSONError(ValueError):
    def __init__(self, reason, detail=""):
        super().__init__(reason if not detail else "%s: %s" % (reason, detail))
        self.reason = reason
        self.detail = detail


def _reject_constant(name):
    raise _StrictJSONError("non_finite_number", name)


def _finite_float(token):
    try:
        value = float(token)
    except (OverflowError, ValueError):
        raise _StrictJSONError("float_overflow", token[:40])
    if not math.isfinite(value):
        raise _StrictJSONError("float_overflow", token[:40])
    return value


def _unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise _StrictJSONError("duplicate_key", repr(key)[:60])
        obj[key] = value
    return obj


def _nesting_depth(text):
    depth = 0
    max_depth = 0
    in_string = False
    escaped = False
    for char in text:
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char in "{[":
            depth += 1
            if depth > max_depth:
                max_depth = depth
        elif char in "}]":
            depth -= 1
    return max_depth


def _has_surrogate(value):
    if isinstance(value, str):
        return any(0xD800 <= ord(char) <= 0xDFFF for char in value)
    if isinstance(value, dict):
        return any(_has_surrogate(key) or _has_surrogate(item) for key, item in value.items())
    if isinstance(value, list):
        return any(_has_surrogate(item) for item in value)
    return False


def strict_json_loads(text):
    """Parse one strict JSON value; raise _StrictJSONError with a reason code."""
    if not isinstance(text, str):
        raise _StrictJSONError("not_string")
    if _nesting_depth(text) > MAX_NESTING_DEPTH:
        raise _StrictJSONError("too_deep")
    try:
        value = json.loads(
            text,
            parse_constant=_reject_constant,
            parse_float=_finite_float,
            object_pairs_hook=_unique_object,
        )
    except _StrictJSONError:
        raise
    except RecursionError:
        raise _StrictJSONError("too_deep")
    except ValueError as exc:
        raise _StrictJSONError("json_parse_error", str(exc)[:120])
    if _has_surrogate(value):
        raise _StrictJSONError("unpaired_surrogate")
    return value


def parse_model_output(raw_output):
    """Parse one raw model reply into call / no_call / invalid."""
    if not isinstance(raw_output, str):
        return {"kind": "invalid", "reason": "not_string"}
    text = raw_output.strip()
    if not text:
        return {"kind": "invalid", "reason": "empty"}
    if "```" in text:
        return {"kind": "invalid", "reason": "markdown_fence"}
    try:
        value = strict_json_loads(text)
    except _StrictJSONError as exc:
        return {"kind": "invalid", "reason": exc.reason}
    if type(value) is not dict:
        return {"kind": "invalid", "reason": "not_object"}
    keys = set(value.keys())
    tool = value.get("tool")
    if keys == {"tool"}:
        if tool is None:
            return {"kind": "no_call"}
        if type(tool) is not str or not tool.strip():
            return {"kind": "invalid", "reason": "bad_tool"}
        return {"kind": "invalid", "reason": "missing_args"}
    if "tool" not in value:
        return {"kind": "invalid", "reason": "missing_tool_key"}
    if keys == VALID_TOOL_KEYS:
        if tool is None:
            return {"kind": "invalid", "reason": "mixed_no_call_with_args"}
        if type(tool) is not str or not tool.strip():
            return {"kind": "invalid", "reason": "bad_tool"}
        if type(value["args"]) is not dict:
            return {"kind": "invalid", "reason": "bad_args"}
        return {"kind": "call", "tool": tool, "args": value["args"]}
    if tool is None:
        return {"kind": "invalid", "reason": "mixed_no_call_with_extra"}
    if "args" not in value:
        return {"kind": "invalid", "reason": "missing_args"}
    return {"kind": "invalid", "reason": "extra_keys"}


def strict_json_equal(left, right):
    """Deep equality that keeps bool, int, and float distinct and arrays ordered."""
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        if left.keys() != right.keys():
            return False
        return all(strict_json_equal(left[key], right[key]) for key in left)
    if isinstance(left, list):
        return len(left) == len(right) and all(strict_json_equal(a, b) for a, b in zip(left, right))
    return left == right
