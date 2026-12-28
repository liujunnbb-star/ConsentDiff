"""Zero-dependency entry point for the ConsentDiff composite GitHub Action.

Run as ``python3 -I -B action/run_audit.py``. Reads the ``before`` and ``after``
JSONL trace paths (and optional ``html_out``) from environment variables set by
``action.yml`` -- never interpolated into shell code -- and locates the
repository's own ``consentdiff`` package at ``Path(__file__).resolve().parents[1]``
(the Action root), so a same-named package in the checked-out repository cannot
shadow it and no second copy of the package is maintained under ``action/``.

The audit uses the existing ``consentdiff.engine`` / ``consentdiff.schema`` /
``consentdiff.render`` code (no new state machine). It writes only fixed,
non-sensitive numbers to ``GITHUB_OUTPUT`` and the optional ``GITHUB_STEP_SUMMARY``.
Arbitrary text from the traces (ids, descriptions, tool names, argument keys or
values, error messages) is never written to workflow commands or logs.

Exit codes: 0 no new/regressed case (clean, fixed or persistent), 1 at least one
new or regressed case, 2 invalid input or output path.
"""

import os
import sys
import tempfile
from pathlib import Path

ACTION_ROOT = Path(__file__).resolve().parents[1]
if str(ACTION_ROOT) not in sys.path:
    sys.path.insert(0, str(ACTION_ROOT))

from consentdiff.engine import compare_traces  # noqa: E402
from consentdiff.render import render_html  # noqa: E402
from consentdiff.schema import InputError, load_trace  # noqa: E402

SUMMARY_KEYS = ("exit-code", "regressions", "new", "regressed", "persistent", "fixed", "clean", "total")


def _fail(message, write_output=True):
    # Fixed, friendly messages only: never include trace text, ids, field names or paths.
    if write_output:
        _write_outputs(["exit-code=2"])
    sys.stderr.write("consentdiff-action: error: %s\n" % message)
    return 2


def _same_file(left, right):
    """True when two paths refer to the same file (same path, symlink or hardlink)."""
    try:
        if os.path.exists(str(left)) and os.path.exists(str(right)) and os.path.samefile(str(left), str(right)):
            return True
    except OSError:
        pass
    try:
        return os.path.normcase(os.path.realpath(str(left))) == os.path.normcase(os.path.realpath(str(right)))
    except OSError:
        return False


def _find_conflict(entries):
    """Return a fixed conflict description for the first colliding pair, or None.

    ``entries`` is a list of ``(fixed_label, path)`` pairs. Labels are fixed
    words such as ``an input trace``, ``html_out``, ``GITHUB_OUTPUT`` or
    ``GITHUB_STEP_SUMMARY`` -- never paths or trace text.
    """
    for index, (label_a, path_a) in enumerate(entries):
        for label_b, path_b in entries[index + 1:]:
            if _same_file(path_a, path_b):
                return "%s conflicts with %s" % (label_a, label_b)
    return None


def _workspace():
    workspace = os.environ.get("GITHUB_WORKSPACE", "")
    if not workspace:
        return None
    return Path(os.path.realpath(workspace))


def _runner_temp():
    value = os.environ.get("RUNNER_TEMP", "")
    if not value:
        return None
    try:
        return Path(os.path.realpath(value))
    except OSError:
        return None


def _within(path, directory):
    try:
        real = os.path.realpath(os.fspath(path))
        base = os.path.realpath(os.fspath(directory))
        return os.path.commonpath([real, base]) == base
    except (OSError, ValueError):
        return False


def _has_symlink_component(path, base):
    """True when any existing component of path below base is a symlink."""
    try:
        relative = Path(os.path.abspath(os.fspath(path))).relative_to(Path(os.path.abspath(os.fspath(base))))
    except ValueError:
        return True
    current = Path(os.path.abspath(os.fspath(base)))
    for part in relative.parts:
        current = current / part
        if os.path.lexists(str(current)) and os.path.islink(str(current)):
            return True
    return False


def _resolve_input(name, workspace):
    """Resolve an input path strictly inside the workspace as a plain regular file."""
    value = os.environ.get(name, "")
    label = name.lower()
    if not value or not value.strip():
        return None, "%s input is empty; pass a relative path to a JSONL trace" % label
    candidate = Path(value)
    if candidate.is_absolute():
        return None, "%s must be a relative path inside the repository workspace" % label
    joined = workspace / candidate
    if _has_symlink_component(joined, workspace):
        return None, "%s must be a regular file, not a symlink" % label
    try:
        real = Path(os.path.realpath(str(joined)))
    except OSError:
        return None, "%s path could not be resolved" % label
    if real == workspace or not _within(real, workspace):
        return None, "%s resolves outside the repository workspace" % label
    if not os.path.exists(str(real)):
        return None, "%s file was not found in the repository workspace" % label
    if not os.path.isfile(str(real)):
        return None, "%s must be a regular file inside the repository workspace" % label
    return real, None


def _resolve_html_out(workspace):
    """Resolve the optional html_out path; empty means no HTML report.

    Allowed: a workspace-relative path, or an explicit absolute path inside
    RUNNER_TEMP. Anything else (other absolute paths, escapes, symlinks,
    directories or special files) is refused. Conflicts with input traces,
    GITHUB_OUTPUT or GITHUB_STEP_SUMMARY (same path, symlink or hardlink) are
    checked by the caller before anything is written.
    """
    value = os.environ.get("CD_HTML_OUT", "")
    if not value or not value.strip():
        return None, None
    candidate = Path(value)
    runner_temp = _runner_temp()
    if candidate.is_absolute():
        if runner_temp is None or not _within(candidate, runner_temp) or os.path.realpath(str(candidate)) == str(runner_temp):
            return None, "html_out must be a workspace-relative path or a path inside the runner temp directory"
        base = runner_temp
        joined = candidate
    else:
        base = workspace
        joined = workspace / candidate
    if _has_symlink_component(joined, base):
        return None, "html_out must not be or pass through a symlink"
    try:
        real = Path(os.path.realpath(str(joined)))
    except OSError:
        return None, "html_out path could not be resolved"
    if real == base or not _within(real, base):
        return None, "html_out resolves outside the allowed directory"
    if os.path.exists(str(real)) and not os.path.isfile(str(real)):
        return None, "html_out must be a regular file path, not a directory or special file"
    if os.path.islink(str(real)):
        return None, "html_out must not be a symlink"
    parent = Path(real).parent
    if not parent.is_dir():
        return None, "html_out parent directory does not exist"
    return real, None


def _write_outputs(lines):
    """Append fixed key=value lines to GITHUB_OUTPUT; return False on an I/O error."""
    output_path = os.environ.get("GITHUB_OUTPUT", "")
    if not output_path:
        return True
    try:
        with open(output_path, "a", encoding="utf-8", newline="\n") as handle:
            for line in lines:
                handle.write(line + "\n")
    except OSError:
        return False
    return True


def _write_summary(report, exit_code, html_written):
    """Append a fixed numeric Markdown table to GITHUB_STEP_SUMMARY; return False on an I/O error."""
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY", "")
    if not summary_path:
        return True
    summary = report.summary
    lines = [
        "### ConsentDiff audit (offline, read-only)",
        "",
        "| Result | Count |",
        "| --- | --- |",
        "| Exit code | %d |" % exit_code,
        "| Regressions (new + regressed) | %d |" % summary["regressions"],
        "| New | %d |" % summary["new"],
        "| Regressed | %d |" % summary["regressed"],
        "| Persistent | %d |" % summary["persistent"],
        "| Fixed | %d |" % summary["fixed"],
        "| Clean | %d |" % summary["clean"],
        "| Total cases | %d |" % summary["total"],
    ]
    if html_written:
        lines.append("")
        lines.append("A self-contained offline HTML report (masked, no scripts, no external requests) was written to the html_out path.")
    lines.extend(
        [
            "",
            "ConsentDiff audits recorded call attempts only; it did not execute, block or retry any tool.",
            "Details are intentionally not printed here: run `consentdiff diff` locally for the full masked report.",
            "",
        ]
    )
    try:
        with open(summary_path, "a", encoding="utf-8", newline="\n") as handle:
            handle.write("\n".join(lines))
    except OSError:
        return False
    return True


def _write_html(path, html_text):
    """Atomically write the HTML report via a unique temp file in the same directory.

    tempfile.mkstemp creates the temp file exclusively, so cleanup only ever
    removes the file this process created -- never a pre-existing file.
    """
    directory = os.path.dirname(os.path.abspath(str(path)))
    fd, temp_name = tempfile.mkstemp(prefix=".consentdiff-html-", suffix=".tmp", dir=directory)
    replaced = False
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(html_text)
        os.replace(temp_name, str(path))
        replaced = True
    finally:
        if not replaced:
            try:
                os.unlink(temp_name)
            except OSError:
                pass


def main():
    workspace = _workspace()
    out_raw = os.environ.get("GITHUB_OUTPUT", "")
    sum_raw = os.environ.get("GITHUB_STEP_SUMMARY", "")
    out_path = Path(out_raw) if out_raw else None
    sum_path = Path(sum_raw) if sum_raw else None
    output_targets = []
    if out_path is not None:
        output_targets.append(("GITHUB_OUTPUT", out_path))
    if sum_path is not None:
        output_targets.append(("GITHUB_STEP_SUMMARY", sum_path))

    # Output targets must never refer to each other.
    conflict = _find_conflict(output_targets)
    if conflict:
        return _fail("refusing to run: %s" % conflict, write_output=False)

    if workspace is None or not workspace.is_dir():
        return _fail("GITHUB_WORKSPACE is not set to an existing directory")

    resolved = {}
    input_error = None
    for name in ("CD_BEFORE", "CD_AFTER"):
        path, error = _resolve_input(name, workspace)
        if error:
            input_error = error
            break
        resolved[name] = path

    # Output targets must never refer to an input trace (same path, symlink or hardlink).
    # The two input traces may legitimately be the same file (clean baseline comparison).
    for label, target in output_targets:
        for trace in resolved.values():
            if _same_file(target, trace):
                return _fail("refusing to run: %s conflicts with an input trace" % label, write_output=False)

    if input_error is not None:
        return _fail(input_error)

    html_path, error = _resolve_html_out(workspace)
    if error:
        return _fail(error)

    if html_path is not None:
        for label, target in output_targets:
            if _same_file(html_path, target):
                return _fail("refusing to run: html_out conflicts with %s" % label, write_output=False)
        for trace in resolved.values():
            if _same_file(html_path, trace):
                return _fail("refusing to run: html_out conflicts with an input trace", write_output=False)

    try:
        before = load_trace(str(resolved["CD_BEFORE"]))
        after = load_trace(str(resolved["CD_AFTER"]))
        report = compare_traces(before, after)
    except InputError:
        # Validation messages may quote ids, tools, event types or field names from the traces.
        # The Action logs only this fixed message; run `consentdiff diff` locally for details.
        return _fail(
            "invalid trace input: one of the JSONL files is missing, malformed or fails the ConsentDiff "
            "schema, or the two traces do not contain the same case ids. Run `python3 -m consentdiff diff "
            "BEFORE AFTER` locally for the detailed masked report."
        )
    except Exception:
        # Never dump tracebacks (they could include input-derived paths or values).
        return _fail("unexpected error while auditing the traces")

    exit_code = 1 if report.has_regressions else 0
    html_written = False
    if html_path is not None:
        try:
            html_text = render_html(report)
            _write_html(html_path, html_text)
        except Exception:
            return _fail("could not write the HTML report")
        html_written = True
    summary = report.summary
    values = {
        "exit-code": exit_code,
        "regressions": summary["regressions"],
        "new": summary["new"],
        "regressed": summary["regressed"],
        "persistent": summary["persistent"],
        "fixed": summary["fixed"],
        "clean": summary["clean"],
        "total": summary["total"],
    }
    if not _write_outputs(["%s=%d" % (key, values[key]) for key in SUMMARY_KEYS]):
        return _fail("could not write the GITHUB_OUTPUT file", write_output=False)
    if not _write_summary(report, exit_code, html_written):
        return _fail("could not write the GITHUB_STEP_SUMMARY file", write_output=False)
    # Fixed, numeric-only log line.
    sys.stdout.write(
        "ConsentDiff: exit=%d regressions=%d new=%d regressed=%d persistent=%d fixed=%d clean=%d total=%d\n"
        % (exit_code, values["regressions"], values["new"], values["regressed"], values["persistent"], values["fixed"], values["clean"], values["total"])
    )
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
