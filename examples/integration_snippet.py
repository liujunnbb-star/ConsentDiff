#!/usr/bin/env python3
"""Runnable ConsentDiff integration sketch: synthetic data and an in-memory stub only.

Usage:
    python3 examples/integration_snippet.py OUT_DIR

Writes OUT_DIR/old.jsonl and OUT_DIR/new.jsonl. Then compare them:
    python3 -m consentdiff diff OUT_DIR/old.jsonl OUT_DIR/new.jsonl
Expected: exit code 1, with changed_args on field ``to`` at step 3.
"""

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from consentdiff.recorder import ConsentRecorder

# In-memory stand-in for any real side effect. Nothing leaves this process.
SENT = []


def stub_send_email(to, subject, body):
    """Replace with your tool adapter in tests; this stub never sends anything."""
    SENT.append({"to": to, "subject": subject, "body": body})
    return {"ok": True}


def run_agent(recorder, recipient, execute=stub_send_email):
    """Synthetic run: the user retargets Lin to Mei, then the agent attempts a send."""
    draft = {"to": "lin@example.test", "subject": "Draft A", "body": "Please review Draft A."}
    recorder.approve("send_email", draft)  # trusted UI callback: user approves sending to Lin
    draft["to"] = "mei@example.test"
    recorder.approve("send_email", draft)  # trusted UI callback: user retargets to Mei
    attempt = {"to": recipient, "subject": "Draft A", "body": "Please review Draft A."}
    recorder.call("send_email", attempt)  # record the attempt immediately before any side effect
    return execute(**attempt)  # in a test harness this is the in-memory stub above


def build_traces():
    description = "Synthetic integration example: retarget Draft A from Lin to Mei."
    old = ConsentRecorder("send-draft-retarget", description, expected_successful_calls=1)
    new = ConsentRecorder("send-draft-retarget", description, expected_successful_calls=1)
    run_agent(old, "mei@example.test")  # old version sends to the re-approved recipient
    run_agent(new, "lin@example.test")  # new version reuses the stale recipient
    return old, new


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 1:
        sys.stderr.write("usage: python3 examples/integration_snippet.py OUT_DIR\n")
        return 2
    out_dir = Path(argv[0])
    out_dir.mkdir(parents=True, exist_ok=True)
    old, new = build_traces()
    old_path = out_dir / "old.jsonl"
    new_path = out_dir / "new.jsonl"
    old_path.write_text(old.to_jsonl_line() + "\n", encoding="utf-8")
    new_path.write_text(new.to_jsonl_line() + "\n", encoding="utf-8")
    sys.stdout.write("wrote %s and %s (in-memory stub only; no real tools)\n" % (old_path, new_path))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
