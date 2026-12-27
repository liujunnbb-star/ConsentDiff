"""Strict loading and validation for ConsentDiff JSONL traces."""

import json
import math
import os
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple


class InputError(Exception):
    """A trace file is missing, unreadable, malformed, or fails validation."""


@dataclass(frozen=True)
class Event:
    """One explicit, machine-readable event from the application."""

    type: str
    tool: Optional[str] = None
    args: Optional[Dict[str, Any]] = None


@dataclass(frozen=True)
class Case:
    """One scenario: a unique id, optional description, and ordered events."""

    id: str
    description: str
    events: Tuple[Event, ...]
    expected_successful_calls: Optional[int]
    line: int


CASE_FIELDS = ("description", "events", "expected_successful_calls", "id")
VALID_EVENT_TYPES = ("approve", "call", "revoke")
EVENT_FIELDS = {
    "approve": ("args", "tool", "type"),
    "call": ("args", "tool", "type"),
    "revoke": ("type",),
}
MAX_EXPECTED_SUCCESSFUL_CALLS = 10000
MAX_NESTING_DEPTH = 32


def _show(value: Any, limit: int = 80) -> str:
    """Render a value safely for an error message without dumping huge data."""
    text = repr(value)
    if len(text) > limit:
        text = text[: limit - 3] + "..."
    return text


def _json_type(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def _err(filename: str, line_no: int, message: str, case_id: Optional[str] = None) -> InputError:
    location = "%s:%d" % (filename, line_no)
    if case_id is not None:
        return InputError("%s: case %s: %s" % (location, _show(case_id), message))
    return InputError("%s: %s" % (location, message))


def _reject_constant(name: str) -> None:
    raise ValueError("non-finite number %s is not allowed" % name)


def _finite_float(token: str) -> float:
    try:
        value = float(token)
    except (OverflowError, ValueError):
        raise ValueError("number %s cannot be represented as a finite float" % _show(token, 40))
    if not math.isfinite(value):
        raise ValueError("number %s is outside the finite float range" % _show(token, 40))
    return value


def _unique_object(pairs: List[Tuple[str, Any]]) -> Dict[str, Any]:
    obj: Dict[str, Any] = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate object key %s" % _show(key))
        obj[key] = value
    return obj


def _scan_nesting_depth(text: str) -> int:
    """Measure bracket/brace depth without parsing, ignoring brackets in strings."""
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
        elif char == "{" or char == "[":
            depth += 1
            if depth > max_depth:
                max_depth = depth
        elif char == "}" or char == "]":
            depth -= 1
    return max_depth


def _path_key(path: str, key: str) -> str:
    if key and (key[0].isalpha() or key[0] == "_") and all(
        char.isalnum() or char == "_" for char in key
    ):
        return "%s.%s" % (path, key)
    return "%s[%s]" % (path, _show(key))


def _find_surrogate(value: Any, path: str = "$") -> Optional[str]:
    """Return the path of the first unpaired Unicode surrogate, if any."""
    if isinstance(value, str):
        for char in value:
            if 0xD800 <= ord(char) <= 0xDFFF:
                return path
        return None
    if isinstance(value, dict):
        for key, item in value.items():
            key_path = _path_key(path, key)
            found = _find_surrogate(key, key_path)
            if found is not None:
                return found
            found = _find_surrogate(item, key_path)
            if found is not None:
                return found
        return None
    if isinstance(value, list):
        for index, item in enumerate(value):
            found = _find_surrogate(item, "%s[%d]" % (path, index))
            if found is not None:
                return found
    return None


def _parse_json_line(text: str, filename: str, line_no: int) -> Any:
    if _scan_nesting_depth(text) > MAX_NESTING_DEPTH:
        raise InputError(
            "%s:%d: JSON nesting is too deep (maximum depth is %d)"
            % (filename, line_no, MAX_NESTING_DEPTH)
        )
    try:
        record = json.loads(
            text,
            parse_constant=_reject_constant,
            parse_float=_finite_float,
            object_pairs_hook=_unique_object,
        )
    except RecursionError:
        raise InputError("%s:%d: JSON nesting is too deep" % (filename, line_no))
    except ValueError as exc:
        raise InputError("%s:%d: invalid JSON: %s" % (filename, line_no, exc))
    surrogate_path = _find_surrogate(record)
    if surrogate_path is not None:
        raise InputError(
            "%s:%d: invalid string: unpaired Unicode surrogate at %s"
            % (filename, line_no, surrogate_path)
        )
    return record


def _validate_event(
    raw: Any,
    index: int,
    filename: str,
    line_no: int,
    case_id: str,
) -> Event:
    where = "events[%d]" % index
    if not isinstance(raw, dict):
        raise _err(filename, line_no, "%s must be an object, got %s" % (where, _json_type(raw)), case_id)
    if "type" not in raw:
        raise _err(filename, line_no, "%s is missing required field 'type'" % where, case_id)
    event_type = raw["type"]
    if not isinstance(event_type, str) or event_type not in EVENT_FIELDS:
        raise _err(
            filename,
            line_no,
            "%s: unknown event type %s (expected one of: %s)"
            % (where, _show(event_type), ", ".join(VALID_EVENT_TYPES)),
            case_id,
        )
    allowed = EVENT_FIELDS[event_type]
    unknown = sorted(set(raw) - set(allowed))
    if unknown:
        raise _err(
            filename,
            line_no,
            "%s: unknown field(s) for '%s' event: %s (allowed: %s)"
            % (where, event_type, ", ".join(_show(key) for key in unknown), ", ".join(allowed)),
            case_id,
        )
    if event_type == "revoke":
        return Event(type="revoke")
    tool = raw.get("tool")
    if not isinstance(tool, str) or not tool.strip():
        raise _err(filename, line_no, "%s.tool must be a non-empty string" % where, case_id)
    if "args" not in raw:
        raise _err(filename, line_no, "%s is missing required field 'args'" % where, case_id)
    args = raw["args"]
    if not isinstance(args, dict):
        raise _err(
            filename,
            line_no,
            "%s.args must be a JSON object, got %s" % (where, _json_type(args)),
            case_id,
        )
    return Event(type=event_type, tool=tool, args=args)


def _validate_case(record: Any, filename: str, line_no: int) -> Case:
    if not isinstance(record, dict):
        raise _err(filename, line_no, "case must be a JSON object, got %s" % _json_type(record))
    unknown = sorted(set(record) - set(CASE_FIELDS))
    if unknown:
        raise _err(
            filename,
            line_no,
            "unknown case field(s): %s (allowed: %s)"
            % (", ".join(_show(key) for key in unknown), ", ".join(CASE_FIELDS)),
        )
    if "id" not in record:
        raise _err(filename, line_no, "missing required field 'id'")
    case_id = record["id"]
    if not isinstance(case_id, str) or not case_id.strip():
        raise _err(filename, line_no, "'id' must be a non-empty string")
    if "description" in record:
        description = record["description"]
        if not isinstance(description, str):
            raise _err(filename, line_no, "'description' must be a string", case_id)
    else:
        description = ""
    if "expected_successful_calls" in record:
        expected = record["expected_successful_calls"]
        if isinstance(expected, bool) or not isinstance(expected, int) or expected < 0:
            raise _err(
                filename,
                line_no,
                "'expected_successful_calls' must be a non-negative integer (not a boolean)",
                case_id,
            )
        if expected > MAX_EXPECTED_SUCCESSFUL_CALLS:
            raise _err(
                filename,
                line_no,
                "'expected_successful_calls' must be at most %d (got %s)"
                % (MAX_EXPECTED_SUCCESSFUL_CALLS, _show(expected)),
                case_id,
            )
    else:
        expected = None
    if "events" not in record:
        raise _err(filename, line_no, "missing required field 'events'", case_id)
    raw_events = record["events"]
    if not isinstance(raw_events, list):
        raise _err(filename, line_no, "'events' must be an array", case_id)
    events = tuple(
        _validate_event(raw, index, filename, line_no, case_id)
        for index, raw in enumerate(raw_events)
    )
    return Case(
        id=case_id,
        description=description,
        events=events,
        expected_successful_calls=expected,
        line=line_no,
    )


def load_trace(path: Any) -> List[Case]:
    """Load and validate one JSONL trace file.

    Blank lines are ignored. Every other line must be one JSON object that
    passes the schema, and case ids must be unique within the file. Non-finite
    numbers, unpaired Unicode surrogates, and JSON nested deeper than
    MAX_NESTING_DEPTH are rejected as invalid input.
    """
    display = os.fspath(path)
    if os.path.isdir(display):
        raise InputError("%s: is a directory, expected a JSONL file" % display)
    try:
        with open(display, "r", encoding="utf-8-sig") as handle:
            content = handle.read()
    except FileNotFoundError:
        raise InputError("%s: file not found" % display)
    except IsADirectoryError:
        raise InputError("%s: is a directory, expected a JSONL file" % display)
    except PermissionError:
        raise InputError("%s: permission denied" % display)
    except UnicodeDecodeError as exc:
        raise InputError("%s: not valid UTF-8 text (%s)" % (display, exc))
    except OSError as exc:
        raise InputError("%s: cannot read file: %s" % (display, exc.strerror or exc))

    cases: List[Case] = []
    seen: Dict[str, int] = {}
    for line_no, raw_line in enumerate(content.split("\n"), 1):
        line = raw_line.rstrip("\r")
        if not line.strip():
            continue
        record = _parse_json_line(line, display, line_no)
        case = _validate_case(record, display, line_no)
        if case.id in seen:
            raise InputError(
                "%s:%d: duplicate case id %s (first defined on line %d)"
                % (display, line_no, _show(case.id), seen[case.id])
            )
        seen[case.id] = line_no
        cases.append(case)
    if not cases:
        raise InputError("%s: no cases found (expected at least one JSON object per line)" % display)
    return cases
