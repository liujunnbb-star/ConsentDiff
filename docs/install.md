# ConsentDiff installation

ConsentDiff is an offline, dependency-free CLI for auditing agent action traces against explicit one-shot approvals, plus the `consentbench` synthetic benchmark. It needs Python 3.8 or newer; the core has no runtime dependencies (the optional `langgraph` extra is only for the LangGraph demo).

## Install offline

Download the [Python wheel](https://github.com/liujunnbb-star/ConsentDiff/releases/download/v0.6.0/consentdiff-0.6.0-py3-none-any.whl) and [SHA256SUMS](https://github.com/liujunnbb-star/ConsentDiff/releases/download/v0.6.0/SHA256SUMS) while online. Verify the checksum, copy the wheel into the current directory on the target machine and run these commands in an activated virtual environment.

```sh
python3 -m pip install --no-index --no-deps ./consentdiff-0.6.0-py3-none-any.whl
consentdiff demo
consentbench recompute
python3 -m consentbench.compare_runs --check
```

## Install from source

Install from the release source archive (replace the tag when a newer release exists):

```sh
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install https://github.com/liujunnbb-star/ConsentDiff/archive/refs/tags/v0.6.0.zip
consentdiff demo
consentbench validate
```

Or run it without installing, from a source checkout:

```sh
git clone https://github.com/liujunnbb-star/ConsentDiff.git
cd ConsentDiff
python3 -m consentdiff demo
python3 -m consentdiff diff examples/before.jsonl examples/after.jsonl
```

The installed package contains two console scripts, `consentdiff` and `consentbench`, the bundled synthetic demo traces, and the complete offline benchmark data, prompts, archived raw predictions, results and two-run comparison reports. Source-repository-only material — the LangGraph demo, the static workbench, the GitHub Action sources, the agent skill, tests and workflows — is not part of the installation.

Exit codes: `0` no regressions (`clean`, `fixed` or `persistent`), `1` at least one `new` or `regressed` case, `2` invalid input or output path. Reports never print raw argument values.

License: MIT (see `LICENSE` in the repository).
