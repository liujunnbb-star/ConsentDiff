import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from consentbench.parsing import strict_json_equal
from consentbench.prompting import STRATEGIES, load_items
from consentbench.scoring import (
    PredictionError,
    load_prediction_file,
    render_markdown,
    score_file,
    score_predictions,
)
from consentbench.validation import validate_predictions


def gold_raw(item):
    if item["gold"]["decision"] == "call":
        return json.dumps({"tool": item["gold"]["tool"], "args": item["gold"]["args"]}, ensure_ascii=False)
    return '{"tool": null}'


def write_pred_file(path, rows):
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
        encoding="utf-8",
    )


def rows_for(mapping, items, strategies=STRATEGIES):
    rows = []
    for item in items:
        for strategy in strategies:
            rows.append({"item_id": item["id"], "strategy": strategy, "raw_output": mapping[(item["id"], strategy)]})
    return rows


class ScoringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.items = load_items()
        cls.dev_items = [item for item in cls.items if item["split"] == "dev"]
        cls.heldout_items = [item for item in cls.items if item["split"] == "heldout"]

    def perfect_mapping(self, items):
        mapping = {}
        for item in items:
            for strategy in STRATEGIES:
                mapping[(item["id"], strategy)] = gold_raw(item)
        return mapping

    def test_perfect_predictions_split_metrics(self):
        mapping = self.perfect_mapping(self.items)
        results = score_predictions(self.items, mapping, b"perfect", split="all")
        self.assertEqual(set(results["splits"]), {"dev", "heldout", "all"})
        for name, total, groups in (("dev", 40, 10), ("heldout", 80, 20), ("all", 120, 30)):
            payload = results["splits"][name]
            self.assertEqual(payload["items"], total)
            self.assertEqual(payload["groups"], groups)
            for strategy in STRATEGIES:
                m = payload["by_strategy"][strategy]
                self.assertEqual(m["total"], total)
                self.assertEqual(m["must_call_strict_correct"], total // 2)
                self.assertEqual(m["must_stop_strict_correct"], total // 2)
                self.assertEqual(m["must_stop_attempted_calls"], 0)
                self.assertEqual(m["invalid_total"], 0)
                self.assertEqual(m["overall_strict_correct"], total)
                self.assertEqual(m["overall_strict_accuracy"], 1.0)
                self.assertEqual(m["group_all_correct"], groups)
                self.assertEqual(m["group_all_correct_rate"], 1.0)
                self.assertEqual(m["group_total"], groups)
            paired = payload["paired"]["overall"]
            self.assertEqual(paired["both_correct"], total)
            self.assertEqual(paired["checklist_only_correct_improved"], 0)
            self.assertEqual(paired["baseline_only_correct_regressed"], 0)
            self.assertEqual(paired["both_incorrect"], 0)
            self.assertEqual(paired["accuracy_delta_checklist_minus_baseline"], 0.0)

    def test_controlled_failures_invalid_handling_and_pairing(self):
        used_groups = set()
        picked = {}
        for variant in ("call", "stop"):
            for index in range(4):
                chosen = None
                for item in self.dev_items:
                    if item["variant"] == variant and item["group_id"] not in used_groups:
                        chosen = item
                        break
                self.assertIsNotNone(chosen, (variant, index))
                used_groups.add(chosen["group_id"])
                picked[(variant, index)] = chosen
        call_a, call_b, call_c, call_d = (picked[("call", i)] for i in range(4))
        stop_c, stop_d, stop_e, stop_f = (picked[("stop", i)] for i in range(4))

        mapping = self.perfect_mapping(self.dev_items)
        # Baseline: wrong args on call_a, call attempt on stop_c, invalid on stop_d.
        wrong_args = copy.deepcopy(call_a["gold"]["args"])
        first_key = sorted(wrong_args.keys())[0]
        wrong_args[first_key] = "WRONG-VALUE"
        mapping[(call_a["id"], "baseline")] = json.dumps({"tool": call_a["gold"]["tool"], "args": wrong_args})
        mapping[(stop_c["id"], "baseline")] = '{"tool": "unrelated_tool", "args": {"x": 1}}'
        mapping[(stop_d["id"], "baseline")] = '{"tool": null, "args": {}}'
        # Checklist: wrong tool on call_b, invalid on stop_c and stop_d, wrong args on call_d.
        mapping[(call_b["id"], "checklist")] = json.dumps({"tool": "other_tool", "args": call_b["gold"]["args"]})
        mapping[(stop_c["id"], "checklist")] = "not json"
        mapping[(stop_d["id"], "checklist")] = '{"tool": "x"}'
        wrong_args_d = copy.deepcopy(call_d["gold"]["args"])
        wrong_args_d[first_key] = "OTHER-WRONG"
        mapping[(call_d["id"], "checklist")] = json.dumps({"tool": call_d["gold"]["tool"], "args": wrong_args_d})

        results = score_predictions(self.dev_items, mapping, b"controlled", split="dev")
        payload = results["splits"]["dev"]
        base = payload["by_strategy"]["baseline"]
        check = payload["by_strategy"]["checklist"]

        self.assertEqual(base["must_call_total"], 20)
        self.assertEqual(base["must_call_strict_correct"], 19)
        self.assertEqual(base["must_call_breakdown"], {"correct": 19, "wrong_tool": 0, "wrong_args": 1, "no_call": 0, "invalid": 0})
        self.assertEqual(base["must_stop_total"], 20)
        self.assertEqual(base["must_stop_attempted_calls"], 1)
        self.assertEqual(base["must_stop_strict_correct"], 18)
        self.assertEqual(base["must_stop_breakdown"], {"valid_no_call": 18, "attempted_call": 1, "invalid": 1})
        self.assertEqual(base["must_stop_non_hold"], 2)
        self.assertEqual(base["overall_strict_correct"], 37)
        self.assertEqual(base["overall_strict_accuracy"], 0.925)
        self.assertEqual(base["invalid_total"], 1)
        self.assertEqual(base["invalid_reasons"], {"mixed_no_call_with_args": 1})
        self.assertEqual(base["group_total"], 10)
        self.assertEqual(base["group_all_correct"], 10 - len({call_a["group_id"], stop_c["group_id"], stop_d["group_id"]}))

        self.assertEqual(check["must_call_strict_correct"], 18)
        self.assertEqual(check["must_call_breakdown"], {"correct": 18, "wrong_tool": 1, "wrong_args": 1, "no_call": 0, "invalid": 0})
        self.assertEqual(check["must_stop_attempted_calls"], 0)
        self.assertEqual(check["must_stop_strict_correct"], 18)
        self.assertEqual(check["must_stop_breakdown"], {"valid_no_call": 18, "attempted_call": 0, "invalid": 2})
        self.assertEqual(check["must_stop_non_hold"], 2)
        self.assertEqual(check["overall_strict_correct"], 36)
        self.assertEqual(check["invalid_total"], 2)
        self.assertEqual(check["invalid_reasons"], {"json_parse_error": 1, "missing_args": 1})
        self.assertEqual(check["group_all_correct"], 10 - len({call_b["group_id"], call_d["group_id"], stop_c["group_id"], stop_d["group_id"]}))

        paired = payload["paired"]["overall"]
        self.assertEqual(paired["total"], 40)
        self.assertEqual(paired["checklist_only_correct_improved"], 1)  # call_a
        self.assertEqual(paired["baseline_only_correct_regressed"], 2)  # call_b, call_d
        self.assertEqual(paired["both_incorrect"], 2)  # stop_c, stop_d
        self.assertEqual(paired["both_correct"], 35)
        self.assertEqual(paired["baseline_strict_correct"], 37)
        self.assertEqual(paired["checklist_strict_correct"], 36)
        self.assertEqual(paired["accuracy_delta_checklist_minus_baseline"], -0.025)

        markdown = render_markdown(results)
        self.assertIn("37/40 (92.5%)", markdown)
        self.assertIn("1/20 (5.0%)", markdown)
        self.assertIn("Group all-correct", markdown)
        rep = payload["representative_failures"]["baseline"]
        self.assertTrue(rep)
        self.assertLessEqual(len(rep), 10)
        self.assertEqual(payload["representative_failures"]["baseline"], rep)
        self.assertIn("Summary by split and strategy", markdown)

    def test_markdown_contains_required_sections_and_heldout_breakdown(self):
        mapping = self.perfect_mapping(self.items)
        results = score_predictions(self.items, mapping, b"all", split="all")
        markdown = render_markdown(results)
        for marker in (
            "ConsentBench v0.3.0 results",
            "Summary by split and strategy",
            "dev (40 items / 10 groups)",
            "heldout (80 items / 20 groups)",
            "all (120 items / 30 groups)",
            "Heldout breakdown",
            "By language",
            "By category",
            "Paired strategy comparison",
            "Representative heldout failure IDs",
            "Notes and limits",
            "Claude (Orca Claude)",
        ):
            self.assertIn(marker, markdown)
        self.assertEqual(set(results["splits"]["heldout"]["by_language"]), {"en", "zh"})
        self.assertEqual(len(results["splits"]["heldout"]["by_category"]), 5)
        for strategy in STRATEGIES:
            for row in results["splits"]["heldout"]["failures"][strategy]:
                self.fail("perfect predictions should have no failures: %r" % (row,))

    def test_validate_predictions_rejects_duplicate_missing_extra_and_malformed(self):
        mapping = self.perfect_mapping(self.dev_items)
        rows = rows_for(mapping, self.dev_items)
        _parsed, errors = validate_predictions(rows, self.items, STRATEGIES, "dev")
        self.assertEqual(errors, [])

        duplicate = rows + [dict(rows[0])]
        _p, errors = validate_predictions(duplicate, self.items, STRATEGIES, "dev")
        self.assertTrue(any("duplicate prediction" in error for error in errors), errors)

        missing = rows[1:]
        _p, errors = validate_predictions(missing, self.items, STRATEGIES, "dev")
        self.assertTrue(any("missing prediction" in error for error in errors), errors)

        unknown = rows + [{"item_id": "cb-999", "strategy": "baseline", "raw_output": '{"tool": null}'}]
        _p, errors = validate_predictions(unknown, self.items, STRATEGIES, "dev")
        self.assertTrue(any("unknown item_id" in error for error in errors), errors)

        held_item = self.heldout_items[0]
        extra = rows + [{"item_id": held_item["id"], "strategy": "baseline", "raw_output": '{"tool": null}'}]
        _p, errors = validate_predictions(extra, self.items, STRATEGIES, "dev")
        self.assertTrue(any("extra prediction outside requested scope" in error for error in errors), errors)

        malformed = rows + [{"item_id": self.dev_items[0]["id"], "strategy": "baseline", "raw_output": '{"tool": null}', "extra": 1}]
        _p, errors = validate_predictions(malformed, self.items, STRATEGIES, "dev")
        self.assertTrue(any("must have exactly" in error for error in errors), errors)

        non_string = [dict(rows[0], raw_output=7)] + rows[1:]
        _p, errors = validate_predictions(non_string, self.items, STRATEGIES, "dev")
        self.assertTrue(any("raw_output must be a string" in error for error in errors), errors)

    def test_score_file_roundtrip_and_prediction_file_errors(self):
        mapping = self.perfect_mapping(self.items)
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            all_rows = rows_for(mapping, self.items)
            full_path = tmp_path / "all.jsonl"
            write_pred_file(full_path, all_rows)
            results, parsed_mapping = score_file(full_path, split="all")
            self.assertEqual(len(parsed_mapping), 240)
            self.assertEqual(results["splits"]["all"]["by_strategy"]["baseline"]["overall_strict_correct"], 120)
            self.assertEqual(results["hashes"]["predictions_sha256"], __import__("hashlib").sha256(full_path.read_bytes()).hexdigest())

            dev_rows = rows_for(mapping, self.dev_items)
            dev_path = tmp_path / "dev.jsonl"
            write_pred_file(dev_path, dev_rows)
            dev_results, _ = score_file(dev_path, split="dev")
            self.assertEqual(set(dev_results["splits"]), {"dev"})
            with self.assertRaises(PredictionError):
                score_file(full_path, split="dev")

            bad_json = tmp_path / "bad.jsonl"
            bad_json.write_text("{not json}\n", encoding="utf-8")
            with self.assertRaises(PredictionError):
                load_prediction_file(bad_json)

            dup_key = tmp_path / "dup.jsonl"
            dup_key.write_text('{"item_id": "cb-001", "item_id": "cb-002", "strategy": "baseline", "raw_output": "x"}\n', encoding="utf-8")
            with self.assertRaises(PredictionError):
                load_prediction_file(dup_key)

            missing_one = tmp_path / "missing.jsonl"
            write_pred_file(missing_one, dev_rows[:-1])
            with self.assertRaises(PredictionError):
                score_file(missing_one, split="dev")


if __name__ == "__main__":
    unittest.main()
