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

1. **Add a benchmark scenario group** — edit `consentbench/dataset_spec.py` (add one template group with a unique business context, an English/Chinese call variant and a matching stop variant). If the dataset totals change, update `consentbench/build_dataset.py` expectations and the counts in `consentbench/README.md` / `README.zh-CN.md`, then rebuild and verify:
   ```sh
   python3 -m consentbench.build_dataset
   python3 -m consentbench.build_dataset --check
   python3 -m consentbench validate
   python3 -m unittest tests.test_consentbench_data -v
   ```
   Keep the fixed dev/heldout split intact and do not edit archived model predictions.

2. **Add a trace-log adapter helper** — write a small standard-library function that converts one framework-neutral event list (plain dicts with `approve` / `revoke` / `call` actions) into schema-valid JSONL using `consentdiff/recorder.py` (`ConsentRecorder`), with tests in `tests/test_recorder.py` or a new `tests/test_adapters.py`. No real tool calls, only synthetic in-memory examples. Verify:
   ```sh
   python3 -m unittest tests.test_recorder tests.test_schema -v
   python3 -m consentdiff validate examples/before.jsonl 2>/dev/null || python3 -m consentdiff demo
   ```
   (Use `python3 -m consentdiff diff` on a temporary exported trace to confirm exit codes.)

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
- Keep archived benchmark files (`consentbench/data/`, `consentbench/prompts/`, `consentbench/results/`) reproducible: `python3 -m consentbench recompute` and `python3 -m consentbench.build_dataset --check` must pass.
- License: MIT (see `LICENSE`). By contributing you agree your changes are released under it.
