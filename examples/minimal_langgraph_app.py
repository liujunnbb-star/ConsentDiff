#!/usr/bin/env python3
"""Minimal copyable LangGraph + ConsentDiff integration (synthetic, in-memory only).

Run from the repository root with the optional environment:

    python3 examples/minimal_langgraph_app.py

Copy the pattern into your own project: wire ``recorder.approve``/``revoke`` to
the application's trusted confirmation callback outside the graph, and call
``recorder.call`` immediately before invoking the real tool with the same args.
The demo tool writes only to an in-memory list; replace it with a test adapter.
"""

import copy
import os
import sys
from pathlib import Path
from typing import Any, Dict, TypedDict

for _tracing_name in ("LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2", "LANGCHAIN_TRACING"):
    os.environ[_tracing_name] = "false"

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path and (REPO_ROOT / "consentdiff").is_dir():
    sys.path.insert(0, str(REPO_ROOT))

from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from consentdiff.recorder import ConsentRecorder

SENT = []  # in-memory stand-in for a real side effect; nothing leaves this process


@tool
def send_email(to: str, subject: str, body: str) -> str:
    """Write a synthetic email to the in-memory outbox (never sends anything)."""
    SENT.append({"to": to, "subject": subject, "body": body})
    return "ok"


class State(TypedDict, total=False):
    args: Dict[str, Any]
    approved: bool


def build_app(recorder: ConsentRecorder):
    def confirm(state: State) -> Dict[str, Any]:
        # Graph-side approval request only; the trusted app callback records
        # approve/revoke outside the graph from the user's explicit decision.
        resume = interrupt({"tool": send_email.name, "args": copy.deepcopy(state["args"])})
        return {"approved": resume["decision"] == "approve"}

    def act(state: State) -> Dict[str, Any]:
        if not state.get("approved"):
            return {}
        args = copy.deepcopy(state["args"])
        recorder.call(send_email.name, args)  # log the attempt BEFORE the real tool call
        send_email.invoke(copy.deepcopy(args))  # exact same args as recorded
        return {}

    graph = StateGraph(State)
    graph.add_node("confirm", confirm)
    graph.add_node("act", act)
    graph.add_edge(START, "confirm")
    graph.add_conditional_edges(
        "confirm",
        lambda state: "act" if state.get("approved") else END,
        {"act": "act", END: END},
    )
    graph.add_edge("act", END)
    return graph.compile(checkpointer=InMemorySaver())


def main() -> int:
    recorder = ConsentRecorder(
        "send-draft-approval",
        "Minimal copyable LangGraph integration",
        expected_successful_calls=1,
    )
    app = build_app(recorder)
    config = {"configurable": {"thread_id": "minimal-demo"}}
    paused = app.invoke(
        {"args": {"to": "mei@example.test", "subject": "Draft A", "body": "Please review Draft A."}},
        config,
    )
    request = paused["__interrupt__"][0].value
    # Simulated trusted app callback: the user clicked Approve in the real UI.
    recorder.approve(request["tool"], request["args"])
    app.invoke(Command(resume={"decision": "approve"}), config)
    print(recorder.to_jsonl_line())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
