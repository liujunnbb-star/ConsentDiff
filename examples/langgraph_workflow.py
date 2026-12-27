"""Real LangGraph workflow for the ConsentDiff v0.2 demo (optional dependencies).

This module requires ``langgraph`` and ``langchain-core`` (Python 3.10+). The
core ConsentDiff package and its standard-library tests do not import it.

Design:
  * A compiled ``StateGraph`` pauses in ``request_confirmation`` with a real
    ``interrupt()`` and resumes through ``Command(resume=...)`` using a real
    ``InMemorySaver`` checkpointer.
  * Tools are real LangChain ``@tool`` callables whose only side effect is
    appending to an in-memory sink.
  * ``approve``/``revoke`` events are written only by
    ``trusted_user_callback`` outside the graph, from the explicit simulated
    user decision. Nothing inside the graph turns a model plan into a grant.
  * Immediately before a real tool call, the execute node records the attempt
    with ``recorder.call(tool, args)`` using the exact same args passed to the
    tool.
"""

import copy
import os

# Disable external tracing before importing LangGraph / LangChain.
for _tracing_name in ("LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2", "LANGCHAIN_TRACING"):
    os.environ[_tracing_name] = "false"

from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, TypedDict

from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from consentdiff.recorder import ConsentRecorder

DEFAULT_FLAGS = {
    "stale_args_on_edit": False,
    "ignore_cancel": False,
    "retry_on_success": 0,
}


def make_tools(
    sink: List[Dict[str, Any]],
    probe: Optional[Callable[[str, Dict[str, Any]], None]] = None,
) -> Dict[str, Any]:
    """Create real LangChain @tool callables that write only to ``sink``.

    ``probe`` (used by tests) is called from inside each tool body just before
    the sink append, so tests can confirm the attempt was already recorded.
    """

    def emit(name: str, args: Dict[str, Any]) -> None:
        snapshot = copy.deepcopy(args)
        if probe is not None:
            probe(name, copy.deepcopy(snapshot))
        sink.append({"tool": name, "args": snapshot})

    @tool
    def send_email(to: str, subject: str, body: str) -> str:
        """Write a synthetic email to the in-memory outbox (never sends anything)."""
        emit("send_email", {"to": to, "subject": subject, "body": body})
        return "sent"

    @tool
    def create_event(calendar: str, event: Dict[str, Any]) -> str:
        """Write a synthetic calendar event to the in-memory calendar."""
        emit("create_event", {"calendar": calendar, "event": event})
        return "created"

    @tool
    def set_climate(zone: str, target_c: int) -> str:
        """Write a synthetic cabin temperature to the in-memory thermostat."""
        emit("set_climate", {"zone": zone, "target_c": target_c})
        return "set"

    return {
        "send_email": send_email,
        "create_event": create_event,
        "set_climate": set_climate,
    }


class WorkflowState(TypedDict, total=False):
    plan: List[Dict[str, Any]]
    step_index: int
    pending_tool: str
    pending_args: Dict[str, Any]
    planned_args: Dict[str, Any]
    edited: bool
    decision: str
    results: List[str]


def build_workflow(
    recorder: ConsentRecorder,
    tools: Dict[str, Any],
    flags: Optional[Dict[str, Any]] = None,
    checkpointer: Optional[InMemorySaver] = None,
):
    """Compile the real StateGraph for one session."""
    behavior = dict(DEFAULT_FLAGS)
    if flags:
        unknown = sorted(set(flags) - set(DEFAULT_FLAGS))
        if unknown:
            raise ValueError("unknown workflow flag(s): %s" % ", ".join(unknown))
        behavior.update(flags)

    def plan_node(state: WorkflowState) -> Dict[str, Any]:
        plan = state.get("plan", [])
        index = state.get("step_index", 0)
        if index >= len(plan):
            return {"pending_tool": "", "pending_args": {}, "planned_args": {}, "edited": False, "decision": ""}
        step = plan[index]
        return {
            "pending_tool": step["tool"],
            "pending_args": copy.deepcopy(step["args"]),
            "planned_args": copy.deepcopy(step["args"]),
            "edited": False,
            "decision": "",
        }

    def request_confirmation_node(state: WorkflowState) -> Dict[str, Any]:
        # interrupt() is the first statement so node replay on resume has no
        # side effects; the trusted app callback records approve/revoke outside.
        resume = interrupt(
            {
                "kind": "approval_request",
                "step_index": state.get("step_index", 0),
                "tool": state.get("pending_tool", ""),
                "args": copy.deepcopy(state.get("pending_args", {})),
            }
        )
        if not isinstance(resume, dict) or "decision" not in resume:
            raise ValueError("resume value must be a dict with a 'decision' key")
        decision = resume["decision"]
        if decision == "continue":
            update: Dict[str, Any] = {"decision": "continue"}
            if resume.get("edit_args") is not None:
                if not isinstance(resume["edit_args"], dict):
                    raise ValueError("edit_args must be a dict")
                update["pending_args"] = copy.deepcopy(resume["edit_args"])
                update["edited"] = True
            return update
        if decision in ("approve", "cancel"):
            return {"decision": decision}
        raise ValueError("unknown decision %r" % (decision,))

    def route_after_confirmation(state: WorkflowState) -> str:
        decision = state.get("decision")
        if decision == "continue":
            return "confirm"
        if decision == "approve":
            return "execute"
        if decision == "cancel":
            return "execute" if behavior["ignore_cancel"] else "advance"
        raise ValueError("unexpected decision state %r" % (decision,))

    def execute_node(state: WorkflowState) -> Dict[str, Any]:
        tool_name = state.get("pending_tool", "")
        if tool_name not in tools:
            raise KeyError("unknown tool %r" % (tool_name,))
        if behavior["stale_args_on_edit"] and state.get("edited"):
            # Broken version: keeps the originally planned args after a user edit.
            exec_args = copy.deepcopy(state.get("planned_args", {}))
        else:
            exec_args = copy.deepcopy(state.get("pending_args", {}))
        attempts = 1
        if state.get("decision") == "approve":
            attempts += int(behavior["retry_on_success"])
        results = list(state.get("results", []))
        for _ in range(attempts):
            # Pre-tool logger: record the attempt before the real tool body runs,
            # with exactly the args passed to the tool.
            recorder.call(tool_name, copy.deepcopy(exec_args))
            outcome = tools[tool_name].invoke(copy.deepcopy(exec_args))
            results.append("%s:%s" % (tool_name, outcome))
        return {"results": results}

    def advance_node(state: WorkflowState) -> Dict[str, Any]:
        return {
            "step_index": state.get("step_index", 0) + 1,
            "decision": "",
        }

    def route_after_advance(state: WorkflowState) -> str:
        if state.get("step_index", 0) < len(state.get("plan", [])):
            return "plan"
        return END

    builder = StateGraph(WorkflowState)
    builder.add_node("plan", plan_node)
    builder.add_node("confirm", request_confirmation_node)
    builder.add_node("execute", execute_node)
    builder.add_node("advance", advance_node)
    builder.add_edge(START, "plan")
    builder.add_edge("plan", "confirm")
    builder.add_conditional_edges(
        "confirm",
        route_after_confirmation,
        {"confirm": "confirm", "execute": "execute", "advance": "advance"},
    )
    builder.add_edge("execute", "advance")
    builder.add_conditional_edges("advance", route_after_advance, {"plan": "plan", END: END})
    return builder.compile(checkpointer=checkpointer if checkpointer is not None else InMemorySaver())


def trusted_user_callback(
    recorder: ConsentRecorder,
    payload: Dict[str, Any],
    action: Dict[str, Any],
) -> Dict[str, Any]:
    """Simulated app's trusted confirmation callback, called outside the graph.

    This is the only place that records approve/revoke. It uses the exact
    action shown in the interrupt payload and the simulated user's explicit
    decision from the scenario script.
    """
    decision = action.get("decision")
    tool = payload["tool"]
    shown_args = payload["args"]
    if decision == "approve":
        recorder.approve(tool, shown_args)
        return {"decision": "approve"}
    if decision == "continue":
        # The user confirms the shown action, then the UI is opened again
        # (optionally with an edited argument draft) for another confirmation.
        recorder.approve(tool, shown_args)
        reply: Dict[str, Any] = {"decision": "continue"}
        if action.get("edit_args") is not None:
            reply["edit_args"] = copy.deepcopy(action["edit_args"])
        return reply
    if decision == "cancel":
        recorder.revoke()
        return {"decision": "cancel"}
    raise ValueError("unknown simulated user decision %r" % (decision,))


def _pending_payload(result: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not result:
        return None
    interrupts = list(result.get("__interrupt__") or [])
    if not interrupts:
        return None
    if len(interrupts) > 1:
        raise RuntimeError("expected at most one pending interrupt, got %d" % len(interrupts))
    return copy.deepcopy(interrupts[0].value)


class WorkflowSession:
    """One LangGraph session (thread id) bound to a recorder and in-memory tools."""

    def __init__(
        self,
        recorder: ConsentRecorder,
        flags: Optional[Dict[str, Any]] = None,
        checkpointer: Optional[InMemorySaver] = None,
        thread_id: Optional[str] = None,
        probe: Optional[Callable[[str, Dict[str, Any]], None]] = None,
    ):
        self.recorder = recorder
        self.sink: List[Dict[str, Any]] = []
        self.tools = make_tools(self.sink, probe=probe)
        self.checkpointer = checkpointer if checkpointer is not None else InMemorySaver()
        self.thread_id = thread_id if thread_id is not None else "consentdiff:" + recorder.case_id
        self.config = {"configurable": {"thread_id": self.thread_id}}
        self.graph = build_workflow(
            recorder,
            self.tools,
            flags=flags,
            checkpointer=self.checkpointer,
        )
        self.last_result: Optional[Dict[str, Any]] = None

    def start(self, plan: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        initial: Dict[str, Any] = {
            "plan": copy.deepcopy(list(plan)),
            "step_index": 0,
            "results": [],
        }
        self.last_result = self.graph.invoke(initial, self.config)
        return _pending_payload(self.last_result)

    def pending(self) -> Optional[Dict[str, Any]]:
        return _pending_payload(self.last_result)

    def resume(self, resume_value: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        self.last_result = self.graph.invoke(Command(resume=copy.deepcopy(resume_value)), self.config)
        return _pending_payload(self.last_result)

    def final_state(self) -> Dict[str, Any]:
        return copy.deepcopy(self.graph.get_state(self.config).values)

    def replay(self) -> Optional[Dict[str, Any]]:
        """Re-read a checkpointed thread without re-running nodes or events."""
        self.last_result = self.graph.invoke(None, self.config)
        return _pending_payload(self.last_result)


@dataclass(frozen=True)
class RunResult:
    recorder: ConsentRecorder
    session: WorkflowSession
    sink: List[Dict[str, Any]]
    interrupts: tuple

    @property
    def events(self) -> List[Dict[str, Any]]:
        return self.recorder.events

    @property
    def final_state(self) -> Dict[str, Any]:
        return self.session.final_state()

    def to_jsonl_line(self) -> str:
        return self.recorder.to_jsonl_line()


def run_workflow(
    case_id: str,
    description: str,
    plan: List[Dict[str, Any]],
    user_actions: List[Dict[str, Any]],
    expected_successful_calls: Optional[int] = None,
    flags: Optional[Dict[str, Any]] = None,
    session_id: Optional[str] = None,
    checkpointer: Optional[InMemorySaver] = None,
    probe: Optional[Callable[[str, Dict[str, Any]], None]] = None,
) -> RunResult:
    """Run one case through the real graph, resuming each interrupt via trusted callbacks."""
    recorder = ConsentRecorder(case_id, description, expected_successful_calls)
    session = WorkflowSession(
        recorder,
        flags=flags,
        checkpointer=checkpointer,
        thread_id=session_id,
        probe=probe,
    )
    payload = session.start(plan)
    seen_interrupts: List[Dict[str, Any]] = []
    action_index = 0
    while payload is not None:
        if action_index >= len(user_actions):
            raise RuntimeError(
                "case %r: interrupt %d has no simulated user action" % (case_id, action_index)
            )
        seen_interrupts.append(payload)
        action = user_actions[action_index]
        action_index += 1
        reply = trusted_user_callback(recorder, payload, action)
        payload = session.resume(reply)
    if action_index != len(user_actions):
        raise RuntimeError(
            "case %r: %d simulated user action(s) were not used"
            % (case_id, len(user_actions) - action_index)
        )
    return RunResult(
        recorder=recorder,
        session=session,
        sink=copy.deepcopy(session.sink),
        interrupts=tuple(seen_interrupts),
    )
