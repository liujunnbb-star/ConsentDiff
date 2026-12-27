"""Shared output-path conflict protection for ConsentBench commands (stdlib only).

Every file-writing command validates its planned outputs before creating
directories or writing anything. An output that refers to an input or to
another output through the same path, a symlink, or a hardlink is refused with
``PathConflictError`` (caught by the CLI and reported with exit code 2), with
all existing files left untouched. Symlink outputs, existing non-regular
outputs, and outputs whose nearest existing ancestor is not a directory are
also refused.
"""

import os
from pathlib import Path


class PathConflictError(ValueError):
    """An output path conflicts with an input, another output, or is unsafe to write."""


def paths_refer_to_same_file(left, right):
    """Return True when two paths are the same or symlink/hardlink to the same file."""
    left = os.fspath(left)
    right = os.fspath(right)
    try:
        if os.path.exists(left) and os.path.exists(right) and os.path.samefile(left, right):
            return True
    except OSError:
        pass
    try:
        left_real = os.path.normcase(os.path.realpath(left))
        right_real = os.path.normcase(os.path.realpath(right))
        if left_real == right_real:
            return True
    except OSError:
        pass
    return os.path.normcase(os.path.abspath(left)) == os.path.normcase(os.path.abspath(right))


def _nearest_existing_ancestor(path):
    current = Path(os.path.abspath(os.fspath(path))).parent
    while not os.path.lexists(str(current)):
        parent = current.parent
        if parent == current:
            break
        current = parent
    return current


def check_output_paths(inputs, outputs):
    """Refuse unsafe or conflicting outputs before any directory or file is written.

    ``inputs`` and ``outputs`` are sequences of ``(label, path)`` pairs. Raises
    ``PathConflictError`` with a message naming both conflicting sides.
    """
    input_list = [(label, os.fspath(path)) for label, path in inputs]
    output_list = [(label, os.fspath(path)) for label, path in outputs]

    for index, (out_label, out_path) in enumerate(output_list):
        for in_label, in_path in input_list:
            if paths_refer_to_same_file(out_path, in_path):
                raise PathConflictError(
                    "refusing to write %s to %s: it is the same file as input %s (%s) "
                    "via the same path, a symlink, or a hardlink; inputs are never modified"
                    % (out_label, out_path, in_label, in_path)
                )
        for other_label, other_path in output_list[:index]:
            if paths_refer_to_same_file(out_path, other_path):
                raise PathConflictError(
                    "refusing to write outputs: %s (%s) and %s (%s) refer to the same file "
                    "via the same path, a symlink, or a hardlink"
                    % (other_label, other_path, out_label, out_path)
                )

    for out_label, out_path in output_list:
        if os.path.islink(out_path):
            raise PathConflictError("refusing to write %s through a symlink: %s" % (out_label, out_path))
        if os.path.exists(out_path) and not os.path.isfile(out_path):
            raise PathConflictError(
                "refusing to write %s: path exists and is not a regular file: %s" % (out_label, out_path)
            )
        ancestor = _nearest_existing_ancestor(out_path)
        if os.path.lexists(str(ancestor)) and not os.path.isdir(str(ancestor)):
            raise PathConflictError(
                "cannot write %s to %s: parent path is not a directory: %s" % (out_label, out_path, ancestor)
            )


def dataset_input_paths(data_path=None, data_label="dataset items"):
    """Return the frozen benchmark input files protected from accidental overwrite.

    The default ITEMS_PATH is always protected; an explicit data_path (for
    example --data or --predictions) is added as an extra protected input.
    """
    from .build_dataset import DATA_MANIFEST_PATH, PROMPT_MANIFEST_PATH
    from .prompting import ITEMS_PATH, PROMPTS_DIR, TOOLS_PATH

    paths = [
        ("dataset items", os.fspath(Path(ITEMS_PATH))),
        ("tool schemas", os.fspath(Path(TOOLS_PATH))),
        ("baseline prompt", os.fspath(Path(PROMPTS_DIR) / "baseline.txt")),
        ("checklist prompt", os.fspath(Path(PROMPTS_DIR) / "checklist.txt")),
        ("data manifest", os.fspath(DATA_MANIFEST_PATH)),
        ("prompt manifest", os.fspath(PROMPT_MANIFEST_PATH)),
    ]
    if data_path is not None:
        paths.insert(1, (data_label, os.fspath(Path(data_path))))
    return paths
