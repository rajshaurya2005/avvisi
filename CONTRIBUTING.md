# Contributing to avvisi

Keep PRs small, focused, and aligned with [`AGENTS.md`](AGENTS.md) and [`tests/test_code_quality.py`](tests/test_code_quality.py).

## Setup & Offline Verification

All checks run offline with zero live API keys:

```bash
uv sync
uv run python -m compileall -q market_agent run_market_agent.py tests
uv run python -m unittest discover -s tests -v
```

## Code Quality Invariants

Enforced automatically by [`tests/test_code_quality.py`](tests/test_code_quality.py):

- **Zero `#` comments** and **zero module-level docstrings** in `.py` files (keep concise `@tool` docstrings in `market_agent/tools/*.py`).
- **No bare `except:` or broad `except Exception:`** in production code.
- **Acyclic package imports** along `core -> schemas -> storage / rendering / guards -> tools -> research -> dispatcher`.
- **Production size & complexity caps:** `<=350` lines/file, `<=45` executable lines/function, AST nesting `<=3`, cyclomatic complexity `<=10`.
- **Stable surfaces:** Preserve `ALL_AGENT_TOOLS` (`13`), `market_agent.__all__` (`57`), and `core.resolve_facade_attr` patch seams on facades (`db.py`, `config_store.py`, `email_renderer.py`, `jev_guard.py`, subpackage `__init__.py`).
- **No hardcoding & no leaks:** Never hardcode tickers, feeds, schedules, or user prompts; never log API keys or leak local paths.

## Pull Request Policy

1. Open an issue first for architectural, schema, or guardrail changes.
2. Add offline `unittest` coverage (mock external APIs/providers; never require live keys in CI).
3. Keep [`docs/`](docs/index.md), [`README.md`](README.md), and [`.env.example`](.env.example) aligned with behavior changes.
