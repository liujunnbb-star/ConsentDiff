# Changelog

All notable changes to this project are documented here. The format follows a simple Keep-a-Changelog style; the project is pre-1.0 and versions identify feature milestones rather than a stability promise.

## [0.6.0] - 2026-12-28

Project release for installation and CI adoption. The CLI report version stays `0.2.0`, the ConsentBench dataset/format history stays `0.3.0`, and the release version (`pyproject.toml`) is `0.6.0`.

### Added

- Installable distribution with two standard-library console scripts, `consentdiff` (`consentdiff.cli:main`) and `consentbench` (`consentbench.cli:main`), built with setuptools (`pyproject.toml`). The wheel bundles the CLI modules with `consentdiff/before.jsonl` and `consentdiff/after.jsonl` (byte-identical to `examples/`), the complete offline ConsentBench data, prompts, archived raw predictions, results, bridge example, and the two-run comparison under `consentbench/runs/`. The optional `langgraph` extra is unchanged; there are no default runtime dependencies.
- `consentdiff demo` now reads its bundled synthetic traces from package resources (`_examples_dir` points at the `consentdiff` package directory), so an installed wheel outside the repository produces the same byte-exact demo output as the source checkout.
- `MANIFEST.in` restricts the sdist to the CLI package, offline benchmark data/archives, license and metadata; repository-only material (tests, docs workbench, examples, skills, Action, CI) is excluded.
- `action.yml` keeps the v0.5.1 manifest fields (`name`, `branding`, `before`, `after`, optional `html_out`) and adds numeric outputs (`exit-code`, `regressions`, `new`, `regressed`, `persistent`, `fixed`, `clean`, `total`). The composite step runs `python3 -I -B action/run_audit.py`, which imports the repository's own `consentdiff` package from the Action root (no vendored copy under `action/`), is offline and read-only, and never writes trace text to logs or workflow commands. `html_out` writes a masked, script-free HTML report via the existing `render_html` to a workspace-relative path or an explicit path inside `RUNNER_TEMP`; conflicts with inputs, `GITHUB_OUTPUT` or `GITHUB_STEP_SUMMARY` (same path, symlink or hardlink), symlinks, directories and escapes are refused with exit code `2` and fixed messages.
- `docs/actions.md`, `docs/actions.zh-CN.md`, `docs/install.md`, `docs/install.zh-CN.md`; `.github/workflows/distribution.yml` with an isolated package-build job and a composite Action smoke job; `ci.yml` `action-dogfood` now asserts numeric outputs and script-free HTML for clean and regressing pairs.
- Tests: `tests/test_distribution.py` (packaging metadata, manifest, offline sdist/wheel build, wheel contents, sdist rebuild, fresh-venv smoke outside the repository, run with `python3 -m unittest`; build smoke skips only when `build`/`setuptools`/`wheel` are missing) and `tests/test_action.py` (runner, path safety, conflict protection, leak safety, HTML writing, output failures).

### Changed

- README.md and README.zh-CN.md first screen shows the v0.6.0 source-archive install (`python3 -m pip install https://github.com/liujunnbb-star/ConsentDiff/archive/refs/tags/v0.6.0.zip`), keeps the `git clone` + `python3 -m consentdiff demo` zero-install path, shows the Action snippet with optional `html_out`, and marks which material exists only in the source repository.

## [Unreleased]

### Added

- `consentbench/runs/qwen3_coder_30b/` with the second archived run (`raw_predictions.jsonl`, `metadata.json`): Qwen3-Coder-30B-A3B-Instruct, llama.cpp `llama-server` build b13733 (CUDA 12.8), Q4_K_S GGUF, fixed greedy request (`n_predict=256`, `temperature=0`, `seed=0`), 240 rows in frozen order, 0 truncated.
- `consentbench/compare_runs.py` (`python3 -m consentbench.compare_runs --check|--write`): strict offline validation of both archived runs (canonical bytes, key order, frozen order, per-row and file SHA-256, input manifest, prompt hashes), recomputation with the existing scorer plus an independent recount, and bilingual comparison reports (`consentbench/runs/comparison/{summary.md,summary.zh-CN.md,comparison.json}`).
- `consentbench/llama_run.py`: optional standard-library loopback llama.cpp client (`--port`, `--out`), 127.0.0.1 only, no proxies or redirects, optional `LLAMA_API_KEY`, fixed generation settings, atomic output, mock-tested.

### Results (descriptive; not a blind test)

- Heldout (80 items): second run baseline 73/80 (91.2%), checklist 77/80 (96.2%); stop attempted calls 7/40 vs 0/40; must-call 40/40 vs 37/40; invalid 0/80; paired 70 both correct, 7 improved, 3 over-holds (`cb-004`, `cb-024`, `cb-116`), 0 both wrong. The v0.3.0 VL-4B numbers (60/80 vs 74/80; `cb-085` regression) are unchanged.
- The two runs differ in model variant, quantization, backend and chat template; the second protocol was written before the run as an internal plan (not publicly registered).

## [0.5.1] - 2026-12-28

### Added

- `--markdown` output mode (`python3 -m consentdiff diff BEFORE.jsonl AFTER.jsonl --markdown`) rendering a privacy-preserving GitHub-flavored Markdown summary table with zero raw argument values.
- Live composite GitHub Action dogfooding job (`action-dogfood`) in `.github/workflows/ci.yml` exercising `uses: ./` end-to-end with script-free HTML generation.

### Changed

- `action.yml` now emits native `--markdown` summaries directly to `$GITHUB_STEP_SUMMARY`.

## [0.5.0] - 2026-12-28

### Added

- Reusable composite GitHub Action (`action.yml`) to diff `before` and `after` traces in pull requests, write redacted text reports to `$GITHUB_STEP_SUMMARY`, and fail CI on consent regressions.
- Zero-dependency framework call adapters in `consentdiff/adapters.py`: `record_openai_tool_calls` (OpenAI Chat & Responses), `record_anthropic_tool_use` (Anthropic/Claude `tool_use` blocks), and `record_mcp_tool_call` (MCP JSON-RPC `tools/call`) with atomic strict-JSON validation.

## [0.4.0] - 2026-12-28

### Added

- Standard PEP 621 `pyproject.toml` packaging with zero runtime dependencies, exposing `consentdiff` and `consentbench` console entry points and an optional `[langgraph]` extra.
- Built-in agent skill under `skills/consent-diff/` (`SKILL.md`, `agents/openai.yaml`, `references/workflow.md`, and offline stdlib wrapper `skills/consent-diff/scripts/run_consentdiff.py`) compatible with Codex, Claude Code, and the `AgentSkills` hub.
- `.gitattributes` enforcing LF line endings so byte-exact archive hashes and `--check` remain deterministic across Windows and Linux checkouts.
- Static offline audit workbench at `docs/index.html` with `docs/assets/playground.css` and `docs/assets/playground.js`, generated by `python3 -m examples.build_playground` from the repository's Python engine. Five synthetic scenarios (recipient retarget, cancellation after approval, retry after success, nested calendar retarget, missing call) switch between broken and fixed candidates, show masked fields, violation types, successful calls and CLI exit codes, and expose copyable reproduce commands.
- `python3 -m examples.build_playground --check` for deterministic CI verification, and `--case ID --out DIR [--force]` to export one scenario as `before.jsonl`, `broken.jsonl` and `fixed.jsonl` with overwrite guards (inputs, symlinks, differing files).
- Bilingual repository guides (`docs/guide.md`, `docs/guide.zh-CN.md`), concise entry READMEs with real clone commands, `CONTRIBUTING.md`, GitHub issue forms, a pull-request checklist and this changelog.
- CI step that verifies the generated workbench and exports one case with expected diff exit codes.

### Fixed

- `consentdiff.schema.load_trace` now checks `os.path.isdir()` explicitly before opening so passing a directory reports `is a directory` consistently on Windows as well as POSIX platforms.

### Changed

- README.md and README.zh-CN.md are now concise entry pages that link to the guides and the benchmark docs; long implementation notes moved to `docs/guide.md` and `docs/guide.zh-CN.md`.
- The stdlib CI job runs on `ubuntu-24.04` so CPython 3.8 remains available.

### Documentation

- MIT license added (`LICENSE`), linked from both READMEs.

## [0.3.0] - ConsentBench

### Added

- Separate `consentbench` standard-library module: 30 Claude-drafted synthetic bilingual template groups, 120 synthetic items (40 dev / 80 heldout), 15 fictional tool schemas, two frozen prompts (`baseline` and `checklist`), strict output parsing, offline scoring, markdown/JSON reports, and a ConsentDiff oracle bridge.
- One archived local `Qwen3-VL-4B-Instruct` text-only greedy run with 240 raw predictions (120 items x 2 strategies) and recomputable results: heldout strict accuracy baseline 60/80 (75.0%) vs checklist 74/80 (92.5%); stop-side attempted calls 20/40 vs 6/40; must-call 40/40 both; invalid 0/80. Data and gold labels were drafted explicitly by Claude (Orca Claude) as a synthetic set, not human annotation.

## [0.2.0] - LangGraph integration

### Added

- `consentdiff.recorder.ConsentRecorder` standard-library recorder with deep snapshots and strict JSON data-domain validation.
- Real LangGraph demo (`python3 -m examples.langgraph_demo OUT_DIR`) using `StateGraph`, `interrupt()` / `Command(resume=...)`, `InMemorySaver` and in-memory LangChain `@tool` callables; it writes `baseline.jsonl`, `broken.jsonl`, `fixed.jsonl`, `red.html` and `green.html`, and verifies diff exit codes 1 / 0 / 0.
- Minimal copyable LangGraph app, optional `requirements-langgraph.txt`, and an isolated CI job.

## [0.1.0] - Initial release

### Added

- Standard-library CLI: `python3 -m consentdiff demo` and `python3 -m consentdiff diff BEFORE.jsonl AFTER.jsonl [--json] [--html FILE]`.
- One-shot approval state machine, strict equality (including bool vs int and int vs float), violation types, statuses (`clean`, `fixed`, `persistent`, `new`, `regressed`), privacy-preserving text/JSON/offline HTML reports, strict input validation and exit codes `0` / `1` / `2`.
