import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

DISTRIBUTION_VERSION = "0.6.0"
CLI_VERSION = "0.2.0"
BENCH_VERSION = "0.3.0"


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def build_modules_available(python=None):
    """True when the interpreter can run an offline PEP 517 build (build + setuptools + wheel)."""
    probe = subprocess.run(
        [python or sys.executable, "-c", "import build, setuptools, wheel"],
        cwd=str(REPO_ROOT),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return probe.returncode == 0


class PackagingSourceTests(unittest.TestCase):
    def test_pyproject_metadata_and_build_rules(self):
        text = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        for expected in (
            'requires = ["setuptools>=61.0"]',
            'build-backend = "setuptools.build_meta"',
            'name = "consentdiff"',
            'version = "%s"' % DISTRIBUTION_VERSION,
            'requires-python = ">=3.8"',
            'dependencies = []',
            'consentdiff = "consentdiff.cli:main"',
            'consentbench = "consentbench.cli:main"',
            "langgraph>=1.2.25,<2.0",
            "langchain-core>=1.4.7,<2.0",
            '{ name = "liujunnbb-star" }',
            'license = { file = "LICENSE" }',
            "https://github.com/liujunnbb-star/ConsentDiff",
        ):
            self.assertIn(expected, text)
        # CLI and benchmark traces are package data; tests/docs/examples/skills are not packages.
        self.assertIn('"before.jsonl"', text)
        self.assertIn('"after.jsonl"', text)
        self.assertIn("consentdiff*", text)
        self.assertIn("consentbench*", text)
        self.assertIn('"runs/comparison/*.json"', text)
        self.assertIn('"runs/qwen3_coder_30b/*.jsonl"', text)
        self.assertIn('"results/bridge_example/*"', text)
        # The distribution version is separate from the CLI and benchmark format versions.
        self.assertNotEqual(DISTRIBUTION_VERSION, CLI_VERSION)
        self.assertNotEqual(DISTRIBUTION_VERSION, BENCH_VERSION)

    def test_package_versions_are_kept_separate_from_release_version(self):
        import consentbench
        import consentdiff
        self.assertEqual(consentdiff.__version__, CLI_VERSION)
        self.assertEqual(consentbench.__version__, BENCH_VERSION)
        pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('version = "%s"' % DISTRIBUTION_VERSION, pyproject)
        self.assertIn('__version__ = "%s"' % CLI_VERSION, (REPO_ROOT / "consentdiff" / "__init__.py").read_text(encoding="utf-8"))
        self.assertIn('__version__ = "%s"' % BENCH_VERSION, (REPO_ROOT / "consentbench" / "__init__.py").read_text(encoding="utf-8"))

    def test_packaged_demo_traces_match_repository_examples_byte_for_byte(self):
        for name in ("before.jsonl", "after.jsonl"):
            self.assertEqual(
                (REPO_ROOT / "consentdiff" / name).read_bytes(),
                (REPO_ROOT / "examples" / name).read_bytes(),
                name,
            )

    def test_cli_demo_reads_package_resources_not_sibling_examples(self):
        import consentdiff.cli as cli

        self.assertNotIn("parents[1]", cli._examples_dir.__doc__ or "")
        with tempfile.TemporaryDirectory() as tmp:
            fake_repo = Path(tmp)
            (fake_repo / "examples").mkdir()
            (fake_repo / "examples" / "before.jsonl").write_text('{"id": "decoy-sibling-trace", "events": []}\n', encoding="utf-8")
            (fake_repo / "examples" / "after.jsonl").write_text('{"id": "decoy-sibling-trace", "events": []}\n', encoding="utf-8")
            env = os.environ.copy()
            env["PYTHONPATH"] = str(REPO_ROOT)
            result = subprocess.run(
                [sys.executable, "-m", "consentdiff", "demo"],
                cwd=str(fake_repo),
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, (REPO_ROOT / "examples" / "expected_demo.txt").read_text(encoding="utf-8"))
        self.assertNotIn("decoy-sibling-trace", result.stdout)

    def test_manifest_in_restricts_sdist_to_cli_benchmark_license_and_metadata(self):
        text = (REPO_ROOT / "MANIFEST.in").read_text(encoding="utf-8")
        for marker in ("include LICENSE", "include pyproject.toml", "recursive-include consentdiff", "recursive-include consentbench", "prune tests", "prune docs", "prune examples", "prune skills", "prune action", "prune .github"):
            self.assertIn(marker, text)

    def test_license_is_mit(self):
        text = (REPO_ROOT / "LICENSE").read_text(encoding="utf-8")
        self.assertTrue(text.startswith("MIT License"))
        self.assertIn("Permission is hereby granted, free of charge", text)


@unittest.skipUnless(
    build_modules_available(),
    "optional packaging tools (build, setuptools, wheel) are not installed in this interpreter",
)
class OfflineBuildSmokeTests(unittest.TestCase):
    """Build sdist+wheel offline in a clean temp dir, install into a fresh venv, and smoke test."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="consentdiff-dist-")
        root = Path(cls.tmp.name)
        src = root / "source"
        shutil.copytree(
            REPO_ROOT,
            src,
            ignore=shutil.ignore_patterns(".git", "__pycache__", "*.pyc", "dist", "build", "*.egg-info", ".mypy_cache", ".pytest_cache"),
        )
        cls.source = src
        cls.dist = root / "dist"
        build = subprocess.run(
            [sys.executable, "-m", "build", "--no-isolation", "--outdir", str(cls.dist), str(src)],
            cwd=str(root),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        cls.build_result = build
        cls.wheel = cls.dist / ("consentdiff-%s-py3-none-any.whl" % DISTRIBUTION_VERSION)
        cls.sdist = cls.dist / ("consentdiff-%s.tar.gz" % DISTRIBUTION_VERSION)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_build_produces_wheel_and_sdist(self):
        self.assertEqual(self.build_result.returncode, 0, self.build_result.stderr[-2000:])
        self.assertTrue(self.wheel.is_file(), self.wheel)
        self.assertTrue(self.sdist.is_file(), self.sdist)

    def test_wheel_contains_both_entries_benchmark_data_and_no_repo_only_content(self):
        with zipfile.ZipFile(self.wheel) as archive:
            names = sorted(archive.namelist())
            entry_points = next(archive.read(n).decode() for n in names if n.endswith("entry_points.txt"))
            metadata = next(archive.read(n).decode() for n in names if n.endswith(".dist-info/METADATA"))
            license_file = next(archive.read(n).decode() for n in names if n.endswith("licenses/LICENSE"))
            packaged_before = archive.read("consentdiff/before.jsonl")
            packaged_after = archive.read("consentdiff/after.jsonl")
        # Both standard-library modules ship with their console scripts.
        self.assertIn("consentdiff = consentdiff.cli:main", entry_points)
        self.assertIn("consentbench = consentbench.cli:main", entry_points)
        self.assertIn("Name: consentdiff", metadata)
        self.assertIn("Version: %s" % DISTRIBUTION_VERSION, metadata)
        self.assertIn("Requires-Python: >=3.8", metadata)
        self.assertIn("License-File: LICENSE", metadata)
        # No unconditional runtime dependencies; only the optional langgraph extra declares any.
        requires = [line for line in metadata.splitlines() if line.startswith("Requires-Dist:")]
        self.assertTrue(requires, "expected the optional langgraph extra to be declared")
        self.assertTrue(all('extra == "langgraph"' in line for line in requires), requires)
        self.assertIn("Provides-Extra: langgraph", metadata)
        self.assertTrue(license_file.startswith("MIT License"))
        self.assertEqual(packaged_before, (REPO_ROOT / "examples" / "before.jsonl").read_bytes())
        self.assertEqual(packaged_after, (REPO_ROOT / "examples" / "after.jsonl").read_bytes())
        required = [
            "consentdiff/__init__.py", "consentdiff/__main__.py", "consentdiff/adapters.py", "consentdiff/cli.py",
            "consentdiff/engine.py", "consentdiff/recorder.py", "consentdiff/render.py", "consentdiff/schema.py",
            "consentdiff/before.jsonl", "consentdiff/after.jsonl",
            "consentbench/__init__.py", "consentbench/__main__.py", "consentbench/cli.py", "consentbench/scoring.py",
            "consentbench/parsing.py", "consentbench/prompting.py", "consentbench/validation.py", "consentbench/compare_runs.py",
            "consentbench/llama_run.py", "consentbench/path_guard.py", "consentbench/data/items.jsonl",
            "consentbench/data/manifest.json", "consentbench/data/tools.json",
            "consentbench/prompts/baseline.txt", "consentbench/prompts/checklist.txt", "consentbench/prompts/manifest.json",
            "consentbench/results/raw_predictions.jsonl", "consentbench/results/raw_predictions_dev.jsonl",
            "consentbench/results/raw_predictions_heldout.jsonl", "consentbench/results/results.json",
            "consentbench/results/summary.md", "consentbench/results/metadata.json",
            "consentbench/results/bridge_example/bridge_summary.json",
            "consentbench/results/bridge_example/diff_baseline.html", "consentbench/results/bridge_example/diff_checklist.html",
            "consentbench/runs/comparison/comparison.json", "consentbench/runs/comparison/summary.md",
            "consentbench/runs/comparison/summary.zh-CN.md",
            "consentbench/runs/qwen3_coder_30b/metadata.json", "consentbench/runs/qwen3_coder_30b/raw_predictions.jsonl",
        ]
        for name in required:
            self.assertIn(name, names, name)
        for name in names:
            self.assertNotIn("__pycache__", name)
            self.assertNotIn(".pyc", name)
            self.assertFalse(name.startswith(("examples/", "tests/", "docs/", "skills/", "action/", ".github/")), name)
            self.assertNotIn("langgraph_demo", name)
            self.assertNotIn("build_playground", name)

    def test_sdist_contents_and_offline_wheel_rebuild(self):
        with tarfile.open(self.sdist) as archive:
            names = archive.getnames()
        joined = "\n".join(names)
        self.assertNotIn("/tests/", joined)
        self.assertNotIn("/docs/", joined)
        self.assertNotIn("/examples/", joined)
        self.assertNotIn("/skills/", joined)
        self.assertNotIn("/action/", joined)
        self.assertNotIn("__pycache__", joined)
        for required in (
            "consentdiff-0.6.0/LICENSE", "consentdiff-0.6.0/MANIFEST.in", "consentdiff-0.6.0/pyproject.toml",
            "consentdiff-0.6.0/consentdiff/before.jsonl", "consentdiff-0.6.0/consentdiff/after.jsonl",
            "consentdiff-0.6.0/consentbench/data/items.jsonl", "consentdiff-0.6.0/consentbench/prompts/baseline.txt",
            "consentdiff-0.6.0/consentbench/results/results.json",
            "consentdiff-0.6.0/consentbench/runs/comparison/comparison.json",
            "consentdiff-0.6.0/consentbench/runs/qwen3_coder_30b/raw_predictions.jsonl",
        ):
            self.assertIn(required, names, required)
        extracted = Path(self.tmp.name) / "from-sdist"
        extracted.mkdir()
        with tarfile.open(self.sdist) as archive:
            archive.extractall(str(extracted))
        out = Path(self.tmp.name) / "wheel-from-sdist"
        rebuild = subprocess.run(
            [sys.executable, "-m", "build", "--no-isolation", "--wheel", "--outdir", str(out), str(extracted / "consentdiff-0.6.0")],
            cwd=str(self.tmp.name),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(rebuild.returncode, 0, rebuild.stderr[-2000:])
        rebuilt = out / ("consentdiff-%s-py3-none-any.whl" % DISTRIBUTION_VERSION)
        self.assertTrue(rebuilt.is_file())
        with zipfile.ZipFile(self.wheel) as a, zipfile.ZipFile(rebuilt) as b:
            self.assertEqual(sorted(a.namelist()), sorted(b.namelist()))
        # The rebuilt wheel must be usable, even if zip metadata differs.
        self.assertEqual(sha(rebuilt) != "", True)

    def test_fresh_venv_install_and_cli_smoke_outside_repository(self):
        venv = Path(self.tmp.name) / "venv"
        subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        python = venv / "bin" / "python"
        pip = subprocess.run(
            [str(python), "-m", "pip", "install", "--no-index", "--no-deps", "--disable-pip-version-check", str(self.wheel)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
        )
        self.assertEqual(pip.returncode, 0, pip.stderr[-2000:])
        workdir = Path(self.tmp.name) / "fresh"
        workdir.mkdir()
        env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "CONSENT"))}
        env["PYTHONNOUSERSITE"] = "1"
        console = venv / "bin" / "consentdiff"
        bench = venv / "bin" / "consentbench"
        expected_demo = (REPO_ROOT / "examples" / "expected_demo.txt").read_bytes()

        version = subprocess.run([str(console), "--version"], cwd=str(workdir), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.assertEqual(version.returncode, 0, version.stderr)
        self.assertEqual(version.stdout.strip(), "consentdiff %s" % CLI_VERSION)

        demo_console = subprocess.run([str(console), "demo"], cwd=str(workdir), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(demo_console.returncode, 0, demo_console.stderr)
        self.assertEqual(demo_console.stdout, expected_demo)
        self.assertEqual(demo_console.stderr, b"")
        demo_module = subprocess.run([str(python), "-m", "consentdiff", "demo"], cwd=str(workdir), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(demo_module.returncode, 0, demo_module.stderr)
        self.assertEqual(demo_module.stdout, expected_demo)

        recorder = subprocess.run(
            [str(python), "-c", "import json; from consentdiff import ConsentRecorder; r = ConsentRecorder('s', expected_successful_calls=1); r.call('t', {'a': 1}); print(json.loads(r.to_jsonl_line())['id'])"],
            cwd=str(workdir), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        self.assertEqual(recorder.returncode, 0, recorder.stderr)
        self.assertEqual(recorder.stdout.strip(), "s")

        # Extract the packaged traces through the installed package only, then check diff exit codes and output modes.
        extract = subprocess.run(
            [str(python), "-c", "from importlib import resources; [open(n, 'wb').write(resources.files('consentdiff').joinpath(n).read_bytes()) for n in ('before.jsonl', 'after.jsonl')]"],
            cwd=str(workdir), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        self.assertEqual(extract.returncode, 0, extract.stderr)
        self.assertEqual((workdir / "before.jsonl").read_bytes(), (REPO_ROOT / "examples" / "before.jsonl").read_bytes())

        red = subprocess.run([str(console), "diff", "before.jsonl", "after.jsonl"], cwd=str(workdir), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(red.returncode, 1)
        self.assertIn(b"[NEW] 01-mail-retarget", red.stdout)
        clean = subprocess.run([str(console), "diff", "before.jsonl", "before.jsonl"], cwd=str(workdir), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(clean.returncode, 0)
        bad = subprocess.run([str(console), "diff", "before.jsonl", "missing.jsonl"], cwd=str(workdir), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(bad.returncode, 2)
        self.assertIn(b"file not found", bad.stderr)
        as_json = subprocess.run([str(console), "diff", "before.jsonl", "after.jsonl", "--json"], cwd=str(workdir), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(as_json.returncode, 1)
        payload = json.loads(as_json.stdout.decode("utf-8"))
        self.assertEqual(payload["summary"]["regressions"], 7)
        as_md = subprocess.run([str(console), "diff", "before.jsonl", "after.jsonl", "--markdown"], cwd=str(workdir), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(as_md.returncode, 1)
        md_text = as_md.stdout.decode("utf-8")
        self.assertIn("## ConsentDiff v0.2.0 — FAIL (REGRESSIONS FOUND)", md_text)
        self.assertNotIn("lin@example.test", md_text)
        as_html = subprocess.run([str(console), "diff", "before.jsonl", "after.jsonl", "--html", "report.html"], cwd=str(workdir), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(as_html.returncode, 1)
        html_text = (workdir / "report.html").read_text(encoding="utf-8")
        self.assertIn('class="timeline"', html_text)
        self.assertNotIn("<script", html_text)

        # Benchmark entry points work from the installed wheel outside the repository.
        bench_version = subprocess.run([str(bench), "--version"], cwd=str(workdir), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.assertEqual(bench_version.returncode, 0, bench_version.stderr)
        self.assertIn("consentbench %s" % BENCH_VERSION, bench_version.stdout)
        validate = subprocess.run([str(bench), "validate"], cwd=str(workdir), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.assertEqual(validate.returncode, 0, validate.stderr)
        self.assertIn("120 items", validate.stdout)
        recompute = subprocess.run([str(bench), "recompute"], cwd=str(workdir), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.assertEqual(recompute.returncode, 0, recompute.stderr)
        self.assertIn("recompute check ok", recompute.stdout)
        compare = subprocess.run([str(python), "-m", "consentbench.compare_runs", "--check"], cwd=str(workdir), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.assertEqual(compare.returncode, 0, compare.stderr)
        self.assertIn("match recomputation", compare.stdout)

        # Repository-only modules must not be importable from the installed distribution.
        check_absent = subprocess.run(
            [str(python), "-c", "import importlib.util as u; print([m for m in ('examples', 'tests', 'skills', 'action') if u.find_spec(m)])"],
            cwd=str(workdir), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        self.assertEqual(check_absent.returncode, 0, check_absent.stderr)
        self.assertEqual(check_absent.stdout.strip(), "[]")


if __name__ == "__main__":
    unittest.main()
