"""Command-line interface for ConsentDiff."""

import argparse
import os
import sys
from pathlib import Path
from typing import List, Optional

from . import __version__
from .engine import compare_traces
from .render import render_html, render_json, render_markdown, render_text
from .schema import InputError, load_trace


def _examples_dir() -> Path:
    """Directory holding the bundled synthetic demo traces (inside this package)."""
    return Path(__file__).resolve().parent


def _emit_error(message: str) -> None:
    sys.stderr.write("consentdiff: error: %s\n" % message)


def run_demo(args: argparse.Namespace) -> int:
    examples = _examples_dir()
    try:
        before = load_trace(examples / "before.jsonl")
        after = load_trace(examples / "after.jsonl")
        report = compare_traces(before, after)
    except InputError as exc:
        _emit_error(str(exc))
        return 2
    header = (
        "ConsentDiff v%s demo — synthetic paired traces (no real data, no tools executed)\n"
        "Files: examples/before.jsonl -> examples/after.jsonl\n"
        "Demo exit code: 0 (bundled examples loaded). The report below is what `diff` would print; "
        "its verdict line shows the `diff` exit code.\n\n" % __version__
    )
    sys.stdout.write(header + render_text(report, exit_mode="demo"))
    return 0


def _html_output_conflict(target: str, sources: List[str]) -> Optional[str]:
    """Return the input trace that target refers to, if any (same path, symlink, or hardlink)."""
    for source in sources:
        try:
            if os.path.exists(target) and os.path.samefile(target, source):
                return source
        except OSError:
            pass
        try:
            target_real = os.path.normcase(os.path.realpath(target))
            source_real = os.path.normcase(os.path.realpath(source))
            if target_real == source_real:
                return source
        except OSError:
            pass
    return None


def run_diff(args: argparse.Namespace) -> int:
    try:
        before = load_trace(args.before)
        after = load_trace(args.after)
        report = compare_traces(before, after)
    except InputError as exc:
        _emit_error(str(exc))
        return 2
    if args.html:
        conflict = _html_output_conflict(args.html, [args.before, args.after])
        if conflict is not None:
            _emit_error(
                "refusing to write HTML report to %s: it is the same file as input trace %s "
                "(input traces are never modified)" % (args.html, conflict)
            )
            return 2
        try:
            html_report = render_html(report)
            Path(args.html).write_text(html_report, encoding="utf-8")
        except OSError as exc:
            _emit_error("cannot write HTML report to %s: %s" % (args.html, exc.strerror or exc))
            return 2
    if args.json:
        sys.stdout.write(render_json(report))
    elif args.markdown:
        sys.stdout.write(render_markdown(report))
    else:
        sys.stdout.write(render_text(report))
    return 1 if report.has_regressions else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="consentdiff",
        description=(
            "Offline consent-drift review for agent action traces. "
            "Reports attempted calls only; it never executes tools or infers permission from prose."
        ),
    )
    parser.add_argument("--version", action="version", version="consentdiff %s" % __version__)
    subparsers = parser.add_subparsers(dest="command", metavar="{demo,diff}")
    demo_parser = subparsers.add_parser(
        "demo",
        help="run the bundled synthetic example pair (always exits 0)",
        description="Run the bundled synthetic before/after pair and print the text report. Always exits 0.",
    )
    demo_parser.set_defaults(func=run_demo)
    diff_parser = subparsers.add_parser(
        "diff",
        help="compare BEFORE.jsonl with AFTER.jsonl by case id",
        description=(
            "Compare two JSONL traces by case id. Exit 0: no regressions; "
            "exit 1: at least one new or regressed case; exit 2: invalid input."
        ),
    )
    diff_parser.add_argument("before", metavar="BEFORE.jsonl", help="baseline trace (JSONL)")
    diff_parser.add_argument("after", metavar="AFTER.jsonl", help="candidate trace (JSONL)")
    fmt = diff_parser.add_mutually_exclusive_group()
    fmt.add_argument(
        "--json",
        action="store_true",
        help="print the machine-readable JSON report to stdout instead of text",
    )
    fmt.add_argument(
        "--markdown",
        action="store_true",
        help="print a GitHub-flavored Markdown summary table to stdout",
    )
    diff_parser.add_argument(
        "--html",
        metavar="FILE",
        help="also write a self-contained offline HTML report to FILE",
    )
    diff_parser.set_defaults(func=run_diff)
    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    func = getattr(args, "func", None)
    if func is None:
        parser.print_help(sys.stderr)
        return 2
    return func(args)
