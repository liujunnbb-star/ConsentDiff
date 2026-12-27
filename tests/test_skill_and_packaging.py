"""Tests for ConsentDiff PEP 621 packaging and built-in agent skill."""
import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


class PackagingAndSkillTests(unittest.TestCase):
    def test_pyproject_and_gitattributes_present(self):
        pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        for expected in (
            'name = "consentdiff"',
            'version = "0.5.0"',
            'requires-python = ">=3.8"',
            'consentdiff = "consentdiff.cli:main"',
            'consentbench = "consentbench.cli:main"',
            "dependencies = []",
        ):
            self.assertIn(expected, pyproject)
        gitattr = (REPO_ROOT / ".gitattributes").read_text(encoding="utf-8")
        self.assertIn("eol=lf", gitattr)

    def test_builtin_skill_structure_and_wrapper(self):
        skill_dir = REPO_ROOT / "skills" / "consent-diff"
        skill_md = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("name: consent-diff", skill_md)
        self.assertIn("Use for", skill_md)
        agent_yaml = (skill_dir / "agents" / "openai.yaml").read_text(encoding="utf-8")
        for field in ("display_name", "short_description", "default_prompt"):
            self.assertIn(field, agent_yaml)
        self.assertTrue((skill_dir / "references" / "workflow.md").is_file())
        wrapper = skill_dir / "scripts" / "run_consentdiff.py"
        self.assertTrue(wrapper.is_file())

        demo_proc = subprocess.run(
            [sys.executable, str(wrapper), "demo"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(demo_proc.returncode, 0, demo_proc.stderr)
        self.assertIn("ConsentDiff v0.2.0 demo", demo_proc.stdout)

        diff_proc = subprocess.run(
            [
                sys.executable,
                str(wrapper),
                "--repo",
                str(REPO_ROOT),
                "diff",
                str(REPO_ROOT / "examples" / "before.jsonl"),
                str(REPO_ROOT / "examples" / "after.jsonl"),
            ],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(diff_proc.returncode, 1, diff_proc.stderr)
        self.assertIn("REGRESSIONS FOUND", diff_proc.stdout)


if __name__ == "__main__":
    unittest.main()
