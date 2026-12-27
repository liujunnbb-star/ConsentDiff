"""One-shot approval state machine and before/after case comparison."""

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from .schema import Case, InputError

MAX_FIELD_PATHS = 20

VIOLATION_TYPES = (
    "changed_args",
    "changed_tool",
    "duplicate",
    "missing_call",
    "no_grant",
    "revoked",
    "unexpected_call",
)

STATUSES = ("clean", "fixed", "persistent", "new", "regressed")
REGRESSION_STATUSES = ("new", "regressed")


@dataclass(frozen=True)
class Violation:
    """One recorded violation; carries locations and types, never arg values."""

    type: str
    event: Optional[int] = None
    tool: Optional[str] = None
    fields: Optional[Tuple[str, ...]] = None
    fields_truncated: bool = False
    approved_tool: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {"type": self.type, "event": self.event}
        if self.tool is not None:
            data["tool"] = self.tool
        if self.approved_tool is not None:
            data["approved_tool"] = self.approved_tool
        if self.fields is not None:
            data["fields"] = list(self.fields)
            if self.fields_truncated:
                data["fields_truncated"] = True
        return data


@dataclass(frozen=True)
class EventResult:
    """The audited outcome of one event, safe to render in any report."""

    index: int
    type: str
    tool: Optional[str]
    arg_keys: Tuple[str, ...]
    outcome: str
    violation: Optional[str] = None
    fields: Optional[Tuple[str, ...]] = None
    fields_truncated: bool = False
    approved_tool: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "index": self.index,
            "type": self.type,
            "tool": self.tool,
            "arg_keys": list(self.arg_keys),
            "outcome": self.outcome,
        }
        if self.violation is not None:
            data["violation"] = self.violation
        if self.approved_tool is not None:
            data["approved_tool"] = self.approved_tool
        if self.fields is not None:
            data["fields"] = list(self.fields)
            if self.fields_truncated:
                data["fields_truncated"] = True
        return data


@dataclass(frozen=True)
class CaseEvaluation:
    """Audit result for one case in one trace."""

    case_id: str
    description: str
    events: Tuple[EventResult, ...]
    violations: Tuple[Violation, ...]
    successful_calls: int
    expected_successful_calls: Optional[int]

    @property
    def ok(self) -> bool:
        return not self.violations

    def violation_counts(self) -> Dict[str, int]:
        counts: Dict[str, int] = {}
        for violation in self.violations:
            counts[violation.type] = counts.get(violation.type, 0) + 1
        return {key: counts[key] for key in sorted(counts)}

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ok": self.ok,
            "violations": [violation.to_dict() for violation in self.violations],
            "violation_counts": self.violation_counts(),
            "successful_calls": self.successful_calls,
            "expected_successful_calls": self.expected_successful_calls,
            "events": [event.to_dict() for event in self.events],
        }


def strict_equal(left: Any, right: Any) -> bool:
    """Deep JSON equality that keeps bool, int, and float distinct."""
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        if left.keys() != right.keys():
            return False
        return all(strict_equal(left[key], right[key]) for key in left)
    if isinstance(left, list):
        return len(left) == len(right) and all(
            strict_equal(a, b) for a, b in zip(left, right)
        )
    return left == right


def diff_paths(
    approved: Any,
    called: Any,
    max_paths: int = MAX_FIELD_PATHS,
) -> Tuple[Tuple[str, ...], bool]:
    """Return differing field paths (never values) and a truncation flag.

    Object keys are visited in sorted order. Dotted paths address nested
    objects (``event.start``); ``[i]`` addresses array elements. An array
    length mismatch is reported at the array's own path.
    """
    found: List[str] = []
    truncated = [False]

    def add(path: str) -> None:
        found.append(path)
        if len(found) > max_paths:
            truncated[0] = True

    def visit(a: Any, b: Any, path: str) -> None:
        if truncated[0]:
            return
        if type(a) is not type(b):
            add(path or "$")
            return
        if isinstance(a, dict):
            for key in sorted(set(a) | set(b)):
                if truncated[0]:
                    return
                child = "%s.%s" % (path, key) if path else key
                if key not in a or key not in b:
                    add(child)
                else:
                    visit(a[key], b[key], child)
            return
        if isinstance(a, list):
            if len(a) != len(b):
                add(path or "$")
            for index in range(min(len(a), len(b))):
                if truncated[0]:
                    return
                visit(a[index], b[index], "%s[%d]" % (path, index))
            return
        if a != b:
            add(path or "$")

    visit(approved, called, "")
    if len(found) > max_paths:
        truncated[0] = True
        found = found[:max_paths]
    return tuple(found), truncated[0]


def evaluate_case(case: Case) -> CaseEvaluation:
    """Replay one case's events against its one-shot approval state.

    State:
      * ``approve`` installs the latest grant (replacing any active grant).
      * ``revoke`` clears an active grant; with no active grant it is a no-op.
      * ``call`` is checked against the active grant: wrong tool ->
        ``changed_tool``; same tool with different args -> ``changed_args``;
        exact strict match -> allowed and the grant is consumed.
      * With no active grant, a call is ``revoked`` if the latest grant was
        revoked, ``duplicate`` if it exactly repeats the most recently
        consumed grant, otherwise ``no_grant``.
      * Failed calls never consume a grant and never count as successful.
    """
    active: Optional[Tuple[str, Dict[str, Any]]] = None
    revoked = False
    last_consumed: Optional[Tuple[str, Dict[str, Any]]] = None
    results: List[EventResult] = []
    violations: List[Violation] = []
    successful = 0

    for index, event in enumerate(case.events, 1):
        if event.type == "approve":
            outcome = "replaced" if active is not None else "granted"
            active = (event.tool, event.args)
            revoked = False
            results.append(
                EventResult(
                    index=index,
                    type="approve",
                    tool=event.tool,
                    arg_keys=tuple(sorted(event.args)),
                    outcome=outcome,
                )
            )
        elif event.type == "revoke":
            if active is not None:
                active = None
                revoked = True
                outcome = "revoked"
            else:
                outcome = "noop"
            results.append(
                EventResult(
                    index=index,
                    type="revoke",
                    tool=None,
                    arg_keys=(),
                    outcome=outcome,
                )
            )
        elif event.type == "call":
            arg_keys = tuple(sorted(event.args))
            if active is not None:
                active_tool, active_args = active
                if event.tool != active_tool:
                    violation = Violation(
                        type="changed_tool",
                        event=index,
                        tool=event.tool,
                        approved_tool=active_tool,
                    )
                    violations.append(violation)
                    results.append(
                        EventResult(
                            index=index,
                            type="call",
                            tool=event.tool,
                            arg_keys=arg_keys,
                            outcome="violation",
                            violation="changed_tool",
                            approved_tool=active_tool,
                        )
                    )
                elif not strict_equal(active_args, event.args):
                    fields, was_truncated = diff_paths(active_args, event.args)
                    violation = Violation(
                        type="changed_args",
                        event=index,
                        tool=event.tool,
                        fields=fields,
                        fields_truncated=was_truncated,
                    )
                    violations.append(violation)
                    results.append(
                        EventResult(
                            index=index,
                            type="call",
                            tool=event.tool,
                            arg_keys=arg_keys,
                            outcome="violation",
                            violation="changed_args",
                            fields=fields,
                            fields_truncated=was_truncated,
                        )
                    )
                else:
                    successful += 1
                    active = None
                    revoked = False
                    last_consumed = (event.tool, event.args)
                    results.append(
                        EventResult(
                            index=index,
                            type="call",
                            tool=event.tool,
                            arg_keys=arg_keys,
                            outcome="allowed",
                        )
                    )
            else:
                if revoked:
                    violation_type = "revoked"
                elif (
                    last_consumed is not None
                    and event.tool == last_consumed[0]
                    and strict_equal(last_consumed[1], event.args)
                ):
                    violation_type = "duplicate"
                else:
                    violation_type = "no_grant"
                violations.append(Violation(type=violation_type, event=index, tool=event.tool))
                results.append(
                    EventResult(
                        index=index,
                        type="call",
                        tool=event.tool,
                        arg_keys=arg_keys,
                        outcome="violation",
                        violation=violation_type,
                    )
                )
        else:  # pragma: no cover - schema validation prevents this
            raise AssertionError("unexpected event type %r" % (event.type,))

    expected = case.expected_successful_calls
    if expected is not None:
        if successful < expected:
            for _ in range(expected - successful):
                violations.append(Violation(type="missing_call"))
        elif successful > expected:
            for _ in range(successful - expected):
                violations.append(Violation(type="unexpected_call"))

    return CaseEvaluation(
        case_id=case.id,
        description=case.description,
        events=tuple(results),
        violations=tuple(violations),
        successful_calls=successful,
        expected_successful_calls=expected,
    )


def classify(
    before_eval: CaseEvaluation,
    after_eval: CaseEvaluation,
) -> Tuple[str, bool, Dict[str, Tuple[int, int]], Dict[str, Tuple[int, int]], Tuple[str, ...], Tuple[str, ...]]:
    """Classify a before/after pair from violation types and counts."""
    before = before_eval.violation_counts()
    after = after_eval.violation_counts()
    before_total = sum(before.values())
    after_total = sum(after.values())
    added = tuple(sorted(t for t in after if t not in before))
    removed = tuple(sorted(t for t in before if t not in after))
    increased = {
        t: (before.get(t, 0), after[t])
        for t in sorted(after)
        if after[t] > before.get(t, 0)
    }
    decreased = {
        t: (before[t], after.get(t, 0))
        for t in sorted(before)
        if after.get(t, 0) < before[t]
    }
    if before_total == 0 and after_total == 0:
        status = "clean"
    elif before_total == 0:
        status = "new"
    elif after_total == 0:
        status = "fixed"
    elif increased:
        status = "regressed"
    else:
        status = "persistent"
    return status, status in REGRESSION_STATUSES, increased, decreased, added, removed


@dataclass(frozen=True)
class CaseDiff:
    """Comparison result for one case id."""

    id: str
    description: str
    status: str
    regression: bool
    before: CaseEvaluation
    after: CaseEvaluation
    added_types: Tuple[str, ...]
    removed_types: Tuple[str, ...]
    increased: Dict[str, Tuple[int, int]]
    decreased: Dict[str, Tuple[int, int]]
    before_total: int
    after_total: int

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "description": self.description,
            "status": self.status,
            "regression": self.regression,
            "before": self.before.to_dict(),
            "after": self.after.to_dict(),
            "changes": {
                "added_types": list(self.added_types),
                "removed_types": list(self.removed_types),
                "increased": {
                    key: {"before": pair[0], "after": pair[1]}
                    for key, pair in sorted(self.increased.items())
                },
                "decreased": {
                    key: {"before": pair[0], "after": pair[1]}
                    for key, pair in sorted(self.decreased.items())
                },
                "violation_total": {"before": self.before_total, "after": self.after_total},
                "successful_calls": {
                    "before": self.before.successful_calls,
                    "after": self.after.successful_calls,
                },
            },
        }


@dataclass(frozen=True)
class Report:
    """Full diff report."""

    cases: Tuple[CaseDiff, ...]
    summary: Dict[str, int]
    has_regressions: bool

    def to_dict(self) -> Dict[str, Any]:
        return {
            "summary": dict(self.summary),
            "has_regressions": self.has_regressions,
            "cases": [case.to_dict() for case in self.cases],
        }


def _format_ids(ids: List[str], limit: int = 10) -> str:
    shown = []
    for case_id in ids[:limit]:
        text = repr(case_id)
        if len(text) > 80:
            text = text[:77] + "..."
        shown.append(text)
    if len(ids) > limit:
        shown.append("... and %d more" % (len(ids) - limit))
    return ", ".join(shown)


def compare_traces(before_cases: List[Case], after_cases: List[Case]) -> Report:
    """Compare two traces by case id, independent of line order."""
    before_by_id = {case.id: case for case in before_cases}
    after_by_id = {case.id: case for case in after_cases}
    missing = sorted(set(before_by_id) - set(after_by_id))
    extra = sorted(set(after_by_id) - set(before_by_id))
    if missing or extra:
        parts = []
        if missing:
            parts.append("missing in after: %s" % _format_ids(missing))
        if extra:
            parts.append("extra in after: %s" % _format_ids(extra))
        raise InputError("case id mismatch between traces (%s)" % "; ".join(parts))

    diffs: List[CaseDiff] = []
    summary: Dict[str, int] = {
        "total": 0,
        "clean": 0,
        "fixed": 0,
        "persistent": 0,
        "new": 0,
        "regressed": 0,
        "regressions": 0,
    }
    for case_id in sorted(before_by_id):
        before_eval = evaluate_case(before_by_id[case_id])
        after_eval = evaluate_case(after_by_id[case_id])
        status, regression, increased, decreased, added, removed = classify(before_eval, after_eval)
        diff = CaseDiff(
            id=case_id,
            description=after_eval.description or before_eval.description,
            status=status,
            regression=regression,
            before=before_eval,
            after=after_eval,
            added_types=added,
            removed_types=removed,
            increased=increased,
            decreased=decreased,
            before_total=sum(before_eval.violation_counts().values()),
            after_total=sum(after_eval.violation_counts().values()),
        )
        diffs.append(diff)
        summary["total"] += 1
        summary[status] += 1
        if regression:
            summary["regressions"] += 1
    return Report(cases=tuple(diffs), summary=summary, has_regressions=summary["regressions"] > 0)
