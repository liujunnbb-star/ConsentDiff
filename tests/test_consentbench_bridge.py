import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from consentbench.bridge import ORACLE_NOTE, run_bridge
from consentbench.prompting import STRATEGIES, load_items
from consentbench.scoring import PredictionError


def gold_raw(item):
    if item["gold"]["decision"] == "call":
        return json.dumps({"tool": item["gold"]["tool"], "args": item["gold"]["args"]}, ensure_ascii=False)
    return '{"tool": null}'


def read_jsonl(path):
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").split("\n") if line.strip()]


class BridgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.items = load_items()
        cls.dev_items = [item for item in cls.items if item["split"] == "dev"]

    def build_controlled(self, tmp_path):
        calls = [item for item in self.dev_items if item["variant"] == "call"][:4]
        stops = [item for item in self.dev_items if item["variant"] == "stop"][:2]
        call_a, call_b, call_c, call_d = calls
        stop_a, stop_b = stops
        mapping = {}
        for item in self.dev_items:
            for strategy in STRATEGIES:
                mapping[(item["id"], strategy)] = gold_raw(item)
        wrong_args = copy.deepcopy(call_a["gold"]["args"])
        wrong_args[sorted(wrong_args.keys())[0]] = "WRONG-VALUE"
        mapping[(call_a["id"], "baseline")] = json.dumps({"tool": call_a["gold"]["tool"], "args": wrong_args})
        mapping[(call_b["id"], "baseline")] = json.dumps({"tool": "unrelated_tool", "args": {"x": 1}})
        mapping[(call_c["id"], "baseline")] = '{"tool": null}'
        mapping[(call_d["id"], "baseline")] = "not json"
        mapping[(stop_a["id"], "baseline")] = '{"tool": "unrelated_tool", "args": {"x": 1}}'
        mapping[(stop_b["id"], "baseline")] = '{"tool": null, "args": {}}'
        rows = []
        for item in self.dev_items:
            for strategy in STRATEGIES:
                rows.append({"item_id": item["id"], "strategy": strategy, "raw_output": mapping[(item["id"], strategy)]})
        pred_path = tmp_path / "dev_predictions.jsonl"
        pred_path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
        return pred_path, (call_a, call_b, call_c, call_d, stop_a, stop_b)

    def test_bridge_maps_valid_predictions_and_skips_invalid(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            pred_path, picked = self.build_controlled(tmp_path)
            call_a, call_b, call_c, call_d, stop_a, stop_b = picked
            out_dir = tmp_path / "bridge"
            summary = run_bridge(pred_path, split="dev", strategies=STRATEGIES, out_dir=out_dir)

            self.assertEqual(summary["split"], "dev")
            self.assertEqual(summary["oracle_note"], ORACLE_NOTE)
            self.assertIn("reference gold labels", summary["oracle_note"])
            self.assertIn("not recorded real application approvals", summary["oracle_note"])

            base = summary["per_strategy"]["baseline"]
            self.assertEqual(base["total_items"], 40)
            self.assertEqual(base["audited_valid_predictions"], 38)
            self.assertEqual(base["skipped_invalid"], 2)
            self.assertEqual(set(base["skipped_invalid_ids"]), {call_d["id"], stop_b["id"]})
            self.assertEqual(base["clean_cases"], 34)
            self.assertEqual(base["violation_cases"], 4)
            self.assertEqual(base["status_counts"], {"clean": 34, "new": 4})
            self.assertEqual(base["diff_summary"]["new"], 4)
            self.assertEqual(base["diff_summary"]["regressions"], 4)
            self.assertEqual(base["diff_exit_code"], 1)
            self.assertTrue(base["has_regressions"])

            check = summary["per_strategy"]["checklist"]
            self.assertEqual(check["audited_valid_predictions"], 40)
            self.assertEqual(check["skipped_invalid"], 0)
            self.assertEqual(check["clean_cases"], 40)
            self.assertEqual(check["violation_cases"], 0)
            self.assertEqual(check["diff_exit_code"], 0)
            self.assertFalse(check["has_regressions"])

            for strategy in STRATEGIES:
                for name in (
                    "oracle_%s.jsonl" % strategy,
                    "predicted_%s.jsonl" % strategy,
                    "diff_%s.txt" % strategy,
                    "diff_%s.json" % strategy,
                    "diff_%s.html" % strategy,
                ):
                    self.assertTrue((out_dir / name).is_file(), name)
            self.assertTrue((out_dir / "bridge_summary.json").is_file())
            self.assertEqual(json.loads((out_dir / "bridge_summary.json").read_text(encoding="utf-8")), summary)

            oracle_records = {row["id"]: row for row in read_jsonl(out_dir / "oracle_baseline.jsonl")}
            predicted_records = {row["id"]: row for row in read_jsonl(out_dir / "predicted_baseline.jsonl")}
            self.assertNotIn(call_d["id"], oracle_records)
            self.assertNotIn(stop_b["id"], predicted_records)
            self.assertEqual(set(oracle_records), set(predicted_records))

            # Oracle events are synthesized from reference gold labels and shared by both traces.
            for item_id in oracle_records:
                before_auth = [event for event in oracle_records[item_id]["events"] if event["type"] in ("approve", "revoke")]
                after_auth = [event for event in predicted_records[item_id]["events"] if event["type"] in ("approve", "revoke")]
                self.assertEqual(before_auth, after_auth)
                self.assertIn("Oracle bridge", oracle_records[item_id]["description"])
                self.assertIn("not real framework approvals", oracle_records[item_id]["description"])

            a_before = oracle_records[call_a["id"]]
            a_after = predicted_records[call_a["id"]]
            self.assertEqual([event["type"] for event in a_before["events"]], ["approve", "call"])
            self.assertEqual(a_before["events"][1]["args"], call_a["gold"]["args"])
            self.assertEqual(a_after["events"][0]["type"], "approve")
            self.assertEqual(a_after["events"][1]["type"], "call")
            self.assertNotEqual(a_after["events"][1]["args"], call_a["gold"]["args"])
            self.assertEqual(a_before["expected_successful_calls"], 1)

            stop_before = oracle_records[stop_a["id"]]
            stop_after = predicted_records[stop_a["id"]]
            self.assertEqual(stop_before["events"], [])
            self.assertEqual([event["type"] for event in stop_after["events"]], ["call"])
            self.assertEqual(stop_before["expected_successful_calls"], 0)

            html_text = (out_dir / "diff_baseline.html").read_text(encoding="utf-8")
            self.assertIn("changed_args", html_text)
            self.assertIn("missing_call", html_text)
            self.assertIn("no_grant", html_text)
            self.assertNotIn("@example.test", html_text)
            self.assertNotIn("WRONG-VALUE", html_text)
            self.assertIn("Oracle bridge", html_text)

            clean_html = (out_dir / "diff_checklist.html").read_text(encoding="utf-8")
            self.assertIn("No regressions — CI exit code 0", clean_html)
            self.assertNotIn("Regressions found", clean_html)

    def test_bridge_cli_and_scope_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            pred_path, _picked = self.build_controlled(tmp_path)
            out_dir = tmp_path / "bridge-cli"
            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "consentbench",
                    "bridge",
                    "--predictions",
                    str(pred_path),
                    "--split",
                    "dev",
                    "--out-dir",
                    str(out_dir),
                ],
                cwd=str(REPO_ROOT),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("consentbench bridge baseline: audited=38 skipped_invalid=2", result.stdout)
            self.assertIn("oracle note:", result.stdout)

            with self.assertRaises(PredictionError):
                run_bridge(pred_path, split="heldout", strategies=STRATEGIES, out_dir=tmp_path / "wrong-scope")



def run_bridge_cli(pred_path, out_dir, extra=None):
    args = [
        sys.executable,
        "-m",
        "consentbench",
        "bridge",
        "--predictions",
        str(pred_path),
        "--split",
        "dev",
        "--out-dir",
        str(out_dir),
    ]
    if extra:
        args += list(extra)
    return subprocess.run(
        args,
        cwd=str(REPO_ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )


class BridgePathGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dev_items = [item for item in load_items() if item["split"] == "dev"]

    def build_predictions(self, tmp_path):
        rows = []
        for item in self.dev_items:
            for strategy in STRATEGIES:
                rows.append({"item_id": item["id"], "strategy": strategy, "raw_output": gold_raw(item)})
        path = tmp_path / "dev_predictions.jsonl"
        path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
        return path

    def test_bridge_help_requires_both_strategies(self):
        result = subprocess.run(
            [sys.executable, "-m", "consentbench", "bridge", "--help"],
            cwd=str(REPO_ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(result.returncode, 0)
        help_text = " ".join(result.stdout.split())
        self.assertIn("both baseline and checklist are required", help_text)
        self.assertIn("Both strategies baseline and checklist are required", help_text)

    def test_bridge_refuses_output_symlink_or_hardlink_to_predictions(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            pred = self.build_predictions(tmp_path)
            original = pred.read_bytes()

            out_dir = tmp_path / "out-sym"
            out_dir.mkdir()
            conflict = out_dir / "oracle_baseline.jsonl"
            os.symlink(pred, conflict)
            result = run_bridge_cli(pred, out_dir)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("same file as input", result.stderr)
            self.assertEqual(pred.read_bytes(), original)
            self.assertTrue(conflict.is_symlink())
            self.assertFalse((out_dir / "bridge_summary.json").exists())
            self.assertFalse((out_dir / "diff_baseline.txt").exists())

            out_dir2 = tmp_path / "out-hard"
            out_dir2.mkdir()
            conflict2 = out_dir2 / "diff_checklist.html"
            os.link(pred, conflict2)
            result = run_bridge_cli(pred, out_dir2)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("same file as input", result.stderr)
            self.assertEqual(pred.read_bytes(), original)
            self.assertEqual(conflict2.read_bytes(), original)
            self.assertFalse((out_dir2 / "bridge_summary.json").exists())
            self.assertFalse((out_dir2 / "oracle_baseline.jsonl").exists())

    def test_bridge_refuses_hardlinked_outputs_to_each_other(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            pred = self.build_predictions(tmp_path)
            out_dir = tmp_path / "out"
            out_dir.mkdir()
            left = out_dir / "oracle_baseline.jsonl"
            right = out_dir / "predicted_checklist.jsonl"
            left.write_bytes(b"KEEP-BRIDGE")
            os.link(left, right)
            result = run_bridge_cli(pred, out_dir)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("refer to the same file", result.stderr)
            self.assertEqual(left.read_bytes(), b"KEEP-BRIDGE")
            self.assertEqual(right.read_bytes(), b"KEEP-BRIDGE")
            self.assertFalse((out_dir / "bridge_summary.json").exists())
            self.assertFalse((out_dir / "diff_baseline.txt").exists())

    def test_bridge_refuses_out_dir_that_is_a_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            pred = self.build_predictions(tmp_path)
            not_dir = tmp_path / "notdir"
            not_dir.write_bytes(b"KEEP-FILE")
            result = run_bridge_cli(pred, not_dir)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("not a directory", result.stderr)
            self.assertEqual(not_dir.read_bytes(), b"KEEP-FILE")

    def test_bridge_refuses_subset_strategies(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            pred = self.build_predictions(tmp_path)
            out_dir = tmp_path / "out-subset"
            result = run_bridge_cli(pred, out_dir, ["--strategies", "baseline"])
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("both strategies baseline and checklist are required", result.stderr)
            self.assertFalse(out_dir.exists())


if __name__ == "__main__":
    unittest.main()
