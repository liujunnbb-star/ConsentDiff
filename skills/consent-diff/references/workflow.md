# ConsentDiff Agent Skill Reference

## Prerequisites

Install ConsentDiff once in your Python 3.8+ environment (zero runtime dependencies):

```sh
pip install git+https://github.com/liujunnbb-star/ConsentDiff.git
```

Or clone the repository locally and pass `--repo /path/to/ConsentDiff` (or set `CONSENTDIFF_REPO`) when invoking `scripts/run_consentdiff.py`.

## Commands

- `demo`: run the bundled 10-case synthetic showcase (`examples/before.jsonl` -> `examples/after.jsonl`). Always exits `0`.
- `diff BEFORE.jsonl AFTER.jsonl [--json] [--html report.html]`: compare two UTF-8 JSONL traces by case ID.

## Exit Codes (`diff`)

| Code | Meaning |
|---|---|
| `0` | Valid input, no regressions (`clean`, `fixed`, or `persistent` only) |
| `1` | Valid input, at least one `new` or `regressed` case |
| `2` | Invalid trace, schema violation, missing file, or refused overwrite |

## Audit Boundaries

- Only explicitly logged `approve` / `revoke` / `call` events are evaluated.
- Approvals must be recorded by trusted application callbacks outside model control.
- Privacy: reports display event positions, tool names, argument key paths, and violation types — never raw argument values.
- ConsentDiff is an offline review and CI tool, not a live runtime blocker.
