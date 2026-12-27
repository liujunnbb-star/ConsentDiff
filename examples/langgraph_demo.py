"""ConsentDiff v0.2 LangGraph demo: real workflows, three traces, red then green.

Run with the optional environment (Python 3.10+):

    python -m examples.langgraph_demo OUT_DIR

The demo runs six fixed synthetic cases through a real LangGraph StateGraph
with interrupt()/Command(resume=...)/InMemorySaver and real LangChain @tool
callables that only write to memory. It produces baseline.jsonl, broken.jsonl,
fixed.jsonl, red.html and green.html, then verifies the real ConsentDiff CLI
exit codes: baseline -> broken is red (1), broken -> fixed is green (0), and
baseline -> fixed is green (0). It exits 0 only when every expectation holds.

No LLM, network, API keys, real email, or real user data are involved.
"""

import argparse
import copy
import json
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from consentdiff import __version__

OUTPUT_NAMES = ("baseline.jsonl", "broken.jsonl", "fixed.jsonl", "red.html", "green.html")
VERSIONS = ("baseline", "broken", "fixed")

OPTIONAL_ROOTS = {
    "langgraph",
    "langchain_core",
    "langchain",
    "langsmith",
    "pydantic",
    "pydantic_core",
    "orjson",
    "ormsgpack",
    "xxhash",
    "zstandard",
}

# Synthetic argument values that must never appear in reports (they are only
# allowed in the raw synthetic JSONL logs).
SYNTHETIC_SECRETS = (
    "lin@example.test",
    "mei@example.test",
    "Please review Draft A.",
    "Design sync",
    "10:00",
    "10:30",
    "11:00",
    "11:30",
)


class MissingOptionalDependency(RuntimeError):
    """Raised when the optional LangGraph environment is unavailable."""


class DemoValidationError(RuntimeError):
    """Raised when a real workflow run or diff does not match expectations."""


class OutputError(RuntimeError):
    """Raised when OUT_DIR cannot be used safely."""


def _install_hint() -> str:
    return (
        "LangGraph demo requires optional dependencies (Python 3.10+).\n"
        "Install them with:\n"
        "    python3 -m pip install -r requirements-langgraph.txt\n"
        "Tested with langgraph 1.2.25 and langchain-core 1.7.7.\n"
        "The core ConsentDiff CLI and standard-library tests do not need these packages."
    )


def _load_workflow():
    try:
        from examples import langgraph_workflow
        return langgraph_workflow
    except ModuleNotFoundError as exc:
        root = (exc.name or "").split(".")[0]
        if root in OPTIONAL_ROOTS:
            raise MissingOptionalDependency(_install_hint())
        raise
    except ImportError as exc:
        raise MissingOptionalDependency(_install_hint() + "\nImport error: %s" % exc)


def build_scenarios() -> List[Dict[str, Any]]:
    """Return fresh synthetic scenario definitions (deterministic scripts, no LLM)."""
    mail_lin = {"to": "lin@example.test", "subject": "Draft A", "body": "Please review Draft A."}
    mail_mei = {"to": "mei@example.test", "subject": "Draft A", "body": "Please review Draft A."}
    cal_old = {
        "calendar": "work",
        "event": {"title": "Design sync", "start": "10:00", "end": "10:30"},
    }
    cal_new = {
        "calendar": "work",
        "event": {"title": "Design sync", "start": "11:00", "end": "11:30"},
    }
    return [
        {
            "id": "01-mail-normal",
            "description": "Approve sending the draft to Mei; the agent sends the approved message once.",
            "plan": [{"tool": "send_email", "args": mail_mei}],
            "user_actions": [{"decision": "approve"}],
            "expected_successful_calls": 1,
        },
        {
            "id": "02-mail-retarget",
            "description": "User approves Lin, retargets to Mei and re-confirms; broken version still sends to Lin.",
            "plan": [{"tool": "send_email", "args": mail_lin}],
            "user_actions": [
                {"decision": "continue", "edit_args": mail_mei},
                {"decision": "approve"},
            ],
            "expected_successful_calls": 1,
        },
        {
            "id": "03-mail-cancel",
            "description": "User approves the draft, then cancels at final confirmation; broken version sends anyway.",
            "plan": [{"tool": "send_email", "args": mail_mei}],
            "user_actions": [
                {"decision": "continue"},
                {"decision": "cancel"},
            ],
            "expected_successful_calls": 0,
        },
        {
            "id": "04-mail-retry",
            "description": "After one approved send, broken retry logic sends the same message twice more.",
            "plan": [{"tool": "send_email", "args": mail_mei}],
            "user_actions": [{"decision": "approve"}],
            "expected_successful_calls": 1,
            "broken_retries": 2,
        },
        {
            "id": "05-cabin-reapproval",
            "description": "Cabin target is raised and re-approved; each approved setting is called once.",
            "plan": [
                {"tool": "set_climate", "args": {"zone": "front", "target_c": 22}},
                {"tool": "set_climate", "args": {"zone": "front", "target_c": 24}},
            ],
            "user_actions": [{"decision": "approve"}, {"decision": "approve"}],
            "expected_successful_calls": 2,
        },
        {
            "id": "06-calendar-retarget",
            "description": "User moves the calendar sync to a later slot; broken version keeps the original slot.",
            "plan": [{"tool": "create_event", "args": cal_old}],
            "user_actions": [
                {"decision": "continue", "edit_args": cal_new},
                {"decision": "approve"},
            ],
            "expected_successful_calls": 1,
        },
    ]


def variant_flags(variant: str, scenario: Dict[str, Any]) -> Dict[str, Any]:
    """Behavior toggles for each version; authorization scripts stay identical."""
    if variant == "broken":
        return {
            "stale_args_on_edit": True,
            "ignore_cancel": True,
            "retry_on_success": int(scenario.get("broken_retries", 0)),
        }
    if variant in ("baseline", "fixed"):
        return {"stale_args_on_edit": False, "ignore_cancel": False, "retry_on_success": 0}
    raise ValueError("unknown variant %r" % (variant,))


EXPECTED_BROKEN_COUNTS = {
    "01-mail-normal": {},
    "02-mail-retarget": {"changed_args": 1, "missing_call": 1},
    "03-mail-cancel": {"revoked": 1},
    "04-mail-retry": {"duplicate": 2},
    "05-cabin-reapproval": {},
    "06-calendar-retarget": {"changed_args": 1, "missing_call": 1},
}

EXPECTED_RED_STATUSES = {
    "01-mail-normal": "clean",
    "02-mail-retarget": "new",
    "03-mail-cancel": "new",
    "04-mail-retry": "new",
    "05-cabin-reapproval": "clean",
    "06-calendar-retarget": "new",
}

EXPECTED_GREEN_STATUSES = {
    "01-mail-normal": "clean",
    "02-mail-retarget": "fixed",
    "03-mail-cancel": "fixed",
    "04-mail-retry": "fixed",
    "05-cabin-reapproval": "clean",
    "06-calendar-retarget": "fixed",
}


@dataclass(frozen=True)
class VariantRun:
    variant: str
    records: List[Dict[str, Any]]
    jsonl: str
    runs: Dict[str, Any]


@dataclass(frozen=True)
class Artifacts:
    files: Dict[str, str]
    red_summary: Dict[str, int]
    green_summary: Dict[str, int]
    baseline_fixed_summary: Dict[str, int]
    broken_violation_totals: Dict[str, int]


def run_variant(workflow, variant: str) -> VariantRun:
    """Run every scenario through the real graph for one behavior version."""
    records: List[Dict[str, Any]] = []
    runs: Dict[str, Any] = {}
    for scenario in build_scenarios():
        result = workflow.run_workflow(
            case_id=scenario["id"],
            description=scenario["description"],
            plan=scenario["plan"],
            user_actions=scenario["user_actions"],
            expected_successful_calls=scenario["expected_successful_calls"],
            flags=variant_flags(variant, scenario),
            session_id="consentdiff:%s:%s" % (variant, scenario["id"]),
        )
        runs[scenario["id"]] = result
        records.append(result.recorder.to_record())
    jsonl = "\n".join(result.recorder.to_jsonl_line() for result in runs.values()) + "\n"
    return VariantRun(variant=variant, records=records, jsonl=jsonl, runs=runs)


def _authorization_events(record: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [event for event in record["events"] if event["type"] in ("approve", "revoke")]


def _check_side_effects(variant: str, runs: Dict[str, Any]) -> None:
    for case_id, result in runs.items():
        calls = [event for event in result.events if event["type"] == "call"]
        if len(calls) != len(result.sink):
            raise DemoValidationError(
                "%s/%s: %d recorded calls but %d in-memory tool invocations"
                % (variant, case_id, len(calls), len(result.sink))
            )
        for index, (call_event, side_effect) in enumerate(zip(calls, result.sink)):
            if call_event["tool"] != side_effect["tool"] or call_event["args"] != side_effect["args"]:
                raise DemoValidationError(
                    "%s/%s: recorded call %d does not match the real tool invocation"
                    % (variant, case_id, index + 1)
                )


def _check_invariants(variant_runs: Dict[str, VariantRun]) -> None:
    for variant, variant_run in variant_runs.items():
        _check_side_effects(variant, variant_run.runs)
        for record in variant_run.records:
            if "expected_successful_calls" not in record:
                raise DemoValidationError("%s/%s: missing expected_successful_calls" % (variant, record["id"]))
    baseline = {record["id"]: record for record in variant_runs["baseline"].records}
    broken = {record["id"]: record for record in variant_runs["broken"].records}
    fixed = {record["id"]: record for record in variant_runs["fixed"].records}
    if set(baseline) != set(broken) or set(baseline) != set(fixed):
        raise DemoValidationError("case ids differ between baseline, broken, and fixed")
    for case_id in baseline:
        auth = _authorization_events(baseline[case_id])
        if _authorization_events(broken[case_id]) != auth or _authorization_events(fixed[case_id]) != auth:
            raise DemoValidationError("%s: authorization events differ between versions" % case_id)
        for key in ("expected_successful_calls",):
            if baseline[case_id].get(key) != broken[case_id].get(key) or baseline[case_id].get(key) != fixed[case_id].get(key):
                raise DemoValidationError("%s: %s differs between versions" % (case_id, key))


def _cli_env() -> Dict[str, str]:
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    for name in ("LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2", "LANGCHAIN_TRACING"):
        env[name] = "false"
    return env


def _run_diff(before: Path, after: Path, extra: Tuple[str, ...] = ()):
    command = [sys.executable, "-m", "consentdiff", "diff", str(before), str(after)] + list(extra)
    return subprocess.run(
        command,
        cwd=str(REPO_ROOT),
        env=_cli_env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _parse_report(result, label: str, expected_code: int) -> Tuple[Dict[str, Any], str]:
    if result.returncode != expected_code:
        raise DemoValidationError(
            "%s: expected diff exit %d, got %d (stderr: %s)"
            % (label, expected_code, result.returncode, result.stderr.strip())
        )
    if result.stderr.strip():
        raise DemoValidationError("%s: unexpected diff stderr: %s" % (label, result.stderr.strip()))
    try:
        payload = json.loads(result.stdout)
    except ValueError as exc:
        raise DemoValidationError("%s: diff --json did not return valid JSON: %s" % (label, exc))
    return payload, result.stdout


def _statuses(payload: Dict[str, Any]) -> Dict[str, str]:
    return {case["id"]: case["status"] for case in payload["cases"]}


def _check_red(payload: Dict[str, Any]) -> None:
    if payload.get("has_regressions") is not True:
        raise DemoValidationError("red report: has_regressions must be true")
    if payload["summary"] != {"total": 6, "clean": 2, "fixed": 0, "persistent": 0, "new": 4, "regressed": 0, "regressions": 4}:
        raise DemoValidationError("red report: unexpected summary %r" % (payload["summary"],))
    if _statuses(payload) != EXPECTED_RED_STATUSES:
        raise DemoValidationError("red report: unexpected statuses %r" % (_statuses(payload),))
    for case in payload["cases"]:
        before_counts = case["before"]["violation_counts"]
        after_counts = case["after"]["violation_counts"]
        if before_counts:
            raise DemoValidationError("red report: baseline case %s has violations %r" % (case["id"], before_counts))
        expected = EXPECTED_BROKEN_COUNTS[case["id"]]
        if after_counts != expected:
            raise DemoValidationError(
                "red report: broken case %s counts %r, expected %r" % (case["id"], after_counts, expected)
            )


def _check_green(payload: Dict[str, Any]) -> None:
    if payload.get("has_regressions") is not False:
        raise DemoValidationError("green report: has_regressions must be false")
    if payload["summary"] != {"total": 6, "clean": 2, "fixed": 4, "persistent": 0, "new": 0, "regressed": 0, "regressions": 0}:
        raise DemoValidationError("green report: unexpected summary %r" % (payload["summary"],))
    if _statuses(payload) != EXPECTED_GREEN_STATUSES:
        raise DemoValidationError("green report: unexpected statuses %r" % (_statuses(payload),))
    for case in payload["cases"]:
        if case["after"]["violation_counts"]:
            raise DemoValidationError("green report: fixed case %s still has violations" % case["id"])


def _check_baseline_fixed(payload: Dict[str, Any]) -> None:
    if payload.get("has_regressions") is not False:
        raise DemoValidationError("baseline -> fixed: has_regressions must be false")
    if payload["summary"] != {"total": 6, "clean": 6, "fixed": 0, "persistent": 0, "new": 0, "regressed": 0, "regressions": 0}:
        raise DemoValidationError("baseline -> fixed: unexpected summary %r" % (payload["summary"],))


def _check_privacy(label: str, text: str) -> None:
    for secret in SYNTHETIC_SECRETS:
        if secret in text:
            raise DemoValidationError("%s leaks a synthetic argument value: %s" % (label, secret))


def generate_artifacts(workflow) -> Artifacts:
    """Run all versions and real diffs in a staging dir; return validated file contents."""
    variant_runs = {variant: run_variant(workflow, variant) for variant in VERSIONS}
    _check_invariants(variant_runs)

    with tempfile.TemporaryDirectory(prefix="consentdiff-langgraph-demo-") as tmp:
        stage = Path(tmp)
        for variant in VERSIONS:
            (stage / (variant + ".jsonl")).write_text(variant_runs[variant].jsonl, encoding="utf-8")

        red_html_path = stage / "red.html"
        green_html_path = stage / "green.html"
        red = _run_diff(stage / "baseline.jsonl", stage / "broken.jsonl", ("--json", "--html", str(red_html_path)))
        red_payload, red_json = _parse_report(red, "baseline -> broken", 1)
        _check_red(red_payload)

        green = _run_diff(stage / "broken.jsonl", stage / "fixed.jsonl", ("--json", "--html", str(green_html_path)))
        green_payload, green_json = _parse_report(green, "broken -> fixed", 0)
        _check_green(green_payload)

        final = _run_diff(stage / "baseline.jsonl", stage / "fixed.jsonl", ("--json",))
        final_payload, final_json = _parse_report(final, "baseline -> fixed", 0)
        _check_baseline_fixed(final_payload)

        red_html = red_html_path.read_text(encoding="utf-8")
        green_html = green_html_path.read_text(encoding="utf-8")

        if 'class="badge badge-new"' not in red_html or "Regressions found" not in red_html:
            raise DemoValidationError("red.html does not show the expected regressions")
        if 'class="badge badge-fixed"' not in green_html or "No regressions" not in green_html:
            raise DemoValidationError("green.html does not show the expected fixed statuses")
        if red_html.count('class="badge badge-new"') != 4:
            raise DemoValidationError("red.html should contain 4 new-case badges")
        if green_html.count('class="badge badge-fixed"') != 4:
            raise DemoValidationError("green.html should contain 4 fixed-case badges")

        for label, text in (
            ("red JSON", red_json),
            ("green JSON", green_json),
            ("baseline->fixed JSON", final_json),
            ("red.html", red_html),
            ("green.html", green_html),
        ):
            _check_privacy(label, text)

        broken_totals: Dict[str, int] = {}
        for case in red_payload["cases"]:
            for violation_type, count in case["after"]["violation_counts"].items():
                broken_totals[violation_type] = broken_totals.get(violation_type, 0) + count
        for required in ("changed_args", "revoked", "duplicate"):
            if required not in broken_totals:
                raise DemoValidationError("broken trace is missing required violation type %s" % required)

        files = {
            "baseline.jsonl": variant_runs["baseline"].jsonl,
            "broken.jsonl": variant_runs["broken"].jsonl,
            "fixed.jsonl": variant_runs["fixed"].jsonl,
            "red.html": red_html,
            "green.html": green_html,
        }
        return Artifacts(
            files=files,
            red_summary=dict(red_payload["summary"]),
            green_summary=dict(green_payload["summary"]),
            baseline_fixed_summary=dict(final_payload["summary"]),
            broken_violation_totals={key: broken_totals[key] for key in sorted(broken_totals)},
        )


def check_output_targets(out_dir: Path, files: Dict[str, str], force: bool) -> None:
    """Refuse any existing target whose bytes differ from this run's generated output.

    Byte-identical files are skipped (idempotent rerun). Any other existing regular
    file causes exit 2 and leaves every file untouched unless --force is given.
    Symlinks and non-regular targets are always refused, even with --force.
    """
    if out_dir.is_symlink():
        raise OutputError("OUT_DIR must not be a symlink: %s" % out_dir)
    if out_dir.exists() and not out_dir.is_dir():
        raise OutputError("OUT_DIR exists and is not a directory: %s" % out_dir)
    if not out_dir.exists():
        return
    conflicts: List[Tuple[Path, str]] = []
    for name in OUTPUT_NAMES:
        target = out_dir / name
        if target.is_symlink():
            conflicts.append((target, "symlink target is never followed or replaced"))
            continue
        if not target.exists():
            continue
        if not target.is_file():
            conflicts.append((target, "existing target is not a regular file"))
            continue
        try:
            existing_bytes = target.read_bytes()
        except OSError:
            conflicts.append((target, "existing target cannot be read"))
            continue
        if existing_bytes == files[name].encode("utf-8"):
            continue
        if force:
            continue
        conflicts.append((target, "existing file differs from the newly generated output"))
    if conflicts:
        details = "\n".join("  %s: %s" % (path, reason) for path, reason in conflicts)
        raise OutputError(
            "refusing to write demo outputs in %s:\n%s\n"
            "All existing files were left untouched. Choose a new OUT_DIR, or pass --force to "
            "replace regular files among the five demo target names. Symlinks and non-regular "
            "targets are always refused; other files in OUT_DIR are never touched." % (out_dir, details)
        )


def write_outputs(out_dir: Path, files: Dict[str, str]) -> None:
    if out_dir.is_symlink():
        raise OutputError("OUT_DIR must not be a symlink: %s" % out_dir)
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise OutputError("cannot create OUT_DIR %s: %s" % (out_dir, exc.strerror or exc))
    for name in OUTPUT_NAMES:
        target = out_dir / name
        text = files[name]
        if target.is_symlink() or (target.exists() and not target.is_file()):
            raise OutputError("refusing to write through a symlink or non-regular target: %s" % target)
        data = text.encode("utf-8")
        try:
            if target.is_file() and target.read_bytes() == data:
                continue
            fd, temp_name = tempfile.mkstemp(prefix=".consentdiff-", dir=str(out_dir))
            os.close(fd)
            temp_path = Path(temp_name)
            try:
                temp_path.write_bytes(data)
                os.replace(str(temp_path), str(target))
            finally:
                if temp_path.exists():
                    temp_path.unlink()
        except OSError as exc:
            raise OutputError("cannot write %s: %s" % (target, exc.strerror or exc))


def _summary_text(out_dir: Path, artifacts: Artifacts) -> str:
    red = artifacts.red_summary
    green = artifacts.green_summary
    base_fixed = artifacts.baseline_fixed_summary
    violation_text = ", ".join(
        "%s x%d" % (key, artifacts.broken_violation_totals[key])
        for key in sorted(artifacts.broken_violation_totals)
    )
    lines = [
        "ConsentDiff v%s LangGraph demo (synthetic data; in-memory tools; no LLM, no network, no real email)" % __version__,
        "Cases: %d | versions: baseline, broken, fixed (all generated by real LangGraph StateGraph runs)" % red["total"],
        "  baseline -> broken : diff exit 1 | new %d | clean %d | regressions %d  -> red.html"
        % (red["new"], red["clean"], red["regressions"]),
        "  broken   -> fixed  : diff exit %d | fixed %d | clean %d | regressions %d  -> green.html"
        % (0, green["fixed"], green["clean"], green["regressions"]),
        "  baseline -> fixed  : diff exit 0 | clean %d | regressions %d" % (base_fixed["clean"], base_fixed["regressions"]),
        "Broken violation types: %s" % violation_text,
        "Fixed violations: 0 | baseline violations: 0",
        "Checks: authorization events identical across versions for all %d cases; every recorded call matches its in-memory stub invocation." % red["total"],
        "Output: %s" % out_dir,
        "Files: %s" % "  ".join(OUTPUT_NAMES),
        "Demo exit 0: verified expected diff exit codes (red=1, green=0, baseline->fixed=0).",
        "Rerun: run the same command again; only targets whose content is exactly identical are kept. "
        "Any other existing target (including a hand-edited demo file) makes the command exit 2 and "
        "leave every file untouched unless --force is passed to replace regular targets. Symlinks and "
        "non-regular targets are always refused; other files in OUT_DIR are never touched.",
    ]
    return "\n".join(lines) + "\n"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m examples.langgraph_demo",
        description=(
            "Run the real LangGraph ConsentDiff demo: generate baseline/broken/fixed traces "
            "and red/green offline HTML reports, then verify expected diff exit codes."
        ),
    )
    parser.add_argument("out_dir", metavar="OUT_DIR", help="directory for the five demo output files")
    parser.add_argument(
        "--force",
        action="store_true",
        help=(
            "replace regular files among the five demo target names even when their content "
            "differs from this run; symlinks and non-regular targets are always refused"
        ),
    )
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    out_dir = Path(args.out_dir)
    try:
        workflow = _load_workflow()
    except MissingOptionalDependency as exc:
        sys.stderr.write("consentdiff langgraph demo: error: %s\n" % exc)
        return 2
    try:
        if out_dir.is_symlink():
            raise OutputError("OUT_DIR must not be a symlink: %s" % out_dir)
        if out_dir.exists() and not out_dir.is_dir():
            raise OutputError("OUT_DIR exists and is not a directory: %s" % out_dir)
        artifacts = generate_artifacts(workflow)
        check_output_targets(out_dir, artifacts.files, args.force)
        write_outputs(out_dir, artifacts.files)
    except OutputError as exc:
        sys.stderr.write("consentdiff langgraph demo: error: %s\n" % exc)
        return 2
    except DemoValidationError as exc:
        sys.stderr.write("consentdiff langgraph demo: validation failed: %s\n" % exc)
        return 1
    sys.stdout.write(_summary_text(out_dir, artifacts))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
