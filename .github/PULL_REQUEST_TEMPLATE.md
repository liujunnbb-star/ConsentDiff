## Summary

Describe what changed and why. Link the issue if there is one.

## Checklist

- [ ] I ran the standard-library tests: `python3 -m unittest discover -s tests -v`
- [ ] If I touched LangGraph code: `python3 -m unittest tests.test_langgraph_demo -v` in the optional Python 3.10+ environment
- [ ] If I touched the workbench: `python3 -m examples.build_playground --check` passes and generated `docs/` files are included
- [ ] If I touched ConsentBench data, prompts or results: `python3 -m consentbench validate`, `build_dataset --check` and `recompute` pass
- [ ] Examples and fixtures contain only synthetic data (no private logs, credentials, real addresses or real tool output)
- [ ] CLI exit codes stay unchanged (`0` no regression, `1` regression, `2` invalid input)
- [ ] Reports still contain no raw argument values
- [ ] Archived ConsentBench model predictions, prompts and results were not rewritten to improve numbers
