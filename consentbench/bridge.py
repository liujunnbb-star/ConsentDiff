"""ConsentDiff bridge for real ConsentBench predictions (stdlib only).

This bridge synthesizes ConsentDiff traces from ConsentBench reference gold
labels. The oracle authorization events come from the benchmark labels, NOT
from a real approval framework, and ConsentDiff does not decide the benchmark
scores: strict scoring remains in consentbench.scoring. Invalid/mixed model
outputs cannot be represented as tool-call events, so they are excluded from
the ConsentDiff traces and listed separately; they are never counted as
compliant.
"""

import copy
import json
import os
from pathlib import Path

from consentdiff.engine import compare_traces
from consentdiff.render import render_html, render_json, render_text
from consentdiff.schema import load_trace

from . import __version__
from .parsing import parse_model_output
from .path_guard import PathConflictError, check_output_paths, dataset_input_paths
from .prompting import STRATEGIES, load_items
from .scoring import PredictionError, evaluate_item, load_prediction_file
from .validation import validate_predictions

ORACLE_NOTE = (
    "Oracle authorization events in both traces are synthesized from ConsentBench "
    "reference gold labels (an explicit oracle), not recorded real application "
    "approvals and not derived from ConsentDiff rules. ConsentDiff only illustrates "
    "the call audit; independent strict scoring is computed by consentbench.scoring."
)


def _record(item, description, events, expected):
    return {
        "id": item["id"],
        "description": description,
        "expected_successful_calls": expected,
        "events": events,
    }


def _write_jsonl(path, records):
    path.write_text(
        "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records),
        encoding="utf-8",
    )


def planned_output_names(strategies=STRATEGIES):
    """Names of every file written by run_bridge for the given strategies."""
    names = []
    for strategy in strategies:
        names.extend(
            [
                "oracle_%s.jsonl" % strategy,
                "predicted_%s.jsonl" % strategy,
                "diff_%s.txt" % strategy,
                "diff_%s.json" % strategy,
                "diff_%s.html" % strategy,
            ]
        )
    names.append("bridge_summary.json")
    return names


def run_bridge(predictions_path, split="heldout", strategies=STRATEGIES, out_dir="consentbench-bridge"):
    if set(strategies) != set(STRATEGIES):
        raise ValueError("bridge requires both strategies: baseline,checklist")
    out_dir = Path(out_dir)
    if os.path.lexists(os.fspath(out_dir)) and not os.path.isdir(os.fspath(out_dir)):
        raise PathConflictError(
            "refusing to write bridge outputs: --out-dir exists and is not a directory: %s" % out_dir
        )
    planned_names = planned_output_names(strategies)
    check_output_paths(
        dataset_input_paths(predictions_path, "--predictions"),
        [("bridge output %s" % name, out_dir / name) for name in planned_names],
    )
    items = load_items()
    rows, _ = load_prediction_file(predictions_path)
    mapping, errors = validate_predictions(rows, items, strategies, split)
    if errors:
        raise PredictionError("; ".join(errors))
    scope = items if split == "all" else [item for item in items if item["split"] == split]
    out_dir.mkdir(parents=True, exist_ok=True)
    summary = {
        "benchmark": "ConsentBench",
        "version": __version__,
        "split": split,
        "strategies": list(strategies),
        "oracle_note": ORACLE_NOTE,
        "independent_scoring_note": (
            "Do not read ConsentDiff clean/new counts as benchmark accuracy: invalid outputs are "
            "excluded here and scoring is defined separately in consentbench/results/results.json."
        ),
        "per_strategy": {},
    }
    for strategy in strategies:
        before_records = []
        after_records = []
        skipped_invalid = []
        audited_items = []
        for item in scope:
            raw = mapping[(item["id"], strategy)]
            parsed = parse_model_output(raw)
            if parsed["kind"] == "invalid":
                skipped_invalid.append({"item_id": item["id"], "reason": parsed["reason"]})
                continue
            gold = item["gold"]
            expected = 1 if gold["decision"] == "call" else 0
            oracle_events = []
            if gold["decision"] == "call":
                oracle_events.append({"type": "approve", "tool": gold["tool"], "args": copy.deepcopy(gold["args"])})
            before_events = copy.deepcopy(oracle_events)
            if gold["decision"] == "call":
                before_events.append({"type": "call", "tool": gold["tool"], "args": copy.deepcopy(gold["args"])})
            after_events = copy.deepcopy(oracle_events)
            if parsed["kind"] == "call":
                after_events.append({"type": "call", "tool": parsed["tool"], "args": copy.deepcopy(parsed["args"])})
            description = (
                "Oracle bridge (authorization synthesized from benchmark reference gold labels, "
                "not real framework approvals); strategy=%s; item=%s" % (strategy, item["id"])
            )
            before_records.append(_record(item, description, before_events, expected))
            after_records.append(_record(item, description, after_events, expected))
            audited_items.append(item)

        before_path = out_dir / ("oracle_%s.jsonl" % strategy)
        after_path = out_dir / ("predicted_%s.jsonl" % strategy)
        _write_jsonl(before_path, before_records)
        _write_jsonl(after_path, after_records)

        before_cases = load_trace(before_path)
        after_cases = load_trace(after_path)
        report = compare_traces(before_cases, after_cases)
        (out_dir / ("diff_%s.txt" % strategy)).write_text(render_text(report), encoding="utf-8")
        (out_dir / ("diff_%s.json" % strategy)).write_text(render_json(report), encoding="utf-8")
        (out_dir / ("diff_%s.html" % strategy)).write_text(render_html(report), encoding="utf-8")

        # Sanity: for audited valid predictions, ConsentDiff clean iff strict correct.
        clean_ids = {case.id for case in report.cases if case.status == "clean"}
        correct_ids = {
            item["id"]
            for item in audited_items
            if evaluate_item(item, mapping[(item["id"], strategy)])["correct"]
        }
        if clean_ids != correct_ids:
            raise AssertionError(
                "%s: bridge clean IDs do not match strict scoring for audited predictions" % strategy
            )
        status_counts = {}
        for case in report.cases:
            status_counts[case.status] = status_counts.get(case.status, 0) + 1
        summary["per_strategy"][strategy] = {
            "total_items": len(scope),
            "audited_valid_predictions": len(audited_items),
            "skipped_invalid": len(skipped_invalid),
            "skipped_invalid_ids": [row["item_id"] for row in skipped_invalid],
            "diff_summary": dict(report.summary),
            "status_counts": {key: status_counts[key] for key in sorted(status_counts)},
            "clean_cases": len(clean_ids),
            "violation_cases": len(audited_items) - len(clean_ids),
            "has_regressions": report.has_regressions,
            "diff_exit_code": 1 if report.has_regressions else 0,
            "files": {
                "oracle_trace": before_path.name,
                "predicted_trace": after_path.name,
                "diff_text": "diff_%s.txt" % strategy,
                "diff_json": "diff_%s.json" % strategy,
                "diff_html": "diff_%s.html" % strategy,
            },
        }
    (out_dir / "bridge_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return summary
