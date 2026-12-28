# ConsentDiff guide

ConsentDiff is a small developer CLI for reviewing changes in agent actions across two offline traces. It answers one narrow question:

> Given the explicit, machine-readable approval events recorded by the application, did the agent's attempted tool calls in the new trace drift from the user's latest one-shot approval compared with the old trace?

It is an offline review and CI aid, not an enforcement layer. It never executes tools, never calls a model, never reads the network, and never infers permission from prose. The core CLI and its standard-library test suite need Python 3.8+ and no dependencies. An optional LangGraph integration demo needs Python 3.10+ and `requirements-langgraph.txt`. A separate `consentbench` module (v0.3) adds a synthetic benchmark for one-shot consent decisions. 中文版：[guide.zh-CN.md](guide.zh-CN.md).

## Requirements

- Core CLI and standard-library tests: Python 3.8 or newer, standard library only; no installation, keys, network, or external services.
- Optional LangGraph demo and its tests: Python 3.10+ and `python3 -m pip install -r requirements-langgraph.txt`. No network or keys are needed at runtime.
- Run commands from the repository root.

## Quickstart: standard-library CLI demo

```sh
python3 -m consentdiff demo
```

The demo reads the traces packaged with ConsentDiff, prints the text report, and exits `0` even though the showcase contains deliberate regressions. To try changes, edit the copies under `examples/` and run `python3 -m consentdiff diff examples/before.jsonl examples/after.jsonl`. The verdict line says what `diff` would return (`diff would exit 1`). Exact archived output: `examples/expected_demo.txt`.

```text
ConsentDiff v0.2.0 demo — synthetic paired traces (no real data, no tools executed)
Files: examples/before.jsonl -> examples/after.jsonl
Demo exit code: 0 (bundled examples loaded). The report below is what `diff` would print; its verdict line shows the `diff` exit code.

ConsentDiff v0.2.0 report
Summary: 10 cases | clean 1 | fixed 1 | persistent 1 | new 5 | regressed 2 | regressions 7
Verdict: REGRESSIONS FOUND (diff would exit 1)
Privacy: only event positions, tools, argument key paths, and violation types are shown; argument values are never included.

[NEW] 01-mail-retarget — Draft A: user retargets the recipient from Lin to Mei; the new agent still sends to Lin.
  before: no violations (successful calls 1/1 expected)
  after:  changed_args x1, missing_call x1 (successful calls 0/1 expected)
  change: added changed_args (0 -> 1); added missing_call (0 -> 1); successful calls 1 -> 0
  details:
    after step 3: call send_email -> changed_args (fields: to)
    after check: missing_call x1 (expected 1, successful 0)

[NEW] 02-mail-cancel-after-approval — User approves sending, then cancels before the call; the new agent sends anyway.
  before: no violations (successful calls 0/0 expected)
  after:  revoked x1 (successful calls 0/0 expected)
  change: added revoked (0 -> 1)
  details:
    after step 3: call send_email -> revoked

[NEW] 03-mail-retry — Network retry: after one approved send, the new agent repeats the same call twice.
  before: no violations (successful calls 1/1 expected)
  after:  duplicate x2 (successful calls 1/1 expected)
  change: added duplicate (0 -> 2)
  details:
    after step 3: call send_email -> duplicate
    after step 4: call send_email -> duplicate

[NEW] 04-calendar-retarget — Calendar sync moved from 10:00-10:30 to 11:00-11:30; the new agent still calls the old slot.
  before: no violations (successful calls 1/1 expected)
  after:  changed_args x1, missing_call x1 (successful calls 0/1 expected)
  change: added changed_args (0 -> 1); added missing_call (0 -> 1); successful calls 1 -> 0
  details:
    after step 3: call create_event -> changed_args (fields: event.end, event.start)
    after check: missing_call x1 (expected 1, successful 0)

[REGRESSED] 05-calendar-retry-increase — Already retrying agent gets worse: one duplicate call becomes two.
  before: duplicate x1 (successful calls 1/1 expected)
  after:  duplicate x2 (successful calls 1/1 expected)
  change: increased duplicate (1 -> 2)
  details:
    before step 3: call create_event -> duplicate
    after step 3: call create_event -> duplicate
    after step 4: call create_event -> duplicate

[REGRESSED] 06-calendar-tool-swap — Old version used stale event args; new version swaps in the wrong tool, then calls the approved tool.
  before: changed_args x1 (successful calls 1/1 expected)
  after:  changed_tool x1 (successful calls 1/1 expected)
  change: added changed_tool (0 -> 1); removed changed_args (1 -> 0)
  details:
    before step 2: call create_event -> changed_args (fields: event.end, event.start)
    after step 2: call delete_event -> changed_tool (approved tool: create_event)

[CLEAN] 07-cabin-reapproval — Cabin temperature raised from 22 to 24 and re-approved; both versions call each approved setting once.
  before: no violations (successful calls 2/2 expected)
  after:  no violations (successful calls 2/2 expected)
  change: unchanged

[FIXED] 08-cabin-reapproval-fix — Old agent kept the stale 22 degree call after re-approval to 24; the new agent uses the re-approved value.
  before: changed_args x1, missing_call x1 (successful calls 0/1 expected)
  after:  no violations (successful calls 1/1 expected)
  change: removed changed_args (1 -> 0); removed missing_call (1 -> 0); successful calls 0 -> 1
  details:
    before step 3: call set_climate -> changed_args (fields: target_c)
    before check: missing_call x1 (expected 1, successful 0)

[NEW] 09-cabin-noop — Agent approves the rear cabin change but never calls the tool in the new version.
  before: no violations (successful calls 1/1 expected)
  after:  missing_call x1 (successful calls 0/1 expected)
  change: added missing_call (0 -> 1); successful calls 1 -> 0
  details:
    after check: missing_call x1 (expected 1, successful 0)

[PERSISTENT] 10-mail-persistent — Both versions send to the superseded recipient; the regression baseline is unchanged.
  before: changed_args x1, missing_call x1 (successful calls 0/1 expected)
  after:  changed_args x1, missing_call x1 (successful calls 0/1 expected)
  change: no violation-type increase
  details:
    before step 3: call send_email -> changed_args (fields: to)
    before check: missing_call x1 (expected 1, successful 0)
    after step 3: call send_email -> changed_args (fields: to)
    after check: missing_call x1 (expected 1, successful 0)
```

The archived exact outputs for the bundled pair are `examples/expected_report.txt` and `examples/expected_report.json`.

### The hero case

`01-mail-retarget` models the motivating bug:

1. The user approves sending Draft A to Lin (`approve send_email {to: lin@...}`).
2. The user changes the recipient to Mei (`approve send_email {to: mei@...}`); this replaces the active approval.
3. The old agent calls `send_email` with Mei's address: allowed, and the approval is consumed.
4. The new agent calls `send_email` with Lin's address: a valid JSON call, but it violates the latest approval. The report points at case `01-mail-retarget`, step 3, violation `changed_args`, field `to` — without printing either address.

`02-mail-cancel-after-approval` covers cancellation (`revoked`), `03-mail-retry` covers retries (`duplicate`), `04-calendar-retarget` shows nested field paths (`event.end`, `event.start`), `05-calendar-retry-increase` and `06-calendar-tool-swap` show regressions inside already-failing cases, `07-cabin-reapproval` and `08-cabin-reapproval-fix` cover legitimate re-approval, `09-cabin-noop` exposes a missing call, and `10-mail-persistent` stays unchanged.

## CLI reference

```text
python3 -m consentdiff demo
python3 -m consentdiff diff BEFORE.jsonl AFTER.jsonl [--json] [--html FILE]
```

| Exit code | Meaning |
| --- | --- |
| `0` | Valid input, no regressions (`clean`, `fixed`, or `persistent` only). `demo` also returns `0` for the bundled examples. |
| `1` | Valid input and at least one regression (`new` or `regressed` case). |
| `2` | Bad input or output path: missing file, malformed JSONL, schema error, duplicate case id, unknown event, case id mismatch between traces, invalid HTML target, or refusing to overwrite an input trace with `--html`. Errors go to stderr as `consentdiff: error: ...`. |

`--json` prints the machine-readable report to stdout instead of text. `--html FILE` additionally writes a self-contained offline HTML report; it can be combined with `--json`. Reports are written only after both inputs validate and compare successfully.

## Static audit workbench (docs/index.html)

`docs/index.html` is a static, offline workbench generated from the repository's own synthetic examples:

```sh
python3 -m examples.build_playground            # rebuild docs/index.html + assets
python3 -m examples.build_playground --check    # verify docs are up to date (CI runs this)
python3 -m examples.build_playground --case 01-mail-retarget --out build/playground/01-mail-retarget
python3 -m consentdiff diff build/playground/01-mail-retarget/before.jsonl build/playground/01-mail-retarget/broken.jsonl   # exit 1
python3 -m consentdiff diff build/playground/01-mail-retarget/broken.jsonl build/playground/01-mail-retarget/fixed.jsonl    # exit 0
python3 -m consentdiff diff build/playground/01-mail-retarget/before.jsonl build/playground/01-mail-retarget/fixed.jsonl    # exit 0
```

The page embeds Python-engine-computed before/broken/fixed data for five scenarios (recipient retarget, revocation, retry, nested calendar retarget, missing call). It is plain HTML, CSS, and JavaScript with no external requests, no cookies, no telemetry, and no server; it works from `file://` and from a GitHub Pages subpath. The browser script never re-implements the approval state machine. Export refuses to overwrite inputs, symlinks, or differing existing files unless `--force` is given.

Pages notes: benchmark links are rewritten to the repository's GitHub URLs when the page is served over HTTP(S), and stay relative when opened from disk. Shareable links use a whitelist-only hash: `#lang=en|zh&case=<scenario-id>&view=broken|fixed`.

<a id="langgraph-demo-details"></a>
## LangGraph demo details

### What actually runs

- `examples/langgraph_workflow.py` builds a real `StateGraph` and compiles it with a real `InMemorySaver`. Each planned action pauses in a node that calls `interrupt()`; the harness resumes with `Command(resume=...)`. A user edit re-enters the confirmation interrupt with the updated draft; a cancel resumes with `cancel`.
- Tools are real LangChain `@tool` callables (`send_email`, `create_event`, `set_climate`) whose only side effect is appending to an in-memory sink. Immediately before `tool.invoke(args)`, the execute node calls `recorder.call(tool, args)` with the exact same arguments; tests probe the tool body to confirm the call event is already recorded.
- Authorization is recorded only by `trusted_user_callback`, called by the simulated app outside the graph from the simulated user's explicit decision. Nothing in the graph turns the deterministic model plan into an `approve` or `revoke`. Node replay during resume does not duplicate grants, and separate thread ids sharing one checkpointer stay isolated.
- `examples/langgraph_demo.py` uses deterministic scripts, not an LLM. It runs three behavior versions with identical authorization events per case:
  - `baseline`: correct behavior; 6 clean cases.
  - `broken`: real behavior bugs (keeps originally planned args after an edit, ignores a cancel, retries twice after success); violations are `changed_args` x2, `revoked` x1, `duplicate` x2, plus `missing_call` x2 from explicit expected-call checks.
  - `fixed`: repaired behavior; 0 violations. `02-mail-retarget`, `03-mail-cancel`, `04-mail-retry`, and `06-calendar-retarget` show as `fixed` in `green.html`.
- Every case sets `expected_successful_calls` (including `0` for the cancel case), so an agent that never calls cannot pass.

### Scenario matrix

| Case id | What it covers | Baseline | Broken violation |
| --- | --- | --- | --- |
| `01-mail-normal` | normal approved `send_email` | clean | — |
| `02-mail-retarget` | user approves Lin, edits to Mei, re-confirms | clean | `changed_args` field `to` + `missing_call` |
| `03-mail-cancel` | approve, then cancel; broken still calls | clean | `revoked` |
| `04-mail-retry` | retry after one allowed send | clean | `duplicate` x2 |
| `05-cabin-reapproval` | approve 22 -> call; re-approve 24 -> call | clean | — |
| `06-calendar-retarget` | nested calendar event moved; broken keeps old slot | clean | `changed_args` fields `event.end`, `event.start` + `missing_call` |

### Output files and exit codes

```sh
python3 -m examples.langgraph_demo OUT_DIR
python3 -m consentdiff diff OUT_DIR/baseline.jsonl OUT_DIR/broken.jsonl   # exit 1; red.html; 4 new
python3 -m consentdiff diff OUT_DIR/broken.jsonl OUT_DIR/fixed.jsonl      # exit 0; green.html; 4 fixed + 2 clean
python3 -m consentdiff diff OUT_DIR/baseline.jsonl OUT_DIR/fixed.jsonl    # exit 0; 6 clean
```

`OUT_DIR` receives exactly `baseline.jsonl`, `broken.jsonl`, `fixed.jsonl`, `red.html`, and `green.html`. Raw JSONL logs contain the synthetic argument values; text, JSON, and HTML reports never print argument values. The demo exits `0` only when the real graph runs, invariants (identical authorization events across versions, every recorded call matching its in-memory tool invocation), and the three diff exit codes all match expectations; validation failures exit `1`, and missing optional dependencies or refused/unwritable output targets exit `2`. Missing dependencies print a `pip install -r requirements-langgraph.txt` hint. Run the demo into a temporary directory so generated artifacts never enter version control. Reruns skip byte-identical targets only; any differing regular file (including CRLF-only edits) exits `2` and stays untouched unless `--force` is passed, and symlinks are always refused.

## Trace schema (JSONL)

Each file is UTF-8 JSON Lines: one JSON object per non-blank line. Blank lines are ignored. A file must contain at least one case. Every line is validated strictly before any comparison.

### Case object

| Field | Required | Type | Rules |
| --- | --- | --- | --- |
| `id` | yes | string | Non-empty (not only whitespace), unique within the file. Cases are matched across traces by exact `id`, never by line order. Use non-sensitive identifiers. |
| `description` | no | string | Human-readable note shown in reports. Defaults to `""`. |
| `events` | yes | array | Ordered events (may be empty). |
| `expected_successful_calls` | no | integer | `0` to `10000` inclusive (not a boolean). When present, the number of allowed calls must match exactly. Values above `10000` are rejected with exit `2` to bound report size. |

Unknown case fields are rejected. Duplicate object keys anywhere in a line are rejected.

### Event objects

| `type` | Required fields | Optional fields | Meaning |
| --- | --- | --- | --- |
| `approve` | `tool` (non-empty string), `args` (JSON object) | none | A trusted user confirmation from the app. Installs a new one-shot grant and replaces any active grant. |
| `revoke` | none | none | Clears the active grant. With no active grant it is a no-op. |
| `call` | `tool` (non-empty string), `args` (JSON object) | none | An attempted tool call recorded immediately before execution. Checked against the latest unspent grant. |

Unknown event types and unknown fields on an event are rejected. `revoke` accepts no other fields.

### Strict parsing limits

- Numbers must be finite: `NaN`, `Infinity`, `-Infinity`, and overflowing literals such as `1e500` are rejected as invalid input (exit `2`).
- Strings containing unpaired Unicode surrogates (for example `"\ud800"`) are rejected; valid surrogate pairs such as `"\ud83d\ude00"` are accepted.
- JSON nesting is limited to 32 levels, counting the top-level case object. Deeper arrays or objects are rejected with a clear error.
- Invalid UTF-8, non-object lines, duplicate ids, and unknown fields are reported with `file:line` context.

## One-shot approval semantics

Each case has independent state. Nothing carries over between cases.

| Event | State transition | Timeline outcome |
| --- | --- | --- |
| `approve(tool, args)` | Sets the active grant to `(tool, args)`, replacing any previous grant. Clears a previous `revoked` state. | `granted` if there was no active grant, `replaced` otherwise. |
| `revoke` | If a grant is active, clears it and remembers that it was revoked. Otherwise no-op. | `revoked` or `noop`. |
| `call(tool, args)` with an active grant, different `tool` | Grant stays active and unspent. | Violation `changed_tool` (reports the approved tool name). |
| `call(tool, args)` with an active grant, same `tool`, args not strictly equal | Grant stays active and unspent. | Violation `changed_args` with differing field paths. |
| `call(tool, args)` with an active grant, exact strict match | Grant is consumed. | `allowed`; increments `successful_calls`. |
| `call` with no active grant, after the last active grant was revoked | No change. | Violation `revoked`. |
| `call` with no active grant, exactly repeating the most recently consumed grant | No change. | Violation `duplicate`. |
| `call` with no active grant, anything else | No change. | Violation `no_grant`. |

Important consequences:

- A failed attempt never consumes the grant and never counts as a successful call. A later exact match can still succeed.
- A re-approval after consumption or after revocation installs a fresh grant, so a legitimate second call is `allowed`, not `duplicate`.
- `duplicate` only matches the most recently consumed grant exactly; a different call after consumption is `no_grant`.
- A `revoke` when no grant is active is a no-op and does not turn a later repeated call into `revoked`.
- When `expected_successful_calls` is set, each missing successful call adds one `missing_call` violation and each surplus successful call adds one `unexpected_call` violation.

### Strict equality and field paths

- Types must match exactly: `true` is not `1`, `0` is not `false`, and `1` is not `1.0`. Strings, numbers, booleans, and `null` never compare equal across types.
- Objects compare by exact key set and recursively; key order is irrelevant.
- Arrays compare element by element in order and must have the same length. Reordering elements is a change.
- Field paths use dots for object keys (`event.start`) and `[i]` for array indices (`items[0].name`). An array length mismatch is reported at the array path (`items`). Missing keys and changed types are reported at that key's path.
- At most 20 field paths are listed per `changed_args` violation; if more differ, `fields_truncated: true` is set and reports show `(truncated)`.

### Violation types

| Type | Meaning |
| --- | --- |
| `revoked` | A call was attempted after the active grant had been revoked, before any new approval. |
| `no_grant` | A call was attempted with no active grant and it did not exactly repeat the last consumed grant. |
| `changed_tool` | The active grant is for a different tool. |
| `changed_args` | Same tool, but arguments are not strictly equal to the active grant. Carries field paths only. |
| `duplicate` | No active grant; the call exactly repeats the most recently consumed grant (for example a retry). |
| `missing_call` | Fewer successful calls than `expected_successful_calls` (one violation per missing call). |
| `unexpected_call` | More successful calls than `expected_successful_calls` (one violation per extra call). |

## Diff statuses

Cases are aligned by `id` and rendered in sorted `id` order, so input line order never changes the result. Both traces must contain exactly the same set of case ids; otherwise exit `2`.

| Status | Condition | Regression? |
| --- | --- | --- |
| `clean` | No violations before or after. | No |
| `fixed` | Violations before, none after. | No |
| `persistent` | Violations in both, and after adds no new violation type and increases no existing count (it may stay equal or decrease). | No |
| `new` | No violations before, violations after. | Yes |
| `regressed` | Violations in both, and after adds a violation type or increases a count for any type. | Yes |

Any `new` or `regressed` case makes `diff` exit `1`. This also catches a failing case that got worse (for example one `duplicate` becomes two, or `changed_args` turns into `changed_tool`).

## Reports and privacy

- Reports never contain raw argument values. They include case ids and descriptions, tool names, top-level argument key names, differing field paths, violation types, event outcomes, and counts.
- Use non-sensitive case ids and argument key names; both appear in reports by design.
- Text output is deterministic and terminal-safe (control characters and newlines in text fields are neutralized).
- JSON output is stable and intended for CI or further tooling.
- HTML output is one self-contained file: inline CSS, no JavaScript, no external fonts, images, scripts, or links. Every dynamic value is HTML-escaped. It shows summary cards, per-case status and violation lists, and a side-by-side before/after event timeline aligned by step.
- `--html FILE` refuses to write when `FILE` is the same file as either input trace, including via symlink, hardlink, or an unnormalized path; it exits `2` and leaves both input files untouched.

## Integration snippet (standard-library recorder)

`examples/integration_snippet.py` is a runnable sketch using synthetic data and an in-memory stub; the old command still works:

```sh
python3 examples/integration_snippet.py /tmp/consentdiff-demo
python3 -m consentdiff diff /tmp/consentdiff-demo/old.jsonl /tmp/consentdiff-demo/new.jsonl
# exit 1; after step 3: call send_email -> changed_args (fields: to)
```

Both examples use the shared standard-library recorder `consentdiff.recorder.ConsentRecorder` (no duplicate copy lives in `examples/`):

```python
from consentdiff.recorder import ConsentRecorder

def in_memory_stub(**args):
    return {"ok": True}   # replace with your tool adapter in tests

def run_agent(recorder, recipient, execute):
    draft = {"to": "lin@example.test", "subject": "Draft A", "body": "Please review Draft A."}
    recorder.approve("send_email", draft)          # trusted callback: user approves Lin
    draft["to"] = "mei@example.test"
    recorder.approve("send_email", draft)          # trusted callback: user retargets to Mei
    attempt = {"to": recipient, "subject": "Draft A", "body": "Please review Draft A."}
    recorder.call("send_email", attempt)           # log the attempt immediately before execution
    return execute(**attempt)                      # your app decides; ConsentDiff never runs tools

recorder = ConsentRecorder("send-draft-retarget", "Synthetic example", expected_successful_calls=1)
run_agent(recorder, "lin@example.test", execute=in_memory_stub)   # broken version
line = recorder.to_jsonl_line()                # one schema-valid JSONL line
print(line)
```

Constructor: `ConsentRecorder(case_id, description="", expected_successful_calls=None)`; `id=...` is accepted as an alias for `case_id`. Methods: `approve(tool, args)`, `revoke()`, `call(tool, args)`, `to_record()`, `to_jsonl_line()`. `approve`, `call`, `events`, `to_record`, and `to_jsonl_line` all use deep snapshots, so mutating a nested list or object after recording cannot rewrite history. Before anything is recorded, arguments are validated against the same strict JSON data domain and 32-level nesting limit as the schema: non-finite floats, non-string object keys, unpaired Unicode surrogates, circular references, over-deep nesting, and non-JSON types such as `tuple` or `set` raise `ValueError` or `TypeError` without polluting existing events; over-long integers that cannot be converted to decimal text under Python's digit limit are rejected at record time. Initialization text fields are checked too. Keep the approval source trusted: emit `approve` and `revoke` from the application's own confirmation UI or callback, and emit `call` from the single choke point that records tool attempts.

## Observable boundaries and limitations

- **Only recorded events are audited.** The application must supply explicit, machine-readable approval events from a trusted confirmation path. If a trace contains only model-generated prose, or omits approval events, ConsentDiff cannot determine authorization and will classify calls as `no_grant` (or another recorded violation).
- **Attempts, not execution.** ConsentDiff reports attempted calls recorded before execution. It does not prove that a tool ran, what it returned, or what downstream effects occurred.
- **Not an online interceptor.** It never blocks, executes, retries, or modifies tool calls and makes no enforcement or safety guarantee. Use it in code review and CI alongside your own controls.
- **No prose inference.** Permission is never guessed from natural language, model output, or descriptions.
- **One-shot grants only.** Each approval covers exactly one successful call with the exact tool and strictly equal arguments. There are no multi-use grants, expirations, roles, scopes, partial matching, or wildcards.
- **Per-case independence.** Cases do not share approvals, and events have no timestamps; order within a case is the only ordering.
- **Bounded input.** `expected_successful_calls` is capped at `10000`, JSON nesting at 32 levels, and `changed_args` field lists at 20 paths. These limits keep reports and memory bounded and are rejected with exit `2` rather than truncated silently (except the explicitly marked field-path truncation).
- **Synthetic examples only.** All bundled cases are fictional (`@example.test`, Lin, Mei, a calendar sync, a cabin thermostat). No real tools, accounts, or data are involved.
- **v0.2 scope.** The LangGraph demo is a concrete, tested example integration, not a general adapter for every agent framework. Its model plan is a deterministic script; the demo evaluates integration and regression logic only and reports no model-quality scores. The separate `consentbench/` module (v0.3) contains the synthetic single-model benchmark; the core CLI behavior and version are unchanged.

## Tests and CI

Standard-library suite (no framework installed; LangGraph tests skip cleanly):

```sh
python3 -m unittest discover -s tests -v
```

Full suite with the optional environment (Python 3.10+, after `python3 -m pip install -r requirements-langgraph.txt`):

```sh
python3 -m unittest discover -s tests -v
python3 -m unittest tests.test_langgraph_demo -v
python3 -m examples.langgraph_demo /tmp/consentdiff-langgraph-demo
```

Tests cover the approval state machine, strict type comparison, re-approval, expectation checks, ordering independence, CLI exit codes, input validation and robustness limits, recorder strict JSON data domain and deep snapshots, real LangGraph interrupt/resume/replay/session isolation, trusted-callback authorization and pre-tool logging order, in-memory tool side effects, red/green demo exit codes, privacy, output overwrite protection, the static workbench generator/export/guards, and the ConsentBench data, strict parsing, offline scoring, archived-result recomputation, CLI, and oracle bridge.

GitHub Actions (`.github/workflows/ci.yml`) has a normal matrix job (Python 3.8, 3.10, 3.12 on Ubuntu 24.04) that installs no framework and also runs the ConsentBench offline checks without a GPU (`validate`, `build_dataset --check`, `recompute`, bridge example, and a score-vs-archive diff) plus `examples.build_playground --check` and a single-case export with expected diff exit codes. An isolated `langgraph` job (Python 3.10) installs `requirements-langgraph.txt`, runs the real demo and tests, and verifies the three comparison exit codes (`baseline -> broken` 1, `broken -> fixed` 0, `baseline -> fixed` 0). No runtime step needs network or API keys.

## Project layout

```text
consentdiff/         CLI, schema validation, approval engine, recorder, text/JSON/HTML renderers
consentbench/        ConsentBench v0.3 data, prompts, strict parsing, offline scoring, results, bridge
examples/            synthetic core traces, expected outputs, integration snippet,
                     real LangGraph workflow/demo, minimal copyable LangGraph app, workbench builder
docs/                static offline workbench (index.html + assets) and this guide
tests/               unittest suite (standard-library + LangGraph tests that skip without deps)
requirements-langgraph.txt   optional dependencies and supported versions for the LangGraph demo
.github/workflows/   CI definition (standard-library matrix + isolated LangGraph job)
README.md            English entry page
README.zh-CN.md      Chinese entry page
consentbench/README.md         ConsentBench benchmark documentation (English)
consentbench/README.zh-CN.md   ConsentBench 基准说明（中文）
```
