"""Text, JSON, Markdown, and self-contained offline HTML renderers for reports."""

import html
import json
from typing import Any, Dict, List, Optional, Tuple

from . import __version__
from .engine import CaseDiff, CaseEvaluation, EventResult, Report


def _clean(text: Any) -> str:
    """Make arbitrary text safe for a single terminal line or HTML text node."""
    result = []
    for char in str(text):
        code = ord(char)
        if char in ("\n", "\r", "\t"):
            result.append(" ")
        elif code < 32 or code == 127:
            result.append("?")
        else:
            result.append(char)
    return "".join(result)


def _esc(text: Any) -> str:
    return html.escape(_clean(text), quote=True)


# ---------------------------------------------------------------------------
# Text report
# ---------------------------------------------------------------------------


def _format_side(evaluation: CaseEvaluation) -> str:
    counts = evaluation.violation_counts()
    if counts:
        violations = ", ".join("%s x%d" % (key, counts[key]) for key in sorted(counts))
    else:
        violations = "no violations"
    calls = "successful calls %d" % evaluation.successful_calls
    if evaluation.expected_successful_calls is not None:
        calls += "/%d expected" % evaluation.expected_successful_calls
    return "%s (%s)" % (violations, calls)


def _change_parts(diff: CaseDiff) -> List[str]:
    before_counts = diff.before.violation_counts()
    after_counts = diff.after.violation_counts()
    parts: List[str] = []
    for violation_type in diff.added_types:
        parts.append("added %s (0 -> %d)" % (violation_type, after_counts[violation_type]))
    for violation_type in diff.removed_types:
        parts.append("removed %s (%d -> 0)" % (violation_type, before_counts[violation_type]))
    for violation_type in sorted(diff.increased):
        if violation_type in diff.added_types:
            continue
        before_count, after_count = diff.increased[violation_type]
        parts.append("increased %s (%d -> %d)" % (violation_type, before_count, after_count))
    for violation_type in sorted(diff.decreased):
        if violation_type in diff.removed_types:
            continue
        before_count, after_count = diff.decreased[violation_type]
        parts.append("decreased %s (%d -> %d)" % (violation_type, before_count, after_count))
    before_calls = diff.before.successful_calls
    after_calls = diff.after.successful_calls
    if before_calls != after_calls:
        parts.append("successful calls %d -> %d" % (before_calls, after_calls))
    return parts


def _fallback_change(diff: CaseDiff) -> List[str]:
    if diff.status == "clean":
        return ["unchanged"]
    if diff.status == "persistent":
        return ["no violation-type increase"]
    return []


def _violation_details(side: str, evaluation: CaseEvaluation) -> List[str]:
    lines: List[str] = []
    expectation: Dict[str, int] = {}
    for violation in evaluation.violations:
        if violation.event is None:
            expectation[violation.type] = expectation.get(violation.type, 0) + 1
            continue
        if violation.type == "changed_tool":
            lines.append(
                "    %s step %d: call %s -> changed_tool (approved tool: %s)"
                % (side, violation.event, _clean(violation.tool), _clean(violation.approved_tool))
            )
        elif violation.type == "changed_args":
            fields = ", ".join(_clean(field) for field in violation.fields or ())
            if violation.fields_truncated:
                fields += " (truncated)"
            lines.append(
                "    %s step %d: call %s -> changed_args (fields: %s)"
                % (side, violation.event, _clean(violation.tool), fields)
            )
        else:
            lines.append(
                "    %s step %d: call %s -> %s"
                % (side, violation.event, _clean(violation.tool), violation.type)
            )
    if expectation:
        parts = ", ".join("%s x%d" % (key, expectation[key]) for key in sorted(expectation))
        lines.append(
            "    %s check: %s (expected %s, successful %d)"
            % (side, parts, evaluation.expected_successful_calls, evaluation.successful_calls)
        )
    return lines


def render_text(report: Report, exit_mode: str = "diff") -> str:
    summary = report.summary
    exit_code = 1 if report.has_regressions else 0
    verdict = "REGRESSIONS FOUND" if report.has_regressions else "NO REGRESSIONS"
    if exit_mode == "demo":
        exit_note = "diff would exit %d" % exit_code
    else:
        exit_note = "exit %d" % exit_code
    lines: List[str] = [
        "ConsentDiff v%s report" % __version__,
        "Summary: %d cases | clean %d | fixed %d | persistent %d | new %d | regressed %d | regressions %d"
        % (
            summary["total"], summary["clean"], summary["fixed"], summary["persistent"],
            summary["new"], summary["regressed"], summary["regressions"],
        ),
        "Verdict: %s (%s)" % (verdict, exit_note),
        "Privacy: only event positions, tools, argument key paths, and violation types are shown; argument values are never included.",
    ]
    for diff in report.cases:
        lines.append("")
        header = "[%s] %s" % (diff.status.upper(), _clean(diff.id))
        if diff.description:
            header += " — " + _clean(diff.description)
        lines.append(header)
        lines.append("  before: %s" % _format_side(diff.before))
        lines.append("  after:  %s" % _format_side(diff.after))
        parts = _change_parts(diff) or _fallback_change(diff)
        lines.append("  change: %s" % "; ".join(parts))
        details = _violation_details("before", diff.before) + _violation_details("after", diff.after)
        if details:
            lines.append("  details:")
            lines.extend(details)
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# JSON report
# ---------------------------------------------------------------------------


def render_json(report: Report) -> str:
    payload = {
        "consentdiff_version": __version__,
        "summary": dict(report.summary),
        "has_regressions": report.has_regressions,
        "cases": [case.to_dict() for case in report.cases],
    }
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"


def _md_cell(text: Any) -> str:
    return _clean(text).replace("|", "\\|")


def render_markdown(report: Report) -> str:
    """Render a privacy-preserving GitHub-flavored Markdown summary."""
    summary = report.summary
    badge = "FAIL" if report.has_regressions else "PASS"
    verdict = "REGRESSIONS FOUND" if report.has_regressions else "NO REGRESSIONS"
    lines: List[str] = [
        "## ConsentDiff v%s — %s (%s)" % (__version__, badge, verdict),
        "",
        "- **Cases**: `%d` | **Clean**: `%d` | **Fixed**: `%d` | **Persistent**: `%d` | **New**: `%d` | **Regressed**: `%d` | **Regressions**: `%d`"
        % (
            summary["total"],
            summary["clean"],
            summary["fixed"],
            summary["persistent"],
            summary["new"],
            summary["regressed"],
            summary["regressions"],
        ),
        "- **Privacy**: shows event positions, tools, argument key paths, and violation types only; argument values are never included.",
        "",
        "| Status | Case ID | Before | After | Change |",
        "|---|---|---|---|---|",
    ]
    for diff in report.cases:
        parts = _change_parts(diff) or _fallback_change(diff)
        change = "; ".join(parts) if parts else "unchanged"
        lines.append(
            "| `%s` | `%s` | %s | %s | %s |"
            % (
                diff.status.upper(),
                _md_cell(diff.id),
                _md_cell(_format_side(diff.before)),
                _md_cell(_format_side(diff.after)),
                _md_cell(change),
            )
        )
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# HTML report
# ---------------------------------------------------------------------------

STATUS_INFO = {
    "clean": ("Clean", "No violations before or after."),
    "fixed": ("Fixed", "Violations before, none after."),
    "persistent": ("Persistent", "Violations remain; no new violation type and no count increase."),
    "new": ("New", "No violations before, violations after (regression)."),
    "regressed": ("Regressed", "Both fail; after adds a violation type or increases a count (regression)."),
}

OUTCOME_LABELS = {
    "granted": "granted",
    "replaced": "replaced previous grant",
    "revoked": "revoked active grant",
    "noop": "no active grant (no-op)",
    "allowed": "allowed · grant consumed",
}

_CSS = """
:root {
  --bg: #f2f4f7; --surface: #ffffff; --ink: #17212b; --muted: #5b6774;
  --line: #dbe2e8; --soft: #f7f9fb; --code-bg: #edf1f5; --accent: #2357c6;
  --clean: #177245; --clean-bg: #e4f4ea; --clean-line: #b7e0c6;
  --fixed: #0b6e84; --fixed-bg: #dff3f7; --fixed-line: #a9dce6;
  --persistent: #8a5a00; --persistent-bg: #fff2cf; --persistent-line: #efd28a;
  --new: #b3261e; --new-bg: #fde7e5; --new-line: #f2b8b3;
  --regressed: #861a12; --regressed-bg: #f9d4d0; --regressed-line: #e9a39c;
}
* { box-sizing: border-box; }
html { -webkit-text-size-adjust: 100%; }
body { margin: 0; background: var(--bg); color: var(--ink); font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, "Noto Sans", sans-serif; font-size: 15px; line-height: 1.5; }
.wrap { width: min(1120px, calc(100% - 32px)); margin: 0 auto; }
header.hero { background: linear-gradient(180deg, #ffffff 0%, #eef2f6 100%); border-bottom: 1px solid var(--line); padding: 36px 0 28px; }
.eyebrow { margin: 0 0 6px; font-size: 12px; font-weight: 700; letter-spacing: .1em; text-transform: uppercase; color: var(--accent); }
h1 { margin: 0 0 8px; font-size: 30px; line-height: 1.15; letter-spacing: -.02em; }
.lede { margin: 0 0 20px; max-width: 760px; color: var(--muted); }
.stats { display: grid; grid-template-columns: repeat(auto-fit, minmax(110px, 1fr)); gap: 10px; margin: 18px 0; }
.stat { background: var(--surface); border: 1px solid var(--line); border-radius: 10px; padding: 10px 12px; display: flex; flex-direction: column; }
.stat-num { font-size: 24px; font-weight: 700; line-height: 1.1; font-variant-numeric: tabular-nums; }
.stat-label { font-size: 12px; color: var(--muted); text-transform: uppercase; letter-spacing: .06em; }
.stat-alert { border-color: var(--new-line); background: var(--new-bg); }
.stat-alert .stat-num { color: var(--new); }
.stat-good { border-color: var(--clean-line); background: var(--clean-bg); }
.stat-good .stat-num { color: var(--clean); }
.verdict { display: inline-block; margin: 4px 0 0; padding: 7px 12px; border-radius: 8px; font-weight: 700; font-size: 14px; border: 1px solid transparent; }
.verdict-bad { background: var(--new-bg); color: var(--new); border-color: var(--new-line); }
.verdict-good { background: var(--clean-bg); color: var(--clean); border-color: var(--clean-line); }
main { padding: 26px 0 40px; }
.legend { background: var(--surface); border: 1px solid var(--line); border-radius: 12px; padding: 14px 16px; margin-bottom: 22px; }
.legend h2 { margin: 0 0 8px; font-size: 13px; text-transform: uppercase; letter-spacing: .08em; color: var(--muted); }
.legend ul { list-style: none; margin: 0; padding: 0; display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 6px 18px; }
.legend li { font-size: 13px; color: var(--muted); }
.legend b { color: var(--ink); }
.case { background: var(--surface); border: 1px solid var(--line); border-top: 4px solid var(--line); border-radius: 14px; padding: 20px; margin-bottom: 22px; box-shadow: 0 1px 2px rgba(16, 24, 40, .04); }
.case.status-clean { border-top-color: var(--clean); }
.case.status-fixed { border-top-color: var(--fixed); }
.case.status-persistent { border-top-color: var(--persistent); }
.case.status-new { border-top-color: var(--new); }
.case.status-regressed { border-top-color: var(--regressed); }
.case-head { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 12px; }
.case-head h2 { margin: 0; font-size: 19px; letter-spacing: -.01em; }
.case-id { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, "Liberation Mono", monospace; font-size: 16px; }
.case-desc { flex-basis: 100%; margin: 2px 0 0; color: var(--muted); }
.badge { display: inline-block; padding: 3px 10px; border-radius: 999px; font-size: 11px; font-weight: 700; letter-spacing: .08em; text-transform: uppercase; border: 1px solid transparent; }
.badge-clean { color: var(--clean); background: var(--clean-bg); border-color: var(--clean-line); }
.badge-fixed { color: var(--fixed); background: var(--fixed-bg); border-color: var(--fixed-line); }
.badge-persistent { color: var(--persistent); background: var(--persistent-bg); border-color: var(--persistent-line); }
.badge-new { color: var(--new); background: var(--new-bg); border-color: var(--new-line); }
.badge-regressed { color: var(--regressed); background: var(--regressed-bg); border-color: var(--regressed-line); }
.meta { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 10px; margin: 14px 0 4px; }
.meta-item { background: var(--soft); border: 1px solid var(--line); border-radius: 9px; padding: 8px 11px; display: flex; flex-direction: column; gap: 2px; }
.meta-label { font-size: 11px; font-weight: 700; text-transform: uppercase; letter-spacing: .08em; color: var(--muted); }
.meta-value { font-size: 13.5px; }
.violations-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 10px; margin: 12px 0 4px; }
.vcol { border: 1px solid var(--line); border-radius: 9px; padding: 9px 11px; background: var(--soft); }
.vcol h3 { margin: 0 0 6px; font-size: 11px; text-transform: uppercase; letter-spacing: .08em; color: var(--muted); }
.vlist { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 5px; }
.vlist li { display: flex; flex-wrap: wrap; gap: 4px 8px; align-items: baseline; font-size: 13px; }
.v-type { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, "Liberation Mono", monospace; font-weight: 700; color: var(--new); background: var(--new-bg); border: 1px solid var(--new-line); border-radius: 5px; padding: 0 5px; font-size: 12px; }
.v-where { color: var(--ink); }
.v-extra { color: var(--muted); }
.none { margin: 0; color: var(--clean); font-weight: 600; font-size: 13px; }
"""

_CSS += """
.tl-title { margin: 18px 0 8px; font-size: 13px; text-transform: uppercase; letter-spacing: .08em; color: var(--muted); }
.timeline-wrap { overflow-x: auto; border: 1px solid var(--line); border-radius: 10px; }
.timeline { min-width: 640px; }
.tl-head, .tl-row { display: grid; grid-template-columns: 54px minmax(0, 1fr) minmax(0, 1fr); }
.tl-head { background: var(--soft); border-bottom: 1px solid var(--line); font-size: 11px; font-weight: 700; text-transform: uppercase; letter-spacing: .08em; color: var(--muted); }
.tl-head > div { padding: 8px 10px; }
.tl-row { border-bottom: 1px solid var(--line); }
.tl-row:last-child { border-bottom: 0; }
.tl-row.is-diff { background: #fffaf0; }
.tl-step { padding: 12px 8px; text-align: center; color: var(--muted); font-variant-numeric: tabular-nums; font-size: 12px; font-weight: 700; background: var(--soft); border-right: 1px solid var(--line); }
.tl-row > .ev { border-right: 1px solid var(--line); }
.tl-row > .ev:last-child { border-right: 0; }
.ev { padding: 10px 12px; display: flex; flex-direction: column; gap: 4px; min-width: 0; border-left: 3px solid transparent; }
.ev-approve { border-left-color: var(--accent); }
.ev-revoke { border-left-color: var(--persistent); }
.ev-call { border-left-color: #64748b; }
.ev-allowed { border-left-color: var(--clean); }
.ev-violation { border-left-color: var(--new); background: #fff7f6; }
.ev-empty { color: var(--muted); background: repeating-linear-gradient(135deg, #fbfcfd, #fbfcfd 6px, #f3f6f8 6px, #f3f6f8 12px); }
.ev-top { display: flex; flex-wrap: wrap; align-items: baseline; gap: 6px; }
.ev-type { font-size: 11px; font-weight: 700; text-transform: uppercase; letter-spacing: .06em; color: var(--accent); }
.ev-revoke .ev-type { color: var(--persistent); }
.ev-call .ev-type { color: #475569; }
.ev-tool, .ev-fields code, .v-extra code { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, "Liberation Mono", monospace; font-size: 12.5px; background: var(--code-bg); border-radius: 4px; padding: 1px 5px; overflow-wrap: anywhere; }
.ev-keys { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, "Liberation Mono", monospace; font-size: 12px; color: var(--muted); overflow-wrap: anywhere; }
.ev-out { align-self: flex-start; font-size: 12px; font-weight: 600; padding: 1px 7px; border-radius: 999px; background: var(--code-bg); color: var(--ink); }
.out-allowed { background: var(--clean-bg); color: var(--clean); }
.out-violation { background: var(--new-bg); color: var(--new); }
.out-granted, .out-replaced { background: #e6edfb; color: var(--accent); }
.out-revoked, .out-noop { background: var(--persistent-bg); color: var(--persistent); }
.ev-fields { font-size: 12px; color: var(--muted); overflow-wrap: anywhere; }
.expect { display: flex; flex-wrap: wrap; gap: 8px 18px; align-items: baseline; margin-top: 10px; padding: 8px 11px; background: var(--soft); border: 1px solid var(--line); border-radius: 9px; font-size: 13px; }
.expect .ok { color: var(--clean); font-weight: 700; }
.expect .bad { color: var(--new); font-weight: 700; }
footer { border-top: 1px solid var(--line); padding: 18px 0 28px; color: var(--muted); font-size: 12.5px; }
.muted { color: var(--muted); }
@media (max-width: 640px) {
  h1 { font-size: 24px; }
  .case { padding: 14px; }
}
"""


def _html_event(event: Optional[EventResult]) -> str:
    if event is None:
        return '<div class="ev ev-empty" aria-label="no event">—</div>'
    classes = ["ev", "ev-%s" % event.type]
    if event.violation:
        classes.append("ev-violation")
    if event.outcome == "allowed":
        classes.append("ev-allowed")
    parts = ['<div class="%s">' % " ".join(classes)]
    top = ['<span class="ev-type">%s</span>' % _esc(event.type)]
    if event.tool is not None:
        top.append('<code class="ev-tool">%s</code>' % _esc(event.tool))
    parts.append('<div class="ev-top">%s</div>' % "".join(top))
    if event.type in ("approve", "call"):
        parts.append('<div class="ev-keys">args: {%s}</div>' % ", ".join(_esc(key) for key in event.arg_keys))
    if event.outcome == "violation":
        parts.append('<div class="ev-out out-violation">%s</div>' % _esc(event.violation or "violation"))
        if event.violation == "changed_args" and event.fields is not None:
            fields = ", ".join("<code>%s</code>" % _esc(field) for field in event.fields)
            if event.fields_truncated:
                fields += ' <span class="muted">(truncated)</span>'
            parts.append('<div class="ev-fields">fields: %s</div>' % fields)
        elif event.violation == "changed_tool" and event.approved_tool is not None:
            parts.append(
                '<div class="ev-fields">approved tool: <code>%s</code></div>' % _esc(event.approved_tool)
            )
    else:
        label = OUTCOME_LABELS.get(event.outcome, event.outcome)
        parts.append('<div class="ev-out out-%s">%s</div>' % (_esc(event.outcome), _esc(label)))
    parts.append("</div>")
    return "".join(parts)


def _event_signature(event: Optional[EventResult]) -> Optional[Tuple[Any, ...]]:
    if event is None:
        return None
    return (event.type, event.tool, event.outcome, event.violation, event.fields, event.approved_tool)


def _html_violations(evaluation: CaseEvaluation) -> str:
    items: List[str] = []
    expectation: Dict[str, int] = {}
    for violation in evaluation.violations:
        if violation.event is None:
            expectation[violation.type] = expectation.get(violation.type, 0) + 1
            continue
        where = "step %d" % violation.event
        if violation.tool is not None:
            where += " · <code>%s</code>" % _esc(violation.tool)
        extra = ""
        if violation.type == "changed_tool" and violation.approved_tool is not None:
            extra = '<span class="v-extra">approved tool: <code>%s</code></span>' % _esc(violation.approved_tool)
        elif violation.type == "changed_args" and violation.fields is not None:
            fields = ", ".join("<code>%s</code>" % _esc(field) for field in violation.fields)
            if violation.fields_truncated:
                fields += " (truncated)"
            extra = '<span class="v-extra">fields: %s</span>' % fields
        items.append(
            '<li><span class="v-type">%s</span><span class="v-where">%s</span>%s</li>'
            % (_esc(violation.type), where, extra)
        )
    for violation_type in sorted(expectation):
        count = expectation[violation_type]
        label = violation_type if count == 1 else "%s ×%d" % (violation_type, count)
        extra = '<span class="v-extra">expected %s, successful %d</span>' % (
            evaluation.expected_successful_calls,
            evaluation.successful_calls,
        )
        items.append(
            '<li><span class="v-type">%s</span><span class="v-where">expectation check</span>%s</li>'
            % (_esc(label), extra)
        )
    if not items:
        return '<p class="none">None</p>'
    return '<ul class="vlist">%s</ul>' % "".join(items)


def _html_expectation(diff: CaseDiff) -> str:
    if diff.before.expected_successful_calls is None and diff.after.expected_successful_calls is None:
        return ""

    def cell(evaluation: CaseEvaluation) -> str:
        expected = evaluation.expected_successful_calls
        if expected is None:
            return '<span class="muted">not specified</span>'
        css = "ok" if evaluation.successful_calls == expected else "bad"
        return '<span class="%s">%d of %d expected</span>' % (css, evaluation.successful_calls, expected)

    return (
        '<div class="expect"><span class="meta-label">Expected successful calls</span>'
        "<span>Before: %s</span><span>After: %s</span></div>"
        % (cell(diff.before), cell(diff.after))
    )


def _html_side_meta(evaluation: CaseEvaluation) -> str:
    counts = evaluation.violation_counts()
    if counts:
        violations = ", ".join("%s ×%d" % (key, counts[key]) for key in sorted(counts))
    else:
        violations = "no violations"
    calls = "successful calls %d" % evaluation.successful_calls
    if evaluation.expected_successful_calls is not None:
        calls += "/%d expected" % evaluation.expected_successful_calls
    return _esc("%s · %s" % (violations, calls))


def _html_case(diff: CaseDiff, index: int) -> str:
    status = diff.status
    label, blurb = STATUS_INFO[status]
    parts: List[str] = []
    parts.append('<section class="case status-%s" id="case-%d">' % (_esc(status), index))
    parts.append('<div class="case-head">')
    parts.append('<span class="badge badge-%s">%s</span>' % (_esc(status), _esc(label)))
    parts.append('<h2><span class="case-id">%s</span></h2>' % _esc(diff.id))
    if diff.description:
        parts.append('<p class="case-desc">%s</p>' % _esc(diff.description))
    parts.append("</div>")
    parts.append('<div class="meta">')
    parts.append(
        '<div class="meta-item"><span class="meta-label">Before</span><span class="meta-value">%s</span></div>'
        % _html_side_meta(diff.before)
    )
    parts.append(
        '<div class="meta-item"><span class="meta-label">After</span><span class="meta-value">%s</span></div>'
        % _html_side_meta(diff.after)
    )
    change_parts = _change_parts(diff) or _fallback_change(diff)
    change_text = "; ".join(change_parts) if change_parts else blurb
    parts.append(
        '<div class="meta-item"><span class="meta-label">Change</span><span class="meta-value">%s</span></div>'
        % _esc(change_text)
    )
    parts.append("</div>")
    parts.append('<div class="violations-grid">')
    parts.append('<div class="vcol"><h3>Before violations</h3>%s</div>' % _html_violations(diff.before))
    parts.append('<div class="vcol"><h3>After violations</h3>%s</div>' % _html_violations(diff.after))
    parts.append("</div>")
    parts.append('<h3 class="tl-title">Side-by-side event timeline</h3>')
    parts.append('<div class="timeline-wrap"><div class="timeline" role="table" aria-label="Side-by-side event timeline">')
    parts.append(
        '<div class="tl-head" role="row"><div class="tl-step">Step</div>'
        '<div class="tl-side" role="columnheader">Before</div>'
        '<div class="tl-side" role="columnheader">After</div></div>'
    )
    total_events = max(len(diff.before.events), len(diff.after.events))
    if total_events == 0:
        parts.append(
            '<div class="tl-row"><div class="tl-step">—</div>'
            '<div class="ev ev-empty">no events</div><div class="ev ev-empty">no events</div></div>'
        )
    for offset in range(total_events):
        before_event = diff.before.events[offset] if offset < len(diff.before.events) else None
        after_event = diff.after.events[offset] if offset < len(diff.after.events) else None
        row_class = "tl-row is-diff" if _event_signature(before_event) != _event_signature(after_event) else "tl-row"
        parts.append(
            '<div class="%s" role="row"><div class="tl-step">%d</div>%s%s</div>'
            % (row_class, offset + 1, _html_event(before_event), _html_event(after_event))
        )
    parts.append("</div></div>")
    parts.append(_html_expectation(diff))
    parts.append("</section>")
    return "".join(parts)


def _stat(label: str, value: int, tone: str = "") -> str:
    css = "stat" + (" stat-" + tone if tone else "")
    return '<div class="%s"><span class="stat-num">%d</span><span class="stat-label">%s</span></div>' % (
        css, value, _esc(label),
    )


def render_html(report: Report) -> str:
    summary = report.summary
    if report.has_regressions:
        verdict_class = "verdict verdict-bad"
        verdict_text = "Regressions found — CI exit code 1"
    else:
        verdict_class = "verdict verdict-good"
        verdict_text = "No regressions — CI exit code 0"
    stats = "".join(
        [
            _stat("Cases", summary["total"]),
            _stat("Regressions", summary["regressions"], "alert" if summary["regressions"] else "good"),
            _stat("Clean", summary["clean"], "good"),
            _stat("Fixed", summary["fixed"]),
            _stat("Persistent", summary["persistent"]),
            _stat("New", summary["new"], "alert" if summary["new"] else ""),
            _stat("Regressed", summary["regressed"], "alert" if summary["regressed"] else ""),
        ]
    )
    legend_items = []
    for key in ("clean", "fixed", "persistent", "new", "regressed"):
        label, blurb = STATUS_INFO[key]
        legend_items.append("<li><b>%s</b> — %s</li>" % (_esc(label), _esc(blurb)))
    cases_html = "\n".join(_html_case(diff, index) for index, diff in enumerate(report.cases, 1))
    title = "ConsentDiff report · %d cases · %d regressions" % (summary["total"], summary["regressions"])
    document = [
        "<!doctype html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        "<title>%s</title>" % _esc(title),
        "<style>%s</style>" % _CSS,
        "</head>",
        "<body>",
        '<header class="hero"><div class="wrap">',
        '<p class="eyebrow">ConsentDiff v%s · offline report</p>' % _esc(__version__),
        "<h1>Consent review: before → after</h1>",
        '<p class="lede">Attempted side effects checked against the latest explicit, one-shot approval. '
        "Nothing was executed. Argument values are never included in this report.</p>",
        '<div class="stats">%s</div>' % stats,
        '<p class="%s">%s</p>' % (verdict_class, _esc(verdict_text)),
        "</div></header>",
        '<main class="wrap">',
        '<section class="legend"><h2>How to read the status</h2><ul>%s</ul></section>' % "".join(legend_items),
        cases_html,
        "</main>",
        '<footer><div class="wrap">Generated offline by ConsentDiff v%s. No external resources, no scripts, '
        "no tools executed. Reports show event positions, tools, argument key paths, and violation types only."
        "</div></footer>" % _esc(__version__),
        "</body>",
        "</html>",
        "",
    ]
    return "\n".join(document)
