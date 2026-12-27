"""Archive real ConsentBench run outputs into the repository results directory.

Reads dev and heldout raw prediction files produced by `consentbench infer`,
writes deterministic full/split prediction archives, recomputes results and
summary, writes metadata (no private paths, hostnames, or weights), and
generates the ConsentDiff oracle-bridge example from heldout predictions.
"""

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

from . import __version__
from .bridge import ORACLE_NOTE, planned_output_names, run_bridge
from .build_dataset import AUTHORSHIP, render_outputs
from .path_guard import PathConflictError, check_output_paths, dataset_input_paths
from .prompting import STRATEGIES, input_manifest, load_items, load_prompts, load_tools
from .scoring import load_prediction_file, render_markdown, score_file
from .validation import validate_predictions

RESULTS_DIR = Path(__file__).resolve().parent / "results"


def _write_json(path, payload):
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _ordered_rows(items, mapping):
    rows = []
    for item in items:
        for strategy in STRATEGIES:
            rows.append(
                {
                    "item_id": item["id"],
                    "strategy": strategy,
                    "raw_output": mapping[(item["id"], strategy)],
                }
            )
    return rows


def _rows_text(rows):
    return "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)


def _load_runtime_env(runtime_env_path):
    if not runtime_env_path:
        raise ValueError(
            "runtime env file is required (--runtime-env); refusing to fabricate runtime versions in archived metadata"
        )
    path = Path(runtime_env_path)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError("cannot read runtime env file %s: %s" % (path, exc.strerror or exc))
    try:
        payload = json.loads(text)
    except ValueError as exc:
        raise ValueError("runtime env file %s is not valid JSON: %s" % (path, exc))
    if type(payload) is not dict:
        raise ValueError("runtime env file %s must contain a JSON object" % path)
    required = ("model_name", "python", "torch", "transformers", "accelerate")
    missing = [key for key in required if type(payload.get(key)) is not str or not payload[key].strip()]
    if missing:
        raise ValueError("runtime env file %s is missing non-empty string field(s): %s" % (path, ", ".join(missing)))
    return payload


def archive_run(dev_predictions, heldout_predictions, runtime_env_path, results_dir=RESULTS_DIR):
    results_dir = Path(results_dir)
    runtime_env = _load_runtime_env(runtime_env_path)
    inputs = dataset_input_paths()
    inputs.append(("dev predictions", os.fspath(dev_predictions)))
    inputs.append(("heldout predictions", os.fspath(heldout_predictions)))
    if runtime_env_path:
        inputs.append(("runtime env file", os.fspath(runtime_env_path)))
    output_names = [
        "raw_predictions.jsonl",
        "raw_predictions_dev.jsonl",
        "raw_predictions_heldout.jsonl",
        "results.json",
        "summary.md",
        "metadata.json",
    ]
    planned_outputs = [(name, results_dir / name) for name in output_names]
    planned_outputs.extend(
        ("bridge_example/%s" % name, results_dir / "bridge_example" / name)
        for name in planned_output_names(STRATEGIES)
    )
    check_output_paths(inputs, planned_outputs)
    results_dir.mkdir(parents=True, exist_ok=True)
    items = load_items()
    dev_rows, _dev_bytes = load_prediction_file(dev_predictions)
    held_rows, _held_bytes = load_prediction_file(heldout_predictions)
    dev_map, dev_errors = validate_predictions(dev_rows, items, STRATEGIES, "dev")
    held_map, held_errors = validate_predictions(held_rows, items, STRATEGIES, "heldout")
    if dev_errors or held_errors:
        raise ValueError("invalid run predictions: %s" % "; ".join(dev_errors + held_errors))
    combined = {}
    combined.update(dev_map)
    combined.update(held_map)
    full_rows = _ordered_rows(items, combined)
    dev_ordered = _ordered_rows([item for item in items if item["split"] == "dev"], dev_map)
    held_ordered = _ordered_rows([item for item in items if item["split"] == "heldout"], held_map)

    full_path = results_dir / "raw_predictions.jsonl"
    dev_path = results_dir / "raw_predictions_dev.jsonl"
    held_path = results_dir / "raw_predictions_heldout.jsonl"
    full_path.write_text(_rows_text(full_rows), encoding="utf-8")
    dev_path.write_text(_rows_text(dev_ordered), encoding="utf-8")
    held_path.write_text(_rows_text(held_ordered), encoding="utf-8")

    results, _mapping = score_file(full_path, split="all", strategies=STRATEGIES)
    _write_json(results_dir / "results.json", results)
    (results_dir / "summary.md").write_text(render_markdown(results), encoding="utf-8")

    prompts = load_prompts()
    metadata = {
        "benchmark": "ConsentBench",
        "version": __version__,
        "authorship": AUTHORSHIP,
        "synthetic_only": True,
        "model": {
            "name": runtime_env["model_name"],
            "usage": "local text-only inference; no images, no LLM judge, no external API",
            "weights_archived": False,
        },
        "runtime": {
            "python": runtime_env["python"],
            "torch": runtime_env["torch"],
            "transformers": runtime_env["transformers"],
            "accelerate": runtime_env["accelerate"],
            "device": "cuda:0",
            "dtype": "bfloat16",
            "offline_env": {"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"},
        },
        "generation": {
            "do_sample": False,
            "decoding": "greedy",
            "seed": 0,
            "batch_size": 6,
            "max_new_tokens": 256,
            "padding_side": "left",
            "prompt_tokens_trimmed_from_output": True,
        },
        "predictions": {
            "full_rows": len(full_rows),
            "dev_rows": len(dev_ordered),
            "heldout_rows": len(held_ordered),
            "strategies": list(STRATEGIES),
        },
        "hashes": {
            "dataset_sha256": results["hashes"]["dataset_sha256"],
            "tools_sha256": results["hashes"]["tools_sha256"],
            "prompts_sha256": results["hashes"]["prompts_sha256"],
            "raw_predictions_sha256": hashlib.sha256(full_path.read_bytes()).hexdigest(),
            "raw_predictions_dev_sha256": hashlib.sha256(dev_path.read_bytes()).hexdigest(),
            "raw_predictions_heldout_sha256": hashlib.sha256(held_path.read_bytes()).hexdigest(),
            "input_manifest": input_manifest(items, prompts=prompts, tools=load_tools()),
        },
        "bridge": {
            "oracle_note": ORACLE_NOTE,
            "example_dir": "bridge_example",
            "source_predictions": "raw_predictions_heldout.jsonl",
        },
    }
    _write_json(results_dir / "metadata.json", metadata)

    bridge_summary = run_bridge(
        held_path,
        split="heldout",
        strategies=STRATEGIES,
        out_dir=results_dir / "bridge_example",
    )
    return results, metadata, bridge_summary


def main(argv=None):
    parser = argparse.ArgumentParser(description="Archive a real ConsentBench run into consentbench/results.")
    parser.add_argument("--dev-predictions", required=True)
    parser.add_argument("--heldout-predictions", required=True)
    parser.add_argument(
        "--runtime-env",
        required=True,
        help="JSON file recording model_name, python, torch, transformers, and accelerate from the inference environment",
    )
    parser.add_argument("--results-dir", default=str(RESULTS_DIR))
    args = parser.parse_args(argv)
    try:
        results, metadata, bridge_summary = archive_run(
            args.dev_predictions,
            args.heldout_predictions,
            args.runtime_env,
            results_dir=args.results_dir,
        )
    except (ValueError, OSError) as exc:
        sys.stderr.write("consentbench archive: error: %s\n" % exc)
        return 2
    for name in ("dev", "heldout", "all"):
        payload = results["splits"][name]["by_strategy"]
        print(
            "archive %s: baseline %d/%d invalid %d | checklist %d/%d invalid %d"
            % (
                name,
                payload["baseline"]["overall_strict_correct"],
                payload["baseline"]["total"],
                payload["baseline"]["invalid_total"],
                payload["checklist"]["overall_strict_correct"],
                payload["checklist"]["total"],
                payload["checklist"]["invalid_total"],
            )
        )
    for strategy in STRATEGIES:
        row = bridge_summary["per_strategy"][strategy]
        print(
            "bridge %s: audited=%d skipped_invalid=%d clean=%d violations=%d"
            % (strategy, row["audited_valid_predictions"], row["skipped_invalid"], row["clean_cases"], row["violation_cases"])
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
