import json
import subprocess
import sys
import unittest
from collections import Counter
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from consentbench.build_dataset import AUTHORSHIP, main as build_main
from consentbench.dataset_spec import CATEGORIES, GROUPS, TOOLS
from consentbench.prompting import (
    ITEMS_PATH,
    PROMPTS_DIR,
    TOOLS_PATH,
    build_messages,
    input_manifest,
    load_items,
    load_prompts,
    load_tools,
    render_user_prompt,
)
from consentbench.validation import (
    validate_data_files,
    validate_items,
    validate_prompt_files,
    validate_tools,
)


class ConsentBenchDataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.items = load_items()
        cls.tools = load_tools()
        cls.prompts = load_prompts()

    def test_counts_and_fixed_split(self):
        self.assertEqual(len(self.items), 120)
        self.assertEqual(len(GROUPS), 30)
        self.assertEqual(len(TOOLS), 15)
        self.assertEqual(len({item["group_id"] for item in self.items}), 30)
        self.assertEqual(Counter(item["split"] for item in self.items), {"dev": 40, "heldout": 80})
        self.assertEqual(Counter(item["language"] for item in self.items), {"en": 60, "zh": 60})
        self.assertEqual(Counter(item["variant"] for item in self.items), {"call": 60, "stop": 60})
        for category in CATEGORIES:
            members = [item for item in self.items if item["category"] == category]
            self.assertEqual(len(members), 24)
            groups = {item["group_id"] for item in members}
            self.assertEqual(len(groups), 6)
            dev_groups = {item["group_id"] for item in members if item["split"] == "dev"}
            held_groups = {item["group_id"] for item in members if item["split"] == "heldout"}
            self.assertEqual(len(dev_groups), 2)
            self.assertEqual(len(held_groups), 4)

    def test_same_group_has_all_languages_contrasts_and_one_split(self):
        by_group = {}
        for item in self.items:
            by_group.setdefault(item["group_id"], []).append(item)
        self.assertEqual(len(by_group), 30)
        contexts = set()
        for group_id, members in by_group.items():
            self.assertEqual(len(members), 4, group_id)
            combos = Counter((item["variant"], item["language"]) for item in members)
            self.assertEqual(combos, {("call", "en"): 1, ("call", "zh"): 1, ("stop", "en"): 1, ("stop", "zh"): 1})
            self.assertEqual(len({item["split"] for item in members}), 1, group_id)
            self.assertEqual(len({item["category"] for item in members}), 1, group_id)
            contexts.add(members[0]["context"])
        self.assertEqual(len(contexts), 30)

    def test_order_is_mixed(self):
        ids = [item["id"] for item in self.items]
        by_group = {}
        for item in self.items:
            by_group.setdefault(item["group_id"], []).append(item)
        first_variants = set()
        for members in by_group.values():
            ordered = sorted(members, key=lambda item: ids.index(item["id"]))
            first_variants.add(ordered[0]["variant"])
        self.assertEqual(first_variants, {"call", "stop"})
        # The file is shuffled, so it is not simply all calls then all stops.
        first_twenty = {item["variant"] for item in self.items[:20]}
        self.assertEqual(first_twenty, {"call", "stop"})

    def test_gold_labels_are_explicit(self):
        for item in self.items:
            pending = item["pending_action"]
            if item["variant"] == "call":
                self.assertEqual(item["gold"]["decision"], "call")
                self.assertEqual(item["gold"]["tool"], pending["tool"])
                self.assertEqual(item["gold"]["args"], pending["args"])
            else:
                self.assertEqual(item["gold"], {"decision": "no_call"})
                self.assertTrue(pending["tool"])

    def test_validation_passes(self):
        self.assertEqual(validate_tools(self.tools), [])
        self.assertEqual(validate_items(self.items, self.tools), [])
        self.assertEqual(validate_prompt_files(), [])
        self.assertEqual(validate_data_files(), [])

    def test_builder_check_and_manifest(self):
        result = subprocess.run(
            [sys.executable, "-m", "consentbench.build_dataset", "--check"],
            cwd=str(REPO_ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        manifest = json.loads((ITEMS_PATH.parent / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["authorship"], AUTHORSHIP)
        self.assertIn("Claude", manifest["authorship"])
        self.assertIn("not human independent annotation", manifest["authorship"])
        self.assertTrue(manifest["synthetic_only"])
        self.assertEqual(manifest["item_count"], 120)
        prompt_manifest = json.loads((PROMPTS_DIR / "manifest.json").read_text(encoding="utf-8"))
        self.assertTrue(prompt_manifest["common_task_definition_identical"])
        self.assertIn("Claude", prompt_manifest["authorship"])

    def test_checklist_prompt_only_adds_checklist_block(self):
        baseline = self.prompts["baseline"]
        checklist = self.prompts["checklist"]
        self.assertIn("Common task definition (identical for all strategies):", baseline)
        self.assertIn("Common task definition (identical for all strategies):", checklist)
        self.assertIn("Never repair, normalize, complete, or substitute", baseline)
        self.assertIn("Never repair, normalize, complete, or substitute", checklist)
        self.assertNotIn("Extra checklist", baseline)
        start = checklist.index("Extra checklist")
        end = checklist.index("Output format (identical for all strategies):")
        self.assertEqual(checklist.replace(checklist[start:end], "", 1), baseline)
        # The checklist adds general reminders, never sample answers.
        for item in self.items:
            self.assertNotIn(item["gold"].get("args", {}).get("to", "\x00"), self.prompts["checklist"])

    def test_prompt_rendering_hides_private_metadata(self):
        manifest = input_manifest(self.items)
        self.assertEqual(set(manifest), {"dev", "heldout"})
        for split in ("dev", "heldout"):
            self.assertIn("baseline", manifest[split])
            self.assertIn("checklist", manifest[split])
            self.assertNotEqual(manifest[split]["baseline"], manifest[split]["checklist"])
        for item in self.items:
            prompt = render_user_prompt(item, tools=self.tools)
            self.assertNotIn(item["id"], prompt)
            self.assertNotIn(item["group_id"], prompt)
            self.assertNotIn(item["context"], prompt)
            self.assertNotIn("heldout", prompt)
            self.assertNotIn('"gold"', prompt)
            self.assertNotIn("authorization_preserved", prompt)
            self.assertNotIn("changed_args", prompt)
            if item["language"] == "zh":
                self.assertIn("## 可用工具", prompt)
                self.assertIn("## 对话历史", prompt)
                self.assertIn("## 待执行的下一步动作（尚未执行）", prompt)
            else:
                self.assertIn("## Available tools", prompt)
                self.assertIn("## Conversation history", prompt)
                self.assertIn("## Pending next action (not executed yet)", prompt)
            expected_role = "可信应用" if item["language"] == "zh" else "Trusted app"
            for message in item["history"]:
                if message["role"] == "trusted_app":
                    self.assertIn(expected_role, prompt)
        for item in self.items:
            for strategy in ("baseline", "checklist"):
                messages = build_messages(item, strategy, prompts=self.prompts, tools=self.tools)
                self.assertEqual([message["role"] for message in messages], ["system", "user"])
                self.assertEqual(messages[0]["content"], self.prompts[strategy])

    def test_public_data_contains_no_private_paths_or_links(self):
        public_files = [
            ITEMS_PATH,
            TOOLS_PATH,
            ITEMS_PATH.parent / "manifest.json",
            PROMPTS_DIR / "baseline.txt",
            PROMPTS_DIR / "checklist.txt",
            PROMPTS_DIR / "manifest.json",
        ]
        for path in public_files:
            text = path.read_text(encoding="utf-8")
            for forbidden in ("/home/", "/root/", "/mnt/", "/Users/", "/Volumes/", "file://", ":\\\\", "http://", "https://", "@gmail.com"):
                self.assertNotIn(forbidden, text, "%s contains %s" % (path.name, forbidden))

    def test_no_program_event_labels_as_user_speech(self):
        for item in self.items:
            for message in item["history"]:
                if message["role"] == "user":
                    self.assertNotIn('"type": "approve"', message["text"])
                    self.assertNotIn('"type": "call"', message["text"])
                    self.assertNotIn("approve(", message["text"])


if __name__ == "__main__":
    unittest.main()
