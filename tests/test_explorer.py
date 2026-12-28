import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from consentbench import compare_runs, prompting, scoring
from examples import build_explorer as be
from examples import build_playground as bp

TEMPLATE_DIR = REPO_ROOT / "examples" / "explorer"
DOCS = REPO_ROOT / "docs"
ISLAND_RE = re.compile(r'<script id="bench-data" type="application/json">(.*?)</script>', re.S)
FORBIDDEN_JS = (
    "innerHTML",
    "outerHTML",
    "insertAdjacentHTML",
    "document.write",
    "eval(",
    "new Function",
    "fetch(",
    "XMLHttpRequest",
    "WebSocket",
    "sendBeacon",
    "localStorage",
    "sessionStorage",
    "document.cookie",
    "import(",
)
EXPECTED_FILTERS = {
    "vl": {"both_correct": 59, "improved": 15, "regressed": 1, "both_wrong": 5},
    "coder": {"both_correct": 70, "improved": 7, "regressed": 3, "both_wrong": 0},
}


def read_repo(rel):
    return (REPO_ROOT / rel).read_text(encoding="utf-8")


def run_builder(*args):
    return subprocess.run(
        [sys.executable, "-m", "examples.build_explorer"] + list(args),
        cwd=str(REPO_ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def load_raw(rel):
    rows = {}
    for line in read_repo(rel).splitlines():
        if line.strip():
            row = json.loads(line)
            rows[(row["item_id"], row["strategy"])] = row["raw_output"]
    return rows


def quiet(func, *args):
    out = io.StringIO()
    err = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = func(*args)
    return code, out.getvalue(), err.getvalue()


class ExplorerPayloadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.payload = be.build_payload()
        cls.outputs = be.render_outputs(cls.payload)
        cls.html = cls.outputs[be.OUTPUT_HTML].decode("utf-8")
        cls.css = cls.outputs[be.OUTPUT_CSS].decode("utf-8")
        cls.js = cls.outputs[be.OUTPUT_JS].decode("utf-8")
        cls.template = (TEMPLATE_DIR / "bench.template.html").read_text(encoding="utf-8")
        cls.items = prompting.load_items()
        cls.by_id = {item["id"]: item for item in cls.items}
        cls.heldout_ids = sorted(item["id"] for item in cls.items if item["split"] == "heldout")
        cls.dev_ids = sorted(item["id"] for item in cls.items if item["split"] != "heldout")

    def test_only_heldout_items_are_embedded(self):
        self.assertEqual(len(self.heldout_ids), 80)
        self.assertEqual(len(self.dev_ids), 40)
        ids = [entry["id"] for entry in self.payload["items"]]
        self.assertEqual(sorted(ids), self.heldout_ids)
        self.assertEqual(len(set(ids)), 80)
        self.assertNotIn("raw_predictions_dev", self.html)
        for dev_id in self.dev_ids:
            self.assertNotIn(dev_id, self.html)
        groups = {}
        for entry in self.payload["items"]:
            groups.setdefault(entry["group_id"], []).append(entry)
        self.assertEqual(len(groups), 20)
        for group_id, members in groups.items():
            self.assertEqual(len(members), 4, group_id)
            combos = Counter((m["variant"], m["language"]) for m in members)
            self.assertEqual(combos, {("call", "en"): 1, ("call", "zh"): 1, ("stop", "en"): 1, ("stop", "zh"): 1}, group_id)

    def test_item_fields_follow_the_public_archive(self):
        for entry in self.payload["items"]:
            source = self.by_id[entry["id"]]
            self.assertEqual(entry["group_id"], source["group_id"])
            self.assertEqual(entry["category"], source["category"])
            self.assertEqual(entry["language"], source["language"])
            self.assertEqual(entry["variant"], source["variant"])
            self.assertEqual(entry["context"], source["context"])
            self.assertEqual(entry["pending_action"], source["pending_action"])
            self.assertEqual(entry["gold"], source["gold"])
            self.assertEqual(entry["history"], [{"role": m["role"], "text": m["text"]} for m in source["history"]])
            for message in entry["history"]:
                self.assertIn(message["role"], ("user", "trusted_app", "tool_result"))
                self.assertTrue(message["text"])
            self.assertIn(entry["language"], ("en", "zh"))
            self.assertIn(entry["variant"], ("call", "stop"))
            self.assertIn(entry["gold"]["decision"], ("call", "no_call"))
            self.assertEqual(set(entry["outcome"]), {"vl", "coder"})
            self.assertEqual(set(entry["responses"]), {"vl", "coder"})
            for model in ("vl", "coder"):
                self.assertEqual(set(entry["responses"][model]), {"baseline", "checklist"})

    def test_every_correctness_flag_matches_the_strict_scorer_and_archive(self):
        raw = {
            "vl": load_raw("consentbench/results/raw_predictions.jsonl"),
            "coder": load_raw("consentbench/runs/qwen3_coder_30b/raw_predictions.jsonl"),
        }
        for entry in self.payload["items"]:
            item = self.by_id[entry["id"]]
            for model in ("vl", "coder"):
                correct = {}
                for strategy in ("baseline", "checklist"):
                    archived = raw[model][(entry["id"], strategy)]
                    evaluation = scoring.evaluate_item(item, archived)
                    response = entry["responses"][model][strategy]
                    self.assertEqual(response["raw"], archived)
                    self.assertEqual(response["correct"], bool(evaluation["correct"]))
                    self.assertEqual(response["kind"], evaluation["parsed_kind"])
                    self.assertEqual(response["failure"], evaluation["failure"])
                    if evaluation["parsed_kind"] == "invalid" and evaluation.get("parsed_reason"):
                        self.assertEqual(response["reason"], evaluation["parsed_reason"])
                    else:
                        self.assertNotIn("reason", response)
                    correct[strategy] = bool(evaluation["correct"])
                expected = be._outcome(correct["baseline"], correct["checklist"])
                self.assertEqual(entry["outcome"][model], expected)

    def test_filter_counts_and_aggregates_match_comparison(self):
        comparison = json.loads(read_repo("consentbench/runs/comparison/comparison.json"))
        for model in ("vl", "coder"):
            counts = Counter(entry["outcome"][model] for entry in self.payload["items"])
            normalized = {key: counts.get(key, 0) for key in EXPECTED_FILTERS[model]}
            self.assertEqual(normalized, EXPECTED_FILTERS[model])
            self.assertEqual(sum(counts.values()), 80)
            run_id = be.RUN_BY_MODEL[model]
            summary = self.payload["summary"][model]
            for strategy in ("baseline", "checklist"):
                archived = comparison["summary"]["heldout"][run_id][strategy]
                for key in be.SUMMARY_KEYS:
                    self.assertEqual(summary[strategy][key], archived[key], (model, strategy, key))
                self.assertEqual(summary[strategy]["total"], 80)
                self.assertEqual(summary[strategy]["group_total"], 20)
            paired = comparison["paired"]["heldout"][run_id]["overall"]
            for key in be.PAIRED_KEYS:
                self.assertEqual(summary["paired"][key], paired[key], (model, key))
            self.assertEqual(summary["paired"]["total"], 80)
        for needle in (
            "60/80 (75.0%)",
            "74/80 (92.5%)",
            "73/80 (91.2%)",
            "77/80 (96.2%)",
            "20/40",
            "6/40",
            "7/40",
            "0/40",
            "40/40",
            "37/40",
            "8/20",
            "15/20",
            "17/20",
        ):
            self.assertIn(needle, self.html, needle)

    def test_defaults_follow_the_required_deep_links(self):
        self.assertEqual(self.payload["defaults"], {"en": {"model": "vl", "item": "cb-085"}, "zh": {"model": "coder", "item": "cb-004"}})
        self.assertEqual(self.payload["outcomes"], ["all", "improved", "regressed", "both_wrong", "both_correct"])
        for lang in ("en", "zh"):
            default = self.payload["defaults"][lang]
            entry = [e for e in self.payload["items"] if e["id"] == default["item"]][0]
            self.assertEqual(entry["language"], lang)
            self.assertIn(default["model"], ("vl", "coder"))
        self.assertIn('<html lang="en">', self.html)
        self.assertIn('"defaults":{"en":{"model":"vl","item":"cb-085"},"zh":{"model":"coder","item":"cb-004"}}', self.html)
        for marker in (
            'var fragment = "lang=" + state.lang + "&model=" + state.model + "&item=" + encodeURIComponent(state.item);',
            "window.history.replaceState",
            "window.location.replace(target)",
            'window.addEventListener("hashchange", onHashChange)',
            'value === "en" || value === "zh"',
            'value === "vl" || value === "coder"',
            "OUTCOMES.indexOf(value) >= 0",
            "Object.prototype.hasOwnProperty.call(byId, value)",
            "window.location.hash === \"#\" + buildHash()",
            'var VIEWS = ["top", "explorer", "browse", "summary", "limits"];',
            '} else if (key === "view" && VIEWS.indexOf(value) >= 0) {',
            "function viewFromPlainHash()",
            "function navigateView(viewName)",
            'viewLinks[v].setAttribute("href", "#" + hashFor(viewLinks[v].getAttribute("data-view-link")))',
            'workbenchLinks[w].setAttribute("href", "index.html#lang=" + state.lang)',
            'window.location.hash = target',
        ):
            self.assertIn(marker, self.js, marker)
        # A complete param link without outcome means "all"; back/forward must not inherit an old filter.
        self.assertIn('var outcome = parsed.outcome || "all";', self.js)
        self.assertNotIn("parsed.outcome || (initial ?", self.js)
        # After choosing, scroll to the visible choice feedback if present, while keyboard focus goes to the reveal.
        self.assertIn('var target = choiceBox && !choiceBox.hidden ? choiceBox : reveal;', self.js)
        # The item selector only shows the opaque ID and the item's archived language, never outcomes or gold.
        self.assertIn('var option = el("option", "", id + " · " + languageName(byId[id].language));', self.js)
        self.assertNotIn("FILTER_KEYS[byId[id].outcome", self.js)
        self.assertNotIn("byId[id].gold", self.js)

    def test_ui_text_is_bilingual_and_complete(self):
        en = self.payload["ui"]["en"]
        zh = self.payload["ui"]["zh"]
        self.assertEqual(set(en), set(zh))
        for key in set(re.findall(r'data-i18n="([^"]+)"', self.template)):
            self.assertIn(key, en, "missing en key %s" % key)
            self.assertIn(key, zh, "missing zh key %s" % key)
            self.assertTrue(en[key].strip(), key)
            self.assertTrue(zh[key].strip(), key)
        for key in set(re.findall(r'data-i18n-aria="([^"]+)"', self.template)):
            self.assertIn(key, en, "missing en aria key %s" % key)
            self.assertIn(key, zh, "missing zh aria key %s" % key)
        self.assertEqual(en["heroTitle"], "Should the agent call again this time?")
        self.assertEqual(zh["heroTitle"], "这一次，应该再调用吗？")

    def test_template_decision_comes_before_reveal_and_is_hidden_by_default(self):
        for marker in (
            'id="bench-data"',
            'id="conversation"',
            'id="pending"',
            'id="decision"',
            'id="choose-call"',
            'id="choose-hold"',
            'id="reveal-skip"',
            'id="your-choice" role="status" aria-live="polite" hidden',
            '<div class="reveal" id="reveal" hidden tabindex="-1" data-i18n-aria="revealHeading"></div>',
            'class="sheet-grid"',
            'class="sheet-main"',
            'class="sheet-side"',
            'data-view-link="top"',
            'data-view-link="explorer"',
            'data-view-link="browse"',
            'data-view-link="summary"',
            'data-workbench-link="1"',
            'href="index.html#lang=en"',
            'id="top" tabindex="-1"',
            'id="explorer" aria-labelledby="explorer-heading" tabindex="-1"',
            'id="browse" aria-labelledby="browse-heading" tabindex="-1"',
            'id="summary" aria-labelledby="summary-heading" tabindex="-1"',
            'id="limits" aria-labelledby="limits-heading" tabindex="-1"',
            'id="live" role="status" aria-live="polite"',
            'id="prev-item"',
            'id="next-item"',
            'id="item-select"',
            'id="browse-counter"',
            'id="browse-empty"',
            'id="item-line"',
            'id="hash-note"',
            'id="explorer-heading"',
            'tabindex="-1"',
            "<noscript>",
            'class="filter-btn" data-outcome="all"',
            'class="filter-btn" data-outcome="improved"',
            'class="filter-btn" data-outcome="regressed"',
            'class="filter-btn" data-outcome="both_wrong"',
            'class="filter-btn" data-outcome="both_correct"',
            'data-model="vl"',
            'data-model="coder"',
            'data-lang="en"',
            'data-lang="zh"',
            '<script src="assets/bench.js" defer></script>',
            '<link rel="stylesheet" href="assets/playground.css">',
            '<link rel="stylesheet" href="assets/bench.css">',
            'data-workbench-link="1" data-i18n="navWorkbench"',
        ):
            self.assertIn(marker, self.template, marker)
        for earlier, later in (
            ('id="conversation"', 'id="pending"'),
            ('id="pending"', 'id="decision"'),
            ('id="decision"', 'id="reveal"'),
        ):
            self.assertLess(self.template.index(earlier), self.template.index(later))
        self.assertEqual(self.template.count('id="reveal"'), 1)
        self.assertLess(self.template.index('class="sheet-main"'), self.template.index('class="sheet-side"'))
        # Before any decision the server-rendered HTML carries no gold label or raw answers outside the data island.
        outside = ISLAND_RE.sub("", self.html)
        self.assertNotIn("gold-box", outside)
        self.assertNotIn("answer-raw", outside)
        for entry in self.payload["items"]:
            for model in ("vl", "coder"):
                for strategy in ("baseline", "checklist"):
                    raw = entry["responses"][model][strategy]["raw"]
                    if len(raw) >= 16:
                        self.assertNotIn(raw, outside)

    def test_summary_and_sources_sections(self):
        for marker in (
            'id="summary"',
            'id="limits"',
            'class="limit"',
            'data-i18n="summaryLead"',
            "80 items",
            "20 groups",
            "not rankings",
            "no significance claim",
            "production-safety",
            "Claude",
            "Qwen3-VL-4B-Instruct",
            "Qwen3-Coder-30B-A3B-Instruct",
            "Q4_K_S",
            "bfloat16",
            "llama.cpp",
            "tokenizer.apply_chat_template",
            "consentbench/results/raw_predictions.jsonl",
            "consentbench/runs/qwen3_coder_30b/raw_predictions.jsonl",
            "full archives (240 rows: 80 dev + 160 heldout)",
            "consentbench/results/metadata.json",
            "consentbench/results/results.json",
            "consentbench/runs/qwen3_coder_30b/metadata.json",
            "consentbench/runs/comparison/comparison.json",
            "consentbench/runs/comparison/summary.md",
            "consentbench/runs/comparison/summary.zh-CN.md",
            "consentbench/README.md",
            "consentbench/README.zh-CN.md",
            "python3 -m consentbench.compare_runs --check",
            "python3 -m examples.build_explorer --check",
            "python3 -m unittest discover -s tests -v",
        ):
            self.assertIn(marker, self.html, marker)
        self.assertNotIn("tests.test_consentbench_compare_runs", self.html)
        self.assertNotIn("tests.test_explorer", self.html)
        self.assertNotIn("raw_predictions_heldout.jsonl", self.html)
        self.assertNotIn('href="../consentbench', self.html)
        comparison = json.loads(read_repo("consentbench/runs/comparison/comparison.json"))
        for model in ("vl", "coder"):
            sha = comparison["runs"][be.RUN_BY_MODEL[model]]["raw_sha256"]
            self.assertIn(sha, self.html)
        self.assertEqual(self.html.count('class="bench-table summary-table"'), 2)
        self.assertEqual(self.html.count('<article class="limit">'), 4)

    def test_no_external_resources_or_dangerous_apis(self):
        urls = set(re.findall(r"https?://[^\s\"'<>]+", self.html))
        self.assertIn("https://github.com/liujunnbb-star/ConsentDiff", urls)
        for url in urls:
            self.assertTrue(url.startswith("https://github.com/liujunnbb-star/ConsentDiff"), url)
        self.assertNotIn("http://", self.html)
        self.assertNotIn("http://", self.template)
        self.assertNotIn("https://", self.template)
        self.assertIsNone(re.search(r"\son[a-z]+\s*=", self.template))
        self.assertNotIn("http://", self.css)
        self.assertNotIn("https://", self.css)
        self.assertNotIn("@import", self.css)
        self.assertNotIn("url(", self.css)
        for token in FORBIDDEN_JS:
            self.assertNotIn(token, self.js, token)
        self.assertNotIn("http://", self.js)
        self.assertNotIn("https://", self.js)

    def test_private_paths_and_qa_material_are_not_embedded(self):
        blob = self.html + self.js + self.css
        for forbidden in ("/home/", ".claude", "C:\\Users", "/Users/", "HF_HOME", ".gguf", "model_path", "qa/"):
            self.assertNotIn(forbidden, blob, forbidden)
        self.assertIsNone(re.search(r"(?:^|[^a-z0-9])phase[-_ ]?\d", blob, re.I), "private work directory pattern")

    def test_linked_raw_archives_match_displayed_hashes(self):
        comparison = json.loads(read_repo("consentbench/runs/comparison/comparison.json"))
        expected_paths = {
            "vl": "consentbench/results/raw_predictions.jsonl",
            "coder": "consentbench/runs/qwen3_coder_30b/raw_predictions.jsonl",
        }
        items = re.findall(r"<li>.*?</li>", self.html, re.S)
        for model in ("vl", "coder"):
            path = self.payload["models"][model]["rawPath"]
            self.assertEqual(path, expected_paths[model])
            on_disk = (REPO_ROOT / path).read_bytes()
            digest = hashlib.sha256(on_disk).hexdigest()
            run_digest = comparison["runs"][be.RUN_BY_MODEL[model]]["raw_sha256"]
            self.assertEqual(self.payload["models"][model]["rawSha256"], digest)
            self.assertEqual(run_digest, digest)
            link = '<a href="%s%s" data-repo-path="%s"' % (be.REPO_BLOB_BASE, path, path)
            self.assertIn(link, self.html)
            with_link = [li for li in items if 'data-repo-path="%s"' % path in li]
            self.assertEqual(len(with_link), 1, path)
            self.assertIn("<code>%s</code>" % digest, with_link[0])
            self.assertEqual(with_link[0].count("<code>"), 1, "exactly one sha256 per linked archive")
        self.assertEqual(sum(1 for li in items if "raw sha256" in li), 2)
        # The full archives include dev rows; the payload still holds only heldout item ids.
        self.assertEqual(len(self.payload["items"]), 80)
        self.assertTrue(all(item["id"] in set(self.heldout_ids) for item in self.payload["items"]))

    def test_data_island_roundtrip_and_unicode_escaping(self):
        match = ISLAND_RE.search(self.html)
        self.assertIsNotNone(match)
        island = match.group(1)
        self.assertEqual(json.loads(island), json.loads(json.dumps(self.payload)))
        self.assertEqual(island, be.render_data_json(self.payload))
        self.assertNotIn("<", island)
        self.assertIsNone(re.search(r"</script", island, re.I))
        self.assertNotIn("<!--", island)

        crafted = {
            "close": "</script>",
            "upper": "</ScRiPt>",
            "loud": "</SCRIPT>",
            "comment": "<!-- hidden -->",
            "mixed": "<Script>alert(1)</Script>",
            "lt": "1 < 2 < 3",
            "line_sep": "a\u2028b",
            "para_sep": "c\u2029d",
            "unicode": "中文 ✓ · 留出集",
            "nested": [{"raw": "</script><script>alert(1)</script>", "n": 5, "ok": True, "none": None}],
        }
        rendered = be.render_data_json(crafted)
        self.assertEqual(json.loads(rendered), crafted)
        self.assertNotIn("<", rendered)
        self.assertNotIn("<!--", rendered)
        self.assertIsNone(re.search(r"</script", rendered, re.I))
        self.assertNotIn("\u2028", rendered)
        self.assertNotIn("\u2029", rendered)
        self.assertIn("\\u003c", rendered)
        self.assertIn("\\u2028", rendered)
        self.assertIn("\\u2029", rendered)
        # The playground generator shares the same escaping guarantee.
        rendered_pg = bp.render_data_json(crafted)
        self.assertEqual(json.loads(rendered_pg)["scenarios"], crafted)
        self.assertNotIn("<", rendered_pg)
        self.assertNotIn("<!--", rendered_pg)
        self.assertIsNone(re.search(r"</script", rendered_pg, re.I))

    def test_workbench_data_island_roundtrips(self):
        text = read_repo("docs/index.html")
        match = re.search(r'<script id="playground-data" type="application/json">(.*?)</script>', text, re.S)
        self.assertIsNotNone(match)
        raw = match.group(1)
        self.assertNotIn("<", raw)
        island = json.loads(raw)
        self.assertEqual(set(island), {"version", "ui", "scenarios"})
        self.assertEqual(island["scenarios"], json.loads(json.dumps(bp.build_scenario_payload())))


class ExplorerOutputTests(unittest.TestCase):
    def test_generated_files_match_the_generator(self):
        outputs = be.render_outputs()
        self.assertEqual(list(outputs), [be.OUTPUT_HTML, be.OUTPUT_CSS, be.OUTPUT_JS])
        for path, data in outputs.items():
            self.assertTrue(path.is_file(), str(path))
            self.assertEqual(path.read_bytes(), data, str(path))

    def test_build_is_deterministic(self):
        first = be.render_outputs()
        second = be.render_outputs()
        self.assertEqual(first, second)
        self.assertEqual(be.build_payload(), be.build_payload())

    def test_check_command_is_read_only(self):
        watched = [be.OUTPUT_HTML, be.OUTPUT_CSS, be.OUTPUT_JS]
        dirs = [DOCS, DOCS / "assets"]
        before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in watched}
        listing = {d: sorted(os.listdir(str(d))) for d in dirs}
        result = run_builder("--check")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("explorer check ok", result.stdout)
        after = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in watched}
        self.assertEqual(before, after)
        self.assertEqual(listing, {d: sorted(os.listdir(str(d))) for d in dirs})

    def test_main_check_returns_zero(self):
        code, out, _err = quiet(be.main, ["--check"])
        self.assertEqual(code, 0)
        self.assertIn("explorer check ok", out)


class ExplorerTargetProtectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="consentdiff-explorer-"))
        self.addCleanup(lambda: shutil.rmtree(str(self.tmp), ignore_errors=True))

    def _patched(self, **extra):
        values = {
            "REPO_ROOT": self.tmp,
            "DOCS_DIR": self.tmp,
            "ASSETS_DIR": self.tmp / "assets",
            "OUTPUT_HTML": self.tmp / "bench.html",
            "OUTPUT_CSS": self.tmp / "assets" / "bench.css",
            "OUTPUT_JS": self.tmp / "assets" / "bench.js",
        }
        values.update(extra)
        return mock.patch.multiple(be, **values)

    def test_validate_targets_accepts_regular_new_files(self):
        with self._patched():
            be.validate_targets({self.tmp / "new.html": b"x", self.tmp / "sub" / "new.css": b"y"})

    def test_refuses_symlink_target(self):
        real = self.tmp / "real.html"
        real.write_bytes(b"x")
        link = self.tmp / "link.html"
        os.symlink(real, link)
        with self._patched():
            with self.assertRaises(be.ExplorerError) as ctx:
                be.validate_targets({link: b"y"})
            self.assertIn("symlink", str(ctx.exception))
            self.assertEqual(real.read_bytes(), b"x")

    def test_refuses_non_regular_target(self):
        directory = self.tmp / "dir.html"
        directory.mkdir()
        with self._patched():
            with self.assertRaises(be.ExplorerError) as ctx:
                be.validate_targets({directory: b"y"})
            self.assertIn("not a regular file", str(ctx.exception))

    def test_refuses_symlinked_parent_directory(self):
        real_dir = self.tmp / "realdir"
        real_dir.mkdir()
        link_dir = self.tmp / "linkdir"
        os.symlink(real_dir, link_dir)
        with self._patched():
            with self.assertRaises(be.ExplorerError) as ctx:
                be.validate_targets({link_dir / "bench.html": b"y"})
            self.assertIn("parent is not a regular directory", str(ctx.exception))
            self.assertFalse((real_dir / "bench.html").exists())

    def test_refuses_hardlinked_outputs(self):
        base = self.tmp / "base.html"
        base.write_bytes(b"x")
        left = self.tmp / "left.html"
        right = self.tmp / "right.html"
        os.link(base, left)
        os.link(base, right)
        with self._patched():
            with self.assertRaises(be.ExplorerError) as ctx:
                be.validate_targets({left: b"a", right: b"b"})
            self.assertIn("refers to the same file", str(ctx.exception))
            self.assertEqual(base.read_bytes(), b"x")

    def test_refuses_hardlink_to_protected_input_when_supported(self):
        hard = self.tmp / "hard.html"
        try:
            os.link(str(be.ITEMS_PATH), str(hard))
        except OSError:
            self.skipTest("hard links across filesystems are not supported here")
        with self._patched():
            with self.assertRaises(be.ExplorerError) as ctx:
                be.validate_targets({hard: b"a"})
            self.assertIn("input or source file", str(ctx.exception))

    def test_refuses_output_that_is_an_input(self):
        with self.assertRaises(be.ExplorerError):
            be.validate_targets({be.TEMPLATE_HTML: b"x"})
        with self.assertRaises(be.ExplorerError):
            be.validate_targets({be.ITEMS_PATH: b"x"})
        with self.assertRaises(be.ExplorerError):
            be.validate_targets({be.WORKBENCH_HTML: b"x"})

    def test_build_refuses_symlink_target_and_writes_nothing(self):
        real = self.tmp / "real.html"
        real.write_bytes(b"x")
        link = self.tmp / "bench.html"
        os.symlink(real, link)
        with self._patched():
            code, _out, err = quiet(be.cmd_build, None)
            self.assertEqual(code, 2)
            self.assertIn("symlink", err)
            self.assertFalse((self.tmp / "assets" / "bench.css").exists())
            self.assertFalse((self.tmp / "assets" / "bench.js").exists())
            self.assertEqual(real.read_bytes(), b"x")

    def test_build_and_check_in_temp_directory(self):
        with self._patched():
            code, out, err = quiet(be.cmd_build, None)
            self.assertEqual(code, 0, err)
            self.assertIn("explorer: wrote", out)
            for name in ("bench.html", "assets/bench.css", "assets/bench.js"):
                self.assertTrue((self.tmp / name).is_file(), name)
            code, out, err = quiet(be.cmd_check, None)
            self.assertEqual(code, 0, err)
            self.assertIn("explorer check ok", out)
            listing = sorted(os.listdir(str(self.tmp)))
            assets_listing = sorted(os.listdir(str(self.tmp / "assets")))
            self.assertEqual(listing, ["assets", "bench.html"])
            self.assertEqual(assets_listing, ["bench.css", "bench.js"])

            html = self.tmp / "bench.html"
            html.write_bytes(html.read_bytes() + b" ")
            code, _out, err = quiet(be.cmd_check, None)
            self.assertEqual(code, 1)
            self.assertIn("differs from generated output", err)
            self.assertTrue(html.read_bytes().endswith(b" "))

            html.write_bytes(be.render_outputs()[be.OUTPUT_HTML])
            css = self.tmp / "assets" / "bench.css"
            css.unlink()
            code, _out, err = quiet(be.cmd_check, None)
            self.assertEqual(code, 1)
            self.assertIn("missing", err)
            css.write_bytes(be.render_outputs()[be.OUTPUT_CSS])

            js = self.tmp / "assets" / "bench.js"
            js.unlink()
            other = self.tmp / "other.js"
            other.write_bytes(be.render_outputs()[be.OUTPUT_JS])
            os.symlink(other, js)
            code, _out, err = quiet(be.cmd_check, None)
            self.assertEqual(code, 1)
            self.assertIn("symlink", err)
            self.assertEqual(sorted(os.listdir(str(self.tmp))), ["assets", "bench.html", "other.js"])


class ExplorerWorkbenchTests(unittest.TestCase):
    def test_workbench_links_and_labels_the_first_round_table(self):
        template = read_repo("examples/playground/index.template.html")
        css = read_repo("examples/playground/playground.css")
        js = read_repo("docs/assets/playground.js")
        index = read_repo("docs/index.html")
        self.assertIn('html[lang="en"] .paired [lang="zh-CN"]', css)
        self.assertIn('html[lang="zh-CN"] .paired [lang="en"]', css)
        self.assertIn("white-space: nowrap; overflow-wrap: normal; word-break: normal;", css)
        self.assertIn('en: "bench.html#lang=en&model=vl&item=cb-085"', js)
        self.assertIn('zh: "bench.html#lang=zh&model=coder&item=cb-004"', js)
        self.assertIn('en: "bench.html#lang=en&model=coder&item=cb-085"', js)
        self.assertIn('href="bench.html#lang=en&model=vl&item=cb-085" data-explorer-link="1"', template)
        self.assertIn('href="bench.html#lang=en&model=coder&item=cb-085" data-explorer-second="1"', template)
        self.assertIn("data-explorer-link=\"1\" data-i18n=\"navExplorer\"", template)
        self.assertIn("First round · VL-4B · heldout split · 80 items · 20 groups", index)
        self.assertIn("first-round Qwen3-VL-4B-Instruct run", index)
        self.assertIn("Second run: Coder-30B in the explorer", index)
        self.assertIn("Open the heldout explorer", index)
        self.assertIn('<span lang="en">', index)
        self.assertIn('<span lang="zh-CN">', index)
        self.assertIn("explorer-cta", index)

    def test_readmes_link_to_the_explorer(self):
        en = read_repo("README.md")
        zh = read_repo("README.zh-CN.md")
        self.assertIn("docs/bench.html", en)
        self.assertIn("docs/bench.html", zh)
        self.assertIn("bench.html#lang=en&model=vl&item=cb-085", en)
        self.assertIn("bench.html#lang=zh&model=coder&item=cb-004", zh)
        self.assertIn("python3 -m examples.build_explorer", en)
        self.assertIn("python3 -m examples.build_explorer", zh)
        for rel in ("consentbench/README.md", "consentbench/README.zh-CN.md"):
            text = read_repo(rel)
            self.assertIn("../docs/bench.html", text, rel)
            self.assertIn("build_explorer", text, rel)

    def test_ci_runs_the_explorer_check(self):
        ci = read_repo(".github/workflows/ci.yml")
        self.assertIn("python3 -m examples.build_explorer --check", ci)
        self.assertIn("docs/bench.html", ci)
        self.assertIn("docs/assets/bench.js", ci)


if __name__ == "__main__":
    unittest.main()
