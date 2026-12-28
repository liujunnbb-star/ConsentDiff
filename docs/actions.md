# ConsentDiff GitHub Action

A zero-dependency composite Action that audits two relative JSONL trace paths in your repository with the existing ConsentDiff engine. It is offline and read-only: it never executes, blocks or retries tools, never runs code from the trace files, and never prints trace text (ids, descriptions, tool names, argument keys or values, error messages) to workflow commands or logs.

Pin the tag or a reviewed commit; do not follow a moving branch:

```yaml
name: consent-audit
on: [pull_request]
permissions:
  contents: read
jobs:
  consent:
    runs-on: ubuntu-24.04
    steps:
      - uses: actions/checkout@v4
      - uses: liujunnbb-star/ConsentDiff@v0.6.0
        with:
          before: traces/before.jsonl
          after: traces/after.jsonl
```

Both paths are relative to the repository workspace (`GITHUB_WORKSPACE`, which the Action reads directly; no override is accepted). Paths may contain spaces and Unicode; they must resolve to regular files inside the workspace (absolute paths, `..` escapes, symlinks and directories are rejected with exit code `2`). The optional `html_out` writes a self-contained, script-free, masked HTML report; it must be a workspace-relative path or an explicit path inside `RUNNER_TEMP`, and must not refer to an input trace, `GITHUB_OUTPUT` or `GITHUB_STEP_SUMMARY` (same path, symlink or hardlink). Leave `html_out` empty (the default) to write no HTML.

The parent directory for HTML output must already exist. For example, `html_out: consentdiff-report.html` writes to the workspace root. Choose a dedicated filename because a regular file at the destination will be replaced.

[See the passing packaging and Action checks](https://github.com/liujunnbb-star/ConsentDiff/actions/runs/52195671575) · [Workflow source](https://github.com/liujunnbb-star/ConsentDiff/blob/v0.6.0/.github/workflows/distribution.yml)

## Outcomes

| Exit code | Meaning |
| --- | --- |
| `0` | Valid input, no regressions: `clean`, `fixed` or `persistent` only. `persistent` (still failing, but no new violation type and no count increase) does not fail the job. |
| `1` | Valid input with at least one `new` or `regressed` case. The step fails. |
| `2` | Invalid input or environment: missing/unreadable file, malformed JSONL, schema error, duplicate id, unknown event, case-id mismatch, path outside the workspace, directory or symlink, empty input. The step fails. |

## Outputs and summary

Numeric outputs only: `exit-code`, `regressions` (new + regressed), `new`, `regressed`, `persistent`, `fixed`, `clean`, `total`. They can be used in later steps:

```yaml
      - id: audit
        uses: liujunnbb-star/ConsentDiff@v0.6.0
        with:
          before: traces/before.jsonl
          after: traces/after.jsonl
      - if: always()
        run: echo "regressions=${{ steps.audit.outputs.regressions }} total=${{ steps.audit.outputs.total }}"
```

The step also appends a fixed Markdown table of those counts to `GITHUB_STEP_SUMMARY` (optional; leave the variable unset to disable). If `html_out` was written, the summary adds one fixed sentence that an HTML report was written to the `html_out` path (the path itself is never echoed). The one-line log prints fixed text and numbers only, for example `ConsentDiff: exit=1 regressions=7 new=5 regressed=2 persistent=1 fixed=1 clean=1 total=10`. On invalid input the Action writes `exit-code=2` and a fixed message such as `consentdiff-action: error: invalid trace input: ...`; it never echoes ids, tool names, field names or values from the traces — run `consentdiff diff` locally for the detailed masked report. If an output file cannot be written (`GITHUB_OUTPUT`, `GITHUB_STEP_SUMMARY` or the HTML report), the Action exits `2` with a fixed message and no traceback.

To keep a red result visible without failing the workflow, use `continue-on-error: true` and assert the outcome and outputs explicitly (this is how this repository's own smoke test checks the Action):

```yaml
      - id: audit
        uses: liujunnbb-star/ConsentDiff@v0.6.0
        continue-on-error: true
        with:
          before: traces/before.jsonl
          after: traces/after.jsonl
      - run: |
          test "${{ steps.audit.outcome }}" = "failure"
          test "${{ steps.audit.outputs.exit-code }}" = "1"
```

## Permissions and safety

- No secrets, tokens, network access or write permissions are needed; the workflow above declares `contents: read` and the Action itself requests nothing.
- The Action uses the Python 3 already on the Linux runner (`python3 -I -B`) and imports the repository's own `consentdiff` package (stdlib `engine`, `schema`, `render`) from the Action root; no second copy of the package is maintained under `action/`, and a same-named package in the checked-out workspace cannot shadow it.
- Inputs are passed through environment variables, never interpolated into shell commands. No input file is executed.
- Reports are masked by design: only case ids, tool names, argument key names, field paths, violation types and counts are computed; the Action writes no trace-derived text to logs. Run `consentdiff diff` locally for the full masked report.

## Troubleshooting

- `GITHUB_WORKSPACE is not set to an existing directory`: run the Action inside a job after `actions/checkout`.
- `cd_before file was not found`: the path is relative to the repository root; check spelling and that the file was committed or generated in an earlier step.
- `cd_before must be a relative path` / `resolves outside the repository workspace` / `must be a regular file`: provide a plain file inside the checkout, not an absolute path, symlink or directory.
- `invalid trace input`: one of the JSONL files is missing, malformed, fails schema validation, or the two traces do not contain the same case ids (the message is intentionally fixed and contains no trace text). Run `python3 -m consentdiff diff before.jsonl after.jsonl` locally to see the detailed `file:line` report.
- `refusing to run: ... conflicts with ...`: `html_out`, `GITHUB_OUTPUT` or `GITHUB_STEP_SUMMARY` refers to an input trace or to each other (same path, symlink or hardlink); nothing is written and the Action exits `2`.
- `could not write the GITHUB_OUTPUT file` / `could not write the GITHUB_STEP_SUMMARY file` / `could not write the HTML report`: the target could not be written; the Action exits `2` with this fixed message and no traceback.
- The installed package does not include this Action or the `skills/` directory; use the repository tag directly as shown above. See the [Chinese guide](actions.zh-CN.md).
