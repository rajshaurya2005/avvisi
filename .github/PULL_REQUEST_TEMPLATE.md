## Summary

- What changed and why (1–3 bullets).

## Checklist

- [ ] `uv run python -m compileall -q market_agent run_market_agent.py tests` passes
- [ ] `uv run python -m unittest discover -s tests -v` passes (including `test_code_quality.py`)
- [ ] Zero `#` comments, zero module docstrings, no broad `except Exception:` in production
- [ ] No hardcoded tickers, feeds, schedules, or leaked secrets/local paths
- [ ] Docs / `.env.example` updated if config, CLI, or behavior changed
