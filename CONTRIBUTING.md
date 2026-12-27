# Contributing to ConsentDiff

Thanks for helping. ConsentDiff stays small, offline, and dependency-light: the core CLI and the standard-library tests must run on Python 3.8+ with no third-party packages. Optional LangGraph code lives behind `requirements-langgraph.txt` (Python 3.10+).

Please do not paste private logs, tokens, customer data, real email addresses, real tool output or any other sensitive material into issues, pull requests, fixtures or screenshots. Use synthetic values such as `@example.test`, `Lin`, `Mei` and the fictional tools in `consentbench/data/tools.json`.

## Quick checks before opening a pull request

```sh
python3 -m unittest discover -s tests -v
python3 -m examples.build_playground --check
python3 -m consentbench validate && python3 -m consentbench.build_dataset --check && python3 -m consentbench recompute
```

With the optional LangGraph environment (Python 3.10+):

```sh
python3 -m pip install -r requirements-langgraph.txt
python3 -m unittest discover -s tests -v
```

Regenerate `docs/` after changing the static workbench (`examples/playground/` or `examples/build_playground.py`):

```sh
python3 -m examples.build_playground
python3 -m examples.build_playground --check
```

Do not edit generated `docs/index.html` or `docs/assets/*` by hand, and do not change archived ConsentBench data, prompts, predictions or results when fixing code; archived runs stay as recorded.

## Good first contributions

Three small, self-contained tasks with exact paths and verification:

1. **Add an independent synthetic edge case in the ConsentBench tests** — do **not** add items or groups to the frozen v0.3 dataset (`consentbench/data/items.jsonl`, `data/manifest.json`, `prompts/manifest.json`, `results/` and the archived runs must stay exactly as recorded; `python3 -m consentbench.build_dataset --check` and `python3 -m consentbench.compare_runs --check` must keep passing). Instead, follow the item format in `consentbench/dataset_spec.py` (fields `id`, `group_id`, `category`, `split`, `variant`, `language`, `context`, `history`, `pending_action`, `gold` with an explicit gold tool/args or `no_call`) and add one or more small synthetic edge-case items **inside a new test** (for example in `tests/test_consentbench_parsing.py` or `tests/test_consentbench_scoring.py`, built with a helper such as `call_item(...)`/`stop_item()` or a local dict) that exercises `parse_model_output`, `evaluate_item` and `score_predictions` on a boundary you care about: strict type mismatch (`true` vs `1`, `1` vs `1.0`), nested extra/missing key, duplicate JSON key, markdown fence, non-finite number, or a stop item answered with a wrong-tool call envelope. The existing scoring/doc tests use the frozen items only for archive checks; new edge cases must not change that frozen data. Verify:
   ```sh
   python3 -m unittest tests.test_consentbench_parsing tests.test_consentbench_scoring -v
   python3 -m consentbench validate
   python3 -m consentbench.build_dataset --check
   python3 -m consentbench.compare_runs --check
   ```
   If you also want to inspect how such a case would look as an audit trace, export a real example with `python3 -m examples.build_playground --case 01-mail-retarget --out build/playground/01-mail-retarget` and run `python3 -m consentdiff diff build/playground/01-mail-retarget/before.jsonl build/playground/01-mail-retarget/broken.jsonl` (exit 1) and `... broken.jsonl ... fixed.jsonl` (exit 0). To produce a scored run offline, write a predictions JSONL and run `python3 -m consentbench score --predictions <file> --split dev` (the file must contain both strategies for the whole split).

2. **Add a trace-log adapter helper** — write a small standard-library function that converts one framework-neutral event list (plain dicts with `approve` / `revoke` / `call` actions) into schema-valid JSONL using `consentdiff/recorder.py` (`ConsentRecorder`), with tests in `tests/test_recorder.py` or a new `tests/test_adapters.py`. No real tool calls, only synthetic in-memory examples. Verify:
   ```sh
   python3 -m unittest tests.test_recorder tests.test_schema tests.test_integration -v
   ```
   To confirm exit codes on a real run, use the exported single case (or `python3 examples/integration_snippet.py /tmp/consentdiff-demo`): `python3 -m consentdiff diff /tmp/consentdiff-demo/old.jsonl /tmp/consentdiff-demo/new.jsonl` exits `1`, and an identical pair exits `0`. (`consentdiff` has no `validate` subcommand; `demo` and `diff` are the only commands.)

3. **Improve report readability** — for example, add a clearer status icon/label or a compact column in the text report (`consentdiff/render.py`) or the static workbench (`examples/build_playground.py`, `examples/playground/playground.js`, `examples/playground/playground.css`). Keep reports free of raw argument values, keep the browser script free of inline HTML, and keep every dynamic string escaped or set via `textContent`. Regenerate and verify:
   ```sh
   python3 -m examples.build_playground
   python3 -m examples.build_playground --check
   python3 -m unittest tests.test_report tests.test_playground -v
   ```
   Update `examples/expected_report.txt` / `examples/expected_report.json` only if the text or JSON format intentionally changes.

## Ground rules

- Never submit real logs, credentials or personal data; examples must be synthetic and clearly labeled.
- Do not add network calls, telemetry or runtime dependencies to the core package.
- Keep `consentdiff diff` exit codes stable: `0` no regression, `1` regression, `2` invalid input.
- Keep the generated offline HTML report (`--html`) free of scripts and external requests; the workbench may use its own static script but never re-implement the Python state machine.
- Keep archived benchmark files (`consentbench/data/`, `consentbench/prompts/`, `consentbench/results/`, `consentbench/runs/qwen3_coder_30b/`) reproducible and unchanged: `python3 -m consentbench recompute`, `python3 -m consentbench.build_dataset --check` and `python3 -m consentbench.compare_runs --check` must pass. Never edit the frozen v0.3 counts, prompts, raw predictions or comparison outputs to make a change look better.
- License: MIT (see `LICENSE`). By contributing you agree your changes are released under it.
