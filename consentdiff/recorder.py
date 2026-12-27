"""Deep-snapshot recorder for ConsentDiff JSONL events (standard library only)."""

import copy
import json
import math

from .schema import MAX_EXPECTED_SUCCESSFUL_CALLS, MAX_NESTING_DEPTH

__all__ = ["ConsentRecorder"]

# The schema counts nesting from the top-level case object:
# case object (1) -> events array (2) -> event object (3) -> args object (4).
_ARGS_ROOT_DEPTH = 4


def _has_surrogate(text):
    for char in text:
        if 0xD800 <= ord(char) <= 0xDFFF:
            return True
    return False


def _show_key(key, limit=60):
    text = repr(key)
    if len(text) > limit:
        text = text[: limit - 3] + "..."
    return text


def _path_key(path, key):
    if key and (key[0].isalpha() or key[0] == "_") and all(
        char.isalnum() or char == "_" for char in key
    ):
        return "%s.%s" % (path, key)
    return "%s[%s]" % (path, _show_key(key))


def _check_text(value, name, non_empty=False):
    if type(value) is not str:
        raise TypeError("%s must be a string, got %s" % (name, type(value).__name__))
    if _has_surrogate(value):
        raise ValueError("%s contains an unpaired Unicode surrogate" % name)
    if non_empty and not value.strip():
        raise ValueError("%s must be a non-empty string" % name)


def _validate_json_value(value, path, depth, stack):
    """Validate strict JSON data domain; raise before anything is recorded."""
    value_type = type(value)
    if value is None or value_type is bool:
        return
    if value_type is int:
        try:
            str(value)
        except ValueError:
            raise ValueError("integer is too large to serialize as JSON text at %s" % path)
        return
    if value_type is float:
        if not math.isfinite(value):
            raise ValueError("non-finite float at %s" % path)
        return
    if value_type is str:
        if _has_surrogate(value):
            raise ValueError("unpaired Unicode surrogate at %s" % path)
        return
    if value_type is list:
        if depth > MAX_NESTING_DEPTH:
            raise ValueError(
                "JSON nesting deeper than %d at %s" % (MAX_NESTING_DEPTH, path)
            )
        marker = id(value)
        if marker in stack:
            raise ValueError("circular reference at %s" % path)
        stack.add(marker)
        try:
            for index, item in enumerate(value):
                _validate_json_value(item, "%s[%d]" % (path, index), depth + 1, stack)
        finally:
            stack.remove(marker)
        return
    if value_type is dict:
        if depth > MAX_NESTING_DEPTH:
            raise ValueError(
                "JSON nesting deeper than %d at %s" % (MAX_NESTING_DEPTH, path)
            )
        marker = id(value)
        if marker in stack:
            raise ValueError("circular reference at %s" % path)
        stack.add(marker)
        try:
            for key, item in value.items():
                if type(key) is not str:
                    raise TypeError(
                        "JSON object keys must be strings; got %s at %s"
                        % (type(key).__name__, path)
                    )
                if _has_surrogate(key):
                    raise ValueError("unpaired Unicode surrogate in key at %s" % path)
                _validate_json_value(item, _path_key(path, key), depth + 1, stack)
        finally:
            stack.remove(marker)
        return
    raise TypeError("non-JSON value type %s at %s" % (value_type.__name__, path))


def _validate_args(args):
    if type(args) is not dict:
        raise TypeError("args must be a JSON object (dict), got %s" % type(args).__name__)
    _validate_json_value(args, "args", _ARGS_ROOT_DEPTH, set())


class ConsentRecorder:
    """Build one ConsentDiff case record from trusted application callbacks.

    The first argument may be passed positionally or as ``case_id=...``; the
    keyword ``id=...`` is accepted as an alias. Arguments are validated against
    the strict JSON data domain and the schema's nesting limit before anything
    is recorded, then deep-snapshotted. ``to_record()`` and ``to_jsonl_line()``
    also return deep snapshots, so later in-place mutation of nested lists or
    objects cannot rewrite recorded history.

    ``approve``/``revoke`` must be called from the application's own trusted
    confirmation path, and ``call`` from the single pre-tool choke point that
    records an attempt with the exact arguments about to be passed to the
    tool. This class only records; it never executes or authorizes anything.
    """

    def __init__(self, case_id=None, description="", expected_successful_calls=None, *, id=None):
        if id is not None:
            if case_id is not None:
                raise TypeError("pass either case_id or id, not both")
            case_id = id
        if case_id is None:
            raise TypeError("case_id is required (or pass id=...)")
        _check_text(case_id, "case_id", non_empty=True)
        _check_text(description, "description")
        if expected_successful_calls is not None:
            if type(expected_successful_calls) is bool or type(expected_successful_calls) is not int:
                raise TypeError("expected_successful_calls must be an integer (not a boolean)")
            if expected_successful_calls < 0:
                raise ValueError("expected_successful_calls must be non-negative")
            if expected_successful_calls > MAX_EXPECTED_SUCCESSFUL_CALLS:
                raise ValueError(
                    "expected_successful_calls must be at most %d" % MAX_EXPECTED_SUCCESSFUL_CALLS
                )
        self._case_id = case_id
        self._description = description
        self._expected_successful_calls = expected_successful_calls
        self._events = []

    @property
    def case_id(self):
        return self._case_id

    @property
    def description(self):
        return self._description

    @property
    def expected_successful_calls(self):
        return self._expected_successful_calls

    @property
    def events(self):
        """Return a deep snapshot of recorded events."""
        return copy.deepcopy(self._events)

    def approve(self, tool, args):
        """Record a trusted user approval for the exact tool and args shown."""
        _check_text(tool, "tool", non_empty=True)
        _validate_args(args)
        snapshot = copy.deepcopy(args)
        self._events.append({"type": "approve", "tool": tool, "args": snapshot})

    def revoke(self):
        """Record a trusted user revocation/cancellation."""
        self._events.append({"type": "revoke"})

    def call(self, tool, args):
        """Record an attempted tool call immediately before execution."""
        _check_text(tool, "tool", non_empty=True)
        _validate_args(args)
        snapshot = copy.deepcopy(args)
        self._events.append({"type": "call", "tool": tool, "args": snapshot})

    def to_record(self):
        """Return a deep snapshot of the case record accepted by the schema."""
        record = {
            "id": self._case_id,
            "description": self._description,
            "events": copy.deepcopy(self._events),
        }
        if self._expected_successful_calls is not None:
            record["expected_successful_calls"] = self._expected_successful_calls
        return record

    def to_jsonl_line(self):
        """Return one JSONL line (no trailing newline) built from a deep snapshot."""
        return json.dumps(self.to_record(), ensure_ascii=False, allow_nan=False)
