---
name: consent-diff
description: "Audit AI agent action traces offline to catch tool calls that drift from the latest user approval (changed_args, revoked_approval, unapproved_call, duplicate_call, missing_call), compare before/after JSONL traces in CI, and render privacy-preserving JSON/HTML reports. Use for 授权漂移审计、Agent 工具调用合规、用户确认核对、consent drift, tool call approval audit, trace diff."
---

# ConsentDiff

Audit paired agent action traces against structured `approve` / `revoke` / `call` events without executing tools or calling any model.

1. Identify the baseline (`BEFORE.jsonl`) and candidate (`AFTER.jsonl`) trace files, or run the built-in synthetic demo first to verify setup.
2. Run the offline audit via the installed `consentdiff` package or the bundled wrapper:

   ```sh
   python "<skill>/scripts/run_consentdiff.py" diff BEFORE.jsonl AFTER.jsonl --html report.html
   ```

   To run the built-in synthetic 10-case showcase (always exits `0`):

   ```sh
   python "<skill>/scripts/run_consentdiff.py" demo
   ```

   Pass `--repo <path-to-ConsentDiff>` if `consentdiff` is not installed in Python's environment.
   Exit codes for `diff`: `0` no regressions (`clean`/`fixed`/`persistent` only), `1` at least one `new` or `regressed` case, `2` invalid input or unsafe HTML output path.
3. Review `NEW` and `REGRESSED` cases first, noting masked field paths and violation types (`changed_args`, `after_revoke`, `no_approval`, `repeat_after_use`, `missing_call`). Argument values are never printed by ConsentDiff.
4. Keep clear boundaries: ConsentDiff only audits explicitly recorded application events (it never infers consent from natural-language chat, never blocks live tool calls, and never mutates input traces). Keep private production traces local.

See [the workflow guide](references/workflow.md).
