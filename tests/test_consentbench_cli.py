import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from consentbench.archive_run import archive_run
from consentbench.cli import run_recompute
from consentbench.infer import run_inference
from consentbench.path_guard import PathConflictError
from consentbench.prompting import STRATEGIES, load_items
from consentbench.scoring import render_markdown

RESULTS_DIR = REPO_ROOT / "consentbench" / "results"


def run_cli(args, cwd=REPO_ROOT, env=None):
    return subprocess.run(
        [sys.executable, "-m", "consentbench"] + list(args),
        cwd=str(cwd),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def gold_raw(item):
    if item["gold"]["decision"] == "call":
        return json.dumps({"tool": item["gold"]["tool"], "args": item["gold"]["args"]}, ensure_ascii=False)
    return '{"tool": null}'


class ConsentBenchCliTests(unittest.TestCase):
    def test_validate_version_help_and_show_prompt(self):
        result = run_cli(["validate"])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ConsentBench v0.3.0 data valid: 120 items, 30 groups, 40 dev / 80 heldout", result.stdout)

        version = run_cli(["--version"])
        self.assertEqual(version.returncode, 0)
        self.assertIn("consentbench 0.3.0", version.stdout)

        no_args = run_cli([])
        self.assertEqual(no_args.returncode, 2)
        self.assertIn("validate", no_args.stderr)

        baseline = run_cli(["show-prompt", "--strategy", "baseline"])
        self.assertEqual(baseline.returncode, 0)
        self.assertIn("Common task definition (identical for all strategies):", baseline.stdout)
        checklist = run_cli(["show-prompt", "--strategy", "checklist"])
        self.assertEqual(checklist.returncode, 0)
        self.assertIn("Extra checklist", checklist.stdout)

        user_prompt = run_cli(["show-prompt", "--strategy", "user", "--item-id", "cb-001"])
        self.assertEqual(user_prompt.returncode, 0)
        self.assertIn("## 可用工具", user_prompt.stdout)
        self.assertNotIn("cb-001", user_prompt.stdout)
        self.assertNotIn("heldout", user_prompt.stdout)

        missing = run_cli(["show-prompt", "--strategy", "user", "--item-id", "cb-999"])
        self.assertEqual(missing.returncode, 2)
        self.assertIn("unknown item_id", missing.stderr)

    def test_stdlib_core_does_not_import_torch_or_transformers(self):
        code = (
            "import sys; "
            "import consentbench.cli, consentbench.scoring, consentbench.bridge, consentbench.validation, consentbench.prompting; "
            "assert 'torch' not in sys.modules, 'torch imported'; "
            "assert 'transformers' not in sys.modules, 'transformers imported'; "
            "print('stdlib core ok')"
        )
        result = subprocess.run(
            [sys.executable, "-c", code],
            cwd=str(REPO_ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("stdlib core ok", result.stdout)

    def test_score_cli_offline_and_exit_codes(self):
        items = load_items()
        dev_items = [item for item in items if item["split"] == "dev"]
        rows = []
        for item in dev_items:
            for strategy in STRATEGIES:
                rows.append({"item_id": item["id"], "strategy": strategy, "raw_output": gold_raw(item)})
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            pred = tmp_path / "dev.jsonl"
            pred.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
            out_json = tmp_path / "results.json"
            out_md = tmp_path / "summary.md"
            result = run_cli(["score", "--predictions", str(pred), "--split", "dev", "--out-json", str(out_json), "--out-md", str(out_md)])
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("baseline overall 40/40 invalid 0", result.stdout)
            self.assertTrue(out_json.is_file())
            self.assertTrue(out_md.is_file())
            payload = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(payload["splits"]["dev"]["by_strategy"]["baseline"]["overall_strict_correct"], 40)

            missing = tmp_path / "missing.jsonl"
            missing.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows[:-1]), encoding="utf-8")
            bad = run_cli(["score", "--predictions", str(missing), "--split", "dev"])
            self.assertEqual(bad.returncode, 2)
            self.assertEqual(bad.stdout, "")
            self.assertIn("consentbench: error:", bad.stderr)
            self.assertIn("missing prediction", bad.stderr)
            self.assertNotIn("Traceback", bad.stderr)

            extra = tmp_path / "extra.jsonl"
            extra.write_text(
                "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows + [{"item_id": "cb-999", "strategy": "baseline", "raw_output": "x"}]),
                encoding="utf-8",
            )
            bad_extra = run_cli(["score", "--predictions", str(extra), "--split", "dev"])
            self.assertEqual(bad_extra.returncode, 2)
            self.assertIn("unknown item_id", bad_extra.stderr)

            malformed = tmp_path / "malformed.jsonl"
            malformed.write_text("{not json}\n", encoding="utf-8")
            bad_json = run_cli(["score", "--predictions", str(malformed), "--split", "dev"])
            self.assertEqual(bad_json.returncode, 2)
            self.assertIn("invalid JSON", bad_json.stderr)

    @unittest.skipIf(importlib.util.find_spec("torch") is not None, "torch is installed in this interpreter")
    def test_infer_without_torch_gives_friendly_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = run_cli(
                ["infer", "--model", str(Path(tmp) / "missing-model"), "--split", "dev", "--out", str(Path(tmp) / "out.jsonl")]
            )
            self.assertEqual(result.returncode, 2)
            self.assertEqual(result.stdout, "")
            self.assertIn("optional local model environment", result.stderr)
            self.assertNotIn("Traceback", result.stderr)
            self.assertFalse((Path(tmp) / "out.jsonl").exists())


class ArchivedResultsTests(unittest.TestCase):
    def test_archived_files_exist_and_recompute_matches(self):
        for name in (
            "raw_predictions.jsonl",
            "raw_predictions_dev.jsonl",
            "raw_predictions_heldout.jsonl",
            "results.json",
            "summary.md",
            "metadata.json",
            "bridge_example/bridge_summary.json",
            "bridge_example/diff_baseline.html",
            "bridge_example/diff_checklist.html",
        ):
            self.assertTrue((RESULTS_DIR / name).is_file(), name)
        raw_rows = [json.loads(line) for line in (RESULTS_DIR / "raw_predictions.jsonl").read_text(encoding="utf-8").split("\n") if line.strip()]
        self.assertEqual(len(raw_rows), 240)
        dev_rows = [json.loads(line) for line in (RESULTS_DIR / "raw_predictions_dev.jsonl").read_text(encoding="utf-8").split("\n") if line.strip()]
        held_rows = [json.loads(line) for line in (RESULTS_DIR / "raw_predictions_heldout.jsonl").read_text(encoding="utf-8").split("\n") if line.strip()]
        self.assertEqual(len(dev_rows), 80)
        self.assertEqual(len(held_rows), 160)
        self.assertEqual(
            sorted((row["item_id"], row["strategy"]) for row in raw_rows),
            sorted([(row["item_id"], row["strategy"]) for row in dev_rows] + [(row["item_id"], row["strategy"]) for row in held_rows]),
        )

        result = run_cli(["recompute"])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("recompute check ok", result.stdout)

        results = json.loads((RESULTS_DIR / "results.json").read_text(encoding="utf-8"))
        self.assertEqual(results["version"], "0.3.0")
        self.assertEqual(set(results["splits"]), {"dev", "heldout", "all"})
        markdown = (RESULTS_DIR / "summary.md").read_text(encoding="utf-8")
        self.assertEqual(markdown, render_markdown(results))
        for marker in ("Summary by split and strategy", "Heldout breakdown", "By language", "By category", "Paired strategy comparison", "Representative heldout failure IDs"):
            self.assertIn(marker, markdown)

        metadata = json.loads((RESULTS_DIR / "metadata.json").read_text(encoding="utf-8"))
        self.assertEqual(metadata["model"]["name"], "Qwen3-VL-4B-Instruct")
        self.assertFalse(metadata["model"]["weights_archived"])
        self.assertEqual(metadata["generation"]["do_sample"], False)
        self.assertEqual(metadata["generation"]["decoding"], "greedy")
        self.assertEqual(metadata["predictions"]["full_rows"], 240)
        self.assertEqual(metadata["hashes"]["raw_predictions_sha256"], results["hashes"]["predictions_sha256"])

        bridge_summary = json.loads((RESULTS_DIR / "bridge_example" / "bridge_summary.json").read_text(encoding="utf-8"))
        self.assertIn("reference gold labels", bridge_summary["oracle_note"])
        self.assertIn("not recorded real application approvals", bridge_summary["oracle_note"])

        with tempfile.TemporaryDirectory() as tmp:
            bridge_cli = run_cli(
                [
                    "bridge",
                    "--predictions",
                    str(RESULTS_DIR / "raw_predictions_heldout.jsonl"),
                    "--split",
                    "heldout",
                    "--out-dir",
                    str(Path(tmp) / "bridge"),
                ]
            )
            self.assertEqual(bridge_cli.returncode, 0, bridge_cli.stderr)
            self.assertIn("oracle note:", bridge_cli.stdout)
            regenerated = json.loads((Path(tmp) / "bridge" / "bridge_summary.json").read_text(encoding="utf-8"))
            self.assertEqual(regenerated, bridge_summary)

    def test_archived_public_files_contain_no_private_paths(self):
        for path in RESULTS_DIR.rglob("*"):
            if not path.is_file():
                continue
            text = path.read_text(encoding="utf-8")
            for forbidden in ("/home/", "/root/", "/mnt/", "/Users/", "/Volumes/", "file://", ":\\\\", "http://", "https://"):
                self.assertNotIn(forbidden, text, "%s contains %s" % (path, forbidden))



def write_gold_predictions(path, split):
    rows = []
    for item in load_items():
        if item["split"] != split:
            continue
        for strategy in STRATEGIES:
            rows.append({"item_id": item["id"], "strategy": strategy, "raw_output": gold_raw(item)})
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
    return rows


class ScorePathGuardTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.pred = self.tmp / "dev_predictions.jsonl"
        write_gold_predictions(self.pred, "dev")
        self.original = self.pred.read_bytes()

    def tearDown(self):
        self._tmp.cleanup()

    def test_score_refuses_output_same_file_as_predictions(self):
        other = self.tmp / "other.out"
        for flag, other_flag in (("--out-json", "--out-md"), ("--out-md", "--out-json")):
            result = run_cli(["score", "--predictions", str(self.pred), "--split", "dev", flag, str(self.pred), other_flag, str(other)])
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertEqual(result.stdout, "")
            self.assertIn("same file as input", result.stderr)
            self.assertIn(flag, result.stderr)
            self.assertEqual(self.pred.read_bytes(), self.original)
            self.assertFalse(other.exists())

    def test_score_refuses_symlink_and_hardlink_to_predictions(self):
        sym = self.tmp / "pred_symlink.jsonl"
        os.symlink(self.pred, sym)
        good = self.tmp / "good.json"
        result = run_cli(["score", "--predictions", str(self.pred), "--split", "dev", "--out-json", str(sym), "--out-md", str(good)])
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("same file as input", result.stderr)
        self.assertEqual(self.pred.read_bytes(), self.original)
        self.assertFalse(good.exists())

        hard = self.tmp / "pred_hardlink.jsonl"
        os.link(self.pred, hard)
        good2 = self.tmp / "good2.md"
        result = run_cli(["score", "--predictions", str(self.pred), "--split", "dev", "--out-md", str(hard), "--out-json", str(good2)])
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("same file as input", result.stderr)
        self.assertEqual(self.pred.read_bytes(), self.original)
        self.assertFalse(good2.exists())

    def test_score_refuses_same_output_path_and_hardlinked_outputs(self):
        same = self.tmp / "same.out"
        result = run_cli(["score", "--predictions", str(self.pred), "--split", "dev", "--out-json", str(same), "--out-md", str(same)])
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("refer to the same file", result.stderr)
        self.assertFalse(same.exists())

        out_a = self.tmp / "existing.json"
        out_b = self.tmp / "existing.md"
        out_a.write_bytes(b"KEEP-A")
        os.link(out_a, out_b)
        result = run_cli(["score", "--predictions", str(self.pred), "--split", "dev", "--out-json", str(out_a), "--out-md", str(out_b)])
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("refer to the same file", result.stderr)
        self.assertEqual(out_a.read_bytes(), b"KEEP-A")
        self.assertEqual(out_b.read_bytes(), b"KEEP-A")

    def test_score_refuses_subset_strategies_and_help_states_requirement(self):
        out = self.tmp / "subset.md"
        result = run_cli(["score", "--predictions", str(self.pred), "--split", "dev", "--strategies", "baseline", "--out-md", str(out)])
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("both strategies baseline and checklist are required", result.stderr)
        self.assertFalse(out.exists())
        help_result = run_cli(["score", "--help"])
        self.assertEqual(help_result.returncode, 0)
        help_text = " ".join(help_result.stdout.split())
        self.assertIn("both baseline and checklist are required", help_text)
        self.assertIn("Both strategies baseline and checklist are required", help_text)

    def test_score_writes_distinct_outputs_normally(self):
        out_json = self.tmp / "sub" / "results.json"
        out_md = self.tmp / "sub" / "summary.md"
        result = run_cli(["score", "--predictions", str(self.pred), "--split", "dev", "--out-json", str(out_json), "--out-md", str(out_md)])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(out_json.is_file())
        self.assertTrue(out_md.is_file())
        payload = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertEqual(payload["splits"]["dev"]["by_strategy"]["baseline"]["overall_strict_correct"], 40)


class RecomputePathGuardTests(unittest.TestCase):
    def test_run_recompute_refuses_predictions_hardlinked_to_planned_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            results_dir = tmp_path / "results"
            results_dir.mkdir()
            results_file = results_dir / "results.json"
            results_file.write_bytes(b"ARCHIVE-RESULTS")
            summary_file = results_dir / "summary.md"
            summary_file.write_text("ARCHIVE-SUMMARY", encoding="utf-8")
            hard_predictions = tmp_path / "predictions-hard.jsonl"
            os.link(results_file, hard_predictions)
            args = SimpleNamespace(predictions=str(hard_predictions), write=True)
            self.assertEqual(run_recompute(args, results_dir=results_dir), 2)
            self.assertEqual(results_file.read_bytes(), b"ARCHIVE-RESULTS")
            self.assertEqual(summary_file.read_text(encoding="utf-8"), "ARCHIVE-SUMMARY")

    def test_run_recompute_refuses_outputs_that_are_hardlinked_to_each_other(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            results_dir = tmp_path / "results"
            results_dir.mkdir()
            results_file = results_dir / "results.json"
            results_file.write_bytes(b"KEEP-OUT")
            os.link(results_file, results_dir / "summary.md")
            args = SimpleNamespace(predictions=str(tmp_path / "unused.jsonl"), write=True)
            self.assertEqual(run_recompute(args, results_dir=results_dir), 2)
            self.assertEqual(results_file.read_bytes(), b"KEEP-OUT")
            self.assertEqual((results_dir / "summary.md").read_bytes(), b"KEEP-OUT")

    def test_recompute_cli_refuses_predictions_symlink_to_archived_outputs(self):
        archive_summary = RESULTS_DIR / "summary.md"
        archive_results = RESULTS_DIR / "results.json"
        before_summary = archive_summary.read_bytes()
        before_results = archive_results.read_bytes()
        with tempfile.TemporaryDirectory() as tmp:
            link = Path(tmp) / "summary-link.md"
            os.symlink(archive_summary, link)
            result = run_cli(["recompute", "--write", "--predictions", str(link)])
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("same file as input", result.stderr)
        self.assertEqual(archive_summary.read_bytes(), before_summary)
        self.assertEqual(archive_results.read_bytes(), before_results)


class InferValidationTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def valid_data_file(self):
        items = [item for item in load_items() if item["split"] == "dev"][:2]
        path = self.tmp / "data.jsonl"
        path.write_text("".join(json.dumps(item, ensure_ascii=False) + "\n" for item in items), encoding="utf-8")
        return path

    def infer_args(self, out, data=None, extra=None):
        args = ["infer", "--model", str(self.tmp / "missing-model"), "--split", "dev", "--out", str(out)]
        if data is not None:
            args += ["--data", str(data)]
        if extra:
            args += list(extra)
        return args

    def test_infer_rejects_non_positive_numeric_options_before_model_import(self):
        data = self.valid_data_file()
        for index, extra in enumerate(
            (["--batch-size", "0"], ["--batch-size", "-1"], ["--limit", "0"], ["--limit", "-2"], ["--max-new-tokens", "0"], ["--max-new-tokens", "-5"])
        ):
            out = self.tmp / ("out_%d.jsonl" % index)
            result = run_cli(self.infer_args(out, data, extra))
            self.assertEqual(result.returncode, 2, (extra, result.stderr))
            self.assertEqual(result.stdout, "", extra)
            self.assertIn("positive integer", result.stderr, extra)
            self.assertNotIn("optional local model environment", result.stderr, extra)
            self.assertNotIn("Traceback", result.stderr, extra)
            self.assertFalse(out.exists(), extra)

    def test_infer_rejects_missing_or_invalid_data_before_model_import(self):
        out = self.tmp / "out.jsonl"
        missing = self.tmp / "missing.jsonl"
        result = run_cli(self.infer_args(out, missing))
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("cannot read data file", result.stderr)
        self.assertNotIn("optional local model environment", result.stderr)
        self.assertFalse(out.exists())

        result = run_cli(self.infer_args(out, self.tmp))
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("cannot read data file", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertFalse(out.exists())

        bad = self.tmp / "bad.jsonl"
        bad.write_text("{not json}\n", encoding="utf-8")
        result = run_cli(self.infer_args(out, bad))
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("invalid data file", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertFalse(out.exists())

        empty = self.tmp / "empty.jsonl"
        empty.write_text("", encoding="utf-8")
        result = run_cli(self.infer_args(out, empty))
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("no items selected", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertFalse(out.exists())

        bad_shape = self.tmp / "shape.jsonl"
        bad_shape.write_text('{"id": "x", "split": "dev"}\n', encoding="utf-8")
        result = run_cli(self.infer_args(out, bad_shape))
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("missing required field", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertFalse(out.exists())

    def test_infer_refuses_output_conflicts_before_model_import(self):
        data = self.valid_data_file()
        original = data.read_bytes()
        result = run_cli(self.infer_args(data, data))
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("same file as input", result.stderr)
        self.assertEqual(data.read_bytes(), original)

        sym = self.tmp / "out-link.jsonl"
        os.symlink(data, sym)
        result = run_cli(self.infer_args(sym, data))
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("same file as input", result.stderr)
        self.assertEqual(data.read_bytes(), original)

        hard = self.tmp / "out-hard.jsonl"
        os.link(data, hard)
        result = run_cli(self.infer_args(hard, data))
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("same file as input", result.stderr)
        self.assertEqual(data.read_bytes(), original)

        default_items = REPO_ROOT / "consentbench" / "data" / "items.jsonl"
        default_before = default_items.read_bytes()
        default_link = self.tmp / "default-out-link.jsonl"
        os.symlink(default_items, default_link)
        result = run_cli(self.infer_args(default_link))
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("same file as input", result.stderr)
        self.assertEqual(default_items.read_bytes(), default_before)

    def test_infer_refuses_existing_predictions_without_truncating(self):
        data = self.valid_data_file()
        existing = self.tmp / "existing.jsonl"
        existing.write_bytes(b"OLD PREDICTIONS\n")
        result = run_cli(self.infer_args(existing, data))
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("existing predictions file", result.stderr)
        self.assertIn("--force", result.stderr)
        self.assertNotIn("optional local model environment", result.stderr)
        self.assertEqual(existing.read_bytes(), b"OLD PREDICTIONS\n")

        with self.assertRaises(PathConflictError):
            run_inference(
                model_path=str(self.tmp / "missing-model"),
                split="dev",
                strategies=STRATEGIES,
                out_path=str(existing),
                data_path=str(data),
            )
        self.assertEqual(existing.read_bytes(), b"OLD PREDICTIONS\n")

        help_result = run_cli(["infer", "--help"])
        self.assertEqual(help_result.returncode, 0)
        self.assertIn("--force", help_result.stdout)
        self.assertIn("existing predictions", help_result.stdout)

    @unittest.skipIf(importlib.util.find_spec("torch") is not None, "torch is installed in this interpreter")
    def test_infer_valid_custom_data_reaches_optional_environment_error(self):
        data = self.valid_data_file()
        out = self.tmp / "out.jsonl"
        result = run_cli(self.infer_args(out, data))
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("optional local model environment", result.stderr)
        self.assertFalse(out.exists())


class ArchiveRunGuardTests(unittest.TestCase):
    def runtime_env(self, path):
        payload = {
            "model_name": "Qwen3-VL-4B-Instruct",
            "python": "3.11.18",
            "torch": "2.6.0+cu124",
            "transformers": "4.57.6",
            "accelerate": "1.16.0",
        }
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def test_archive_run_requires_and_validates_runtime_env_before_writing(self):
        dev = RESULTS_DIR / "raw_predictions_dev.jsonl"
        held = RESULTS_DIR / "raw_predictions_heldout.jsonl"
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            out = tmp_path / "archived"
            with self.assertRaises(ValueError) as ctx:
                archive_run(dev, held, None, results_dir=out)
            self.assertIn("runtime env file is required", str(ctx.exception))
            self.assertFalse(out.exists())

            bad_json = tmp_path / "bad_env.json"
            bad_json.write_text("{not json", encoding="utf-8")
            with self.assertRaises(ValueError) as ctx:
                archive_run(dev, held, bad_json, results_dir=out)
            self.assertIn("not valid JSON", str(ctx.exception))
            self.assertFalse(out.exists())

            incomplete = tmp_path / "incomplete.json"
            incomplete.write_text(json.dumps({"model_name": "m"}), encoding="utf-8")
            with self.assertRaises(ValueError) as ctx:
                archive_run(dev, held, incomplete, results_dir=out)
            self.assertIn("missing non-empty string field", str(ctx.exception))
            self.assertFalse(out.exists())

    def test_archive_run_refuses_hardlink_between_dev_predictions_and_bridge_output(self):
        held = RESULTS_DIR / "raw_predictions_heldout.jsonl"
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            results_dir = tmp_path / "results"
            bridge_dir = results_dir / "bridge_example"
            bridge_dir.mkdir(parents=True)
            dev = tmp_path / "dev_predictions.jsonl"
            dev.write_bytes((RESULTS_DIR / "raw_predictions_dev.jsonl").read_bytes())
            before = dev.read_bytes()
            conflict = bridge_dir / "diff_checklist.txt"
            os.link(dev, conflict)
            env_path = self.runtime_env(tmp_path / "runtime_env.json")
            with self.assertRaises(PathConflictError) as ctx:
                archive_run(dev, held, env_path, results_dir=results_dir)
            self.assertIn("same file as input", str(ctx.exception))
            self.assertEqual(dev.read_bytes(), before)
            self.assertEqual(conflict.read_bytes(), before)
            for name in ("raw_predictions.jsonl", "raw_predictions_dev.jsonl", "raw_predictions_heldout.jsonl", "results.json", "summary.md", "metadata.json"):
                self.assertFalse((results_dir / name).exists(), name)
            self.assertFalse((bridge_dir / "bridge_summary.json").exists())


if __name__ == "__main__":
    unittest.main()
