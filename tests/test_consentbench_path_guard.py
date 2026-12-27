import os
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from consentbench.path_guard import (
    PathConflictError,
    check_output_paths,
    dataset_input_paths,
    paths_refer_to_same_file,
)


class PathGuardTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.input = self.tmp / "input.jsonl"
        self.input.write_text("original\n", encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def test_same_or_normalized_output_refused(self):
        with self.assertRaises(PathConflictError) as ctx:
            check_output_paths([("--predictions", self.input)], [("--out-md", self.input)])
        self.assertIn("same file as input", str(ctx.exception))
        weird = self.tmp / "sub" / ".." / "input.jsonl"
        with self.assertRaises(PathConflictError) as ctx:
            check_output_paths([("--predictions", self.input)], [("--out-json", weird)])
        self.assertIn("--out-json", str(ctx.exception))
        self.assertEqual(self.input.read_text(encoding="utf-8"), "original\n")

    def test_symlink_and_hardlink_to_input_refused(self):
        sym = self.tmp / "sym.json"
        os.symlink(self.input, sym)
        self.assertTrue(paths_refer_to_same_file(self.input, sym))
        with self.assertRaises(PathConflictError):
            check_output_paths([("--predictions", self.input)], [("--out-md", sym)])
        hard = self.tmp / "hard.json"
        os.link(self.input, hard)
        self.assertTrue(paths_refer_to_same_file(self.input, hard))
        with self.assertRaises(PathConflictError):
            check_output_paths([("--predictions", self.input)], [("--out-md", hard)])
        self.assertEqual(self.input.read_text(encoding="utf-8"), "original\n")

    def test_output_output_conflicts(self):
        same = self.tmp / "out"
        with self.assertRaises(PathConflictError) as ctx:
            check_output_paths([], [("--out-json", same), ("--out-md", same)])
        self.assertIn("refer to the same file", str(ctx.exception))

        left = self.tmp / "left.json"
        right = self.tmp / "right.md"
        left.write_text("KEEP", encoding="utf-8")
        os.link(left, right)
        with self.assertRaises(PathConflictError) as ctx:
            check_output_paths([], [("--out-json", left), ("--out-md", right)])
        self.assertIn("refer to the same file", str(ctx.exception))
        self.assertEqual(left.read_text(encoding="utf-8"), "KEEP")
        self.assertEqual(right.read_text(encoding="utf-8"), "KEEP")

        target = self.tmp / "target.md"
        sym = self.tmp / "sym.md"
        os.symlink(target, sym)
        with self.assertRaises(PathConflictError) as ctx:
            check_output_paths([], [("--out-json", sym), ("--out-md", target)])
        self.assertIn("refer to the same file", str(ctx.exception))
        self.assertFalse(target.exists())

    def test_symlink_directory_and_bad_parent_refused(self):
        unrelated = self.tmp / "unrelated.txt"
        unrelated.write_text("u", encoding="utf-8")
        sym = self.tmp / "out_sym"
        os.symlink(unrelated, sym)
        with self.assertRaises(PathConflictError) as ctx:
            check_output_paths([], [("--out-md", sym)])
        self.assertIn("symlink", str(ctx.exception))
        self.assertEqual(unrelated.read_text(encoding="utf-8"), "u")

        directory = self.tmp / "outdir"
        directory.mkdir()
        with self.assertRaises(PathConflictError):
            check_output_paths([], [("--out-md", directory)])

        parent_file = self.tmp / "file.txt"
        parent_file.write_text("f", encoding="utf-8")
        with self.assertRaises(PathConflictError):
            check_output_paths([], [("--out-md", parent_file / "out.json")])
        self.assertEqual(parent_file.read_text(encoding="utf-8"), "f")

    def test_dataset_input_paths_always_protect_default_items(self):
        from consentbench.prompting import ITEMS_PATH

        default = Path(ITEMS_PATH).resolve()
        for data_path, label in ((None, "dataset items"), ("custom.csv", "--predictions"), ("other.csv", "--data")):
            paths = dataset_input_paths(data_path, label)
            resolved = [Path(path).resolve() for _name, path in paths]
            self.assertIn(default, resolved, (data_path, paths))
        custom_paths = dataset_input_paths("custom.csv", "--predictions")
        self.assertTrue(
            any(name == "--predictions" and Path(path).name == "custom.csv" for name, path in custom_paths)
        )
        with self.assertRaises(PathConflictError) as ctx:
            check_output_paths(custom_paths, [("--out-md", ITEMS_PATH)])
        self.assertIn("same file as input dataset items", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
