"""Command-line interface for ConsentBench (standard library core, lazy optional inference)."""

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .parsing import parse_model_output, strict_json_loads, strict_json_equal
from .path_guard import PathConflictError, check_output_paths, dataset_input_paths
from .prompting import STRATEGIES, load_items, load_prompts, load_tools, render_user_prompt
from .scoring import PredictionError, render_markdown, score_file
from .validation import validate_data_files


def _emit_error(message):
    sys.stderr.write("consentbench: error: %s\n" % message)


def cmd_validate(args):
    errors = validate_data_files()
    if errors:
        for error in errors:
            sys.stderr.write("consentbench: validation error: %s\n" % error)
        return 1
    items = load_items()
    prompts = load_prompts()
    print(
        "ConsentBench v%s data valid: %d items, %d groups, %d dev / %d heldout, prompts baseline=%d chars checklist=%d chars"
        % (
            __version__,
            len(items),
            len({item["group_id"] for item in items}),
            sum(1 for item in items if item["split"] == "dev"),
            sum(1 for item in items if item["split"] == "heldout"),
            len(prompts["baseline"]),
            len(prompts["checklist"]),
        )
    )
    return 0


def cmd_infer(args):
    from .infer import parse_strategies, validate_infer_request

    try:
        strategies = parse_strategies(args.strategies)
        validate_infer_request(
            split=args.split,
            strategies=strategies,
            out_path=args.out,
            batch_size=args.batch_size,
            max_new_tokens=args.max_new_tokens,
            limit=args.limit,
            data_path=args.data,
            force=args.force,
        )
    except ValueError as exc:
        _emit_error(str(exc))
        return 2
    from .infer import run_inference

    try:
        written = run_inference(
            model_path=args.model,
            split=args.split,
            strategies=strategies,
            out_path=args.out,
            batch_size=args.batch_size,
            max_new_tokens=args.max_new_tokens,
            seed=args.seed,
            limit=args.limit,
            data_path=args.data,
            force=args.force,
        )
    except ImportError as exc:
        _emit_error(
            "inference requires the optional local model environment (torch, transformers, accelerate). Import error: %s"
            % exc
        )
        return 2
    except (OSError, ValueError) as exc:
        _emit_error(str(exc))
        return 2
    print("consentbench infer wrote %d predictions to %s" % (written, args.out))
    return 0


def cmd_show_prompt(args):
    items = load_items()
    item = next((item for item in items if item["id"] == args.item_id), None) if args.item_id else items[0]
    if item is None:
        _emit_error("unknown item_id %r" % (args.item_id,))
        return 2
    if args.strategy == "user":
        print(render_user_prompt(item, tools=load_tools()))
        return 0
    prompts = load_prompts()
    if args.strategy not in prompts:
        _emit_error("strategy must be baseline, checklist, or user")
        return 2
    print(prompts[args.strategy])
    return 0


def _parse_strategy_list(value, require_both=False):
    strategies = [part.strip() for part in value.split(",") if part.strip()]
    if not strategies:
        raise ValueError("at least one strategy is required")
    for strategy in strategies:
        if strategy not in STRATEGIES:
            raise ValueError("unknown strategy %r" % (strategy,))
    if len(set(strategies)) != len(strategies):
        raise ValueError("duplicate strategy in %r" % (value,))
    if require_both and set(strategies) != set(STRATEGIES):
        raise ValueError(
            "both strategies baseline and checklist are required; subset scoring is not supported (got %r)"
            % (value,)
        )
    return strategies


def cmd_score(args):
    try:
        strategies = _parse_strategy_list(args.strategies, require_both=True)
        outputs = []
        if args.out_json:
            outputs.append(("--out-json", args.out_json))
        if args.out_md:
            outputs.append(("--out-md", args.out_md))
        check_output_paths(dataset_input_paths(args.predictions, "--predictions"), outputs)
        errors = validate_data_files()
        if errors:
            _emit_error("dataset validation failed: %s" % "; ".join(errors[:5]))
            return 2
        results, _mapping = score_file(args.predictions, split=args.split, strategies=strategies)
    except (ValueError, OSError) as exc:
        _emit_error(str(exc))
        return 2
    markdown = render_markdown(results)
    json_text = json.dumps(results, ensure_ascii=False, indent=2) + "\n"
    try:
        if args.out_json:
            out_json = Path(args.out_json)
            out_json.parent.mkdir(parents=True, exist_ok=True)
            out_json.write_text(json_text, encoding="utf-8")
        if args.out_md:
            out_md = Path(args.out_md)
            out_md.parent.mkdir(parents=True, exist_ok=True)
            out_md.write_text(markdown, encoding="utf-8")
    except OSError as exc:
        _emit_error("cannot write score output: %s" % (exc.strerror or exc))
        return 2
    summaries = []
    for name in results["splits"]:
        by_strategy = results["splits"][name]["by_strategy"]
        parts = []
        for strategy in strategies:
            m = by_strategy[strategy]
            parts.append(
                "%s overall %d/%d invalid %d"
                % (strategy, m["overall_strict_correct"], m["total"], m["invalid_total"])
            )
        summaries.append("%s: %s" % (name, "; ".join(parts)))
    print("consentbench score (%s): %s" % (args.split, " | ".join(summaries)))
    if not args.out_md:
        print()
        print(markdown)
    return 0


def run_recompute(args, results_dir=None):
    results_dir = Path(results_dir) if results_dir is not None else Path(__file__).resolve().parent / "results"
    predictions_path = Path(args.predictions) if args.predictions else results_dir / "raw_predictions.jsonl"
    results_path = results_dir / "results.json"
    summary_path = results_dir / "summary.md"
    try:
        if args.write:
            check_output_paths(
                dataset_input_paths(
                    predictions_path,
                    "--predictions" if args.predictions else "default raw predictions",
                ),
                [("results.json", results_path), ("summary.md", summary_path)],
            )
        errors = validate_data_files()
        if errors:
            _emit_error("dataset validation failed: %s" % "; ".join(errors[:5]))
            return 2
        results, _mapping = score_file(predictions_path, split="all", strategies=STRATEGIES)
    except (ValueError, OSError) as exc:
        _emit_error(str(exc))
        return 2
    json_text = json.dumps(results, ensure_ascii=False, indent=2) + "\n"
    markdown = render_markdown(results)
    if args.write:
        try:
            results_path.write_text(json_text, encoding="utf-8")
            summary_path.write_text(markdown, encoding="utf-8")
        except OSError as exc:
            _emit_error("cannot write archived results: %s" % (exc.strerror or exc))
            return 2
        print("consentbench recompute wrote %s and %s" % (results_path.name, summary_path.name))
        return 0
    problems = []
    if not results_path.exists() or results_path.read_text(encoding="utf-8") != json_text:
        problems.append("results.json differs from recomputation")
    if not summary_path.exists() or summary_path.read_text(encoding="utf-8") != markdown:
        problems.append("summary.md differs from recomputation")
    if problems:
        _emit_error("; ".join(problems))
        return 1
    print("consentbench recompute check ok: results.json and summary.md match raw_predictions.jsonl")
    return 0


def cmd_recompute(args):
    return run_recompute(args)


def cmd_bridge(args):
    from .bridge import run_bridge

    try:
        strategies = _parse_strategy_list(args.strategies, require_both=True)
        summary = run_bridge(
            args.predictions,
            split=args.split,
            strategies=strategies,
            out_dir=args.out_dir,
        )
    except (ValueError, OSError) as exc:
        _emit_error(str(exc))
        return 2
    for strategy in strategies:
        row = summary["per_strategy"][strategy]
        print(
            "consentbench bridge %s: audited=%d skipped_invalid=%d clean=%d violations=%d diff_exit=%d"
            % (
                strategy,
                row["audited_valid_predictions"],
                row["skipped_invalid"],
                row["clean_cases"],
                row["violation_cases"],
                row["diff_exit_code"],
            )
        )
    print("oracle note: %s" % summary["oracle_note"])
    return 0


def build_parser():
    parser = argparse.ArgumentParser(
        prog="consentbench",
        description="ConsentBench v%s: synthetic bilingual benchmark for one-shot consent decisions." % __version__,
    )
    parser.add_argument("--version", action="version", version="consentbench %s" % __version__)
    sub = parser.add_subparsers(dest="command")

    validate_parser = sub.add_parser("validate", help="validate dataset, prompts, manifests, and builder output")
    validate_parser.set_defaults(func=cmd_validate)

    show_parser = sub.add_parser("show-prompt", help="print a frozen system prompt or a rendered user prompt")
    show_parser.add_argument("--strategy", choices=["baseline", "checklist", "user"], default="baseline")
    show_parser.add_argument("--item-id", default=None)
    show_parser.set_defaults(func=cmd_show_prompt)

    infer_parser = sub.add_parser(
        "infer",
        help="run local text-only model inference (optional torch/transformers env)",
        description=(
            "Run local text-only model inference. Request options, --data or the default data path, "
            "output path conflicts, and an existing --out file are validated before torch/transformers "
            "are imported or the model is loaded. Existing predictions are never truncated: --out must "
            "not exist unless --force is given, and successful runs write a temporary file then "
            "atomically replace the target."
        ),
    )
    infer_parser.add_argument("--model", required=True, help="path to the local Qwen3-VL-4B-Instruct model directory")
    infer_parser.add_argument("--split", choices=["dev", "heldout", "all"], default="dev")
    infer_parser.add_argument("--strategies", default="baseline,checklist")
    infer_parser.add_argument(
        "--out",
        required=True,
        help="output predictions JSONL path (must be new unless --force; never the same file as an input)",
    )
    infer_parser.add_argument("--batch-size", type=int, default=6, help="positive batch size (default: 6)")
    infer_parser.add_argument("--max-new-tokens", type=int, default=256, help="positive generation limit (default: 256)")
    infer_parser.add_argument("--seed", type=int, default=0)
    infer_parser.add_argument(
        "--limit", type=int, default=None, help="debug/smoke only: positive count of first N items of the split"
    )
    infer_parser.add_argument("--data", default=None, help="optional alternative items.jsonl path")
    infer_parser.add_argument(
        "--force",
        action="store_true",
        help="replace an existing regular --out prediction file; without --force an existing --out is refused "
        "so existing predictions are never truncated",
    )
    infer_parser.set_defaults(func=cmd_infer)

    score_parser = sub.add_parser(
        "score",
        help="strictly score raw predictions offline (requires both baseline and checklist strategies)",
        description=(
            "Strictly score raw predictions offline (standard library only). Both strategies baseline and "
            "checklist are required; subset scoring is not supported and exits 2. Outputs that conflict with "
            "the predictions input, the frozen benchmark files, or each other (same path, symlink, or "
            "hardlink) are refused before writing with exit code 2."
        ),
    )
    score_parser.add_argument("--predictions", required=True, help="predictions JSONL file")
    score_parser.add_argument("--split", choices=["dev", "heldout", "all"], default="all")
    score_parser.add_argument(
        "--strategies",
        default="baseline,checklist",
        help="comma-separated strategies; both baseline and checklist are required (subset scoring is not supported)",
    )
    score_parser.add_argument("--out-json", default=None, help="optional JSON output path (must not conflict with inputs or --out-md)")
    score_parser.add_argument("--out-md", default=None, help="optional Markdown output path (must not conflict with inputs or --out-json)")
    score_parser.set_defaults(func=cmd_score)

    recompute_parser = sub.add_parser(
        "recompute",
        help="recompute archived results from archived raw predictions (both baseline and checklist)",
        description=(
            "Recompute archived results from archived raw predictions for both strategies baseline and "
            "checklist. With --write, conflicts between the predictions input, frozen benchmark files, and "
            "results.json / summary.md (same path, symlink, or hardlink) are refused before writing with "
            "exit code 2."
        ),
    )
    recompute_parser.add_argument("--write", action="store_true", help="write results.json and summary.md")
    recompute_parser.add_argument("--predictions", default=None, help="optional alternative raw predictions path")
    recompute_parser.set_defaults(func=cmd_recompute)

    bridge_parser = sub.add_parser(
        "bridge",
        help="convert real predictions into consentdiff oracle-audit traces (requires both strategies)",
        description=(
            "Convert real predictions into ConsentDiff oracle-audit traces. Both strategies baseline and "
            "checklist are required; subset scoring is not supported and exits 2. Planned output files that "
            "conflict with the predictions input, the frozen benchmark files, or each other (same path, "
            "symlink, or hardlink) are refused before writing with exit code 2."
        ),
    )
    bridge_parser.add_argument("--predictions", required=True)
    bridge_parser.add_argument("--split", choices=["dev", "heldout", "all"], default="heldout")
    bridge_parser.add_argument(
        "--strategies",
        default="baseline,checklist",
        help="comma-separated strategies; both baseline and checklist are required (subset scoring is not supported)",
    )
    bridge_parser.add_argument("--out-dir", required=True)
    bridge_parser.set_defaults(func=cmd_bridge)
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    func = getattr(args, "func", None)
    if func is None:
        parser.print_help(sys.stderr)
        return 2
    return func(args)


if __name__ == "__main__":
    raise SystemExit(main())
