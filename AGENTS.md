# AGENTS.md

Multi-user, config-driven financial research agent delivering single-thread HTML briefings and on-demand research (Python `>=3.14` via `uv`, SQLite WAL).

## Layout

- `market_agent/` — core package (`core`, `schemas`, `storage`, `rendering`, `guards`, `tools`, `research`, `dispatcher`, `webui`)
- `run_market_agent.py` — CLI and server entrypoint
- `tests/` — offline unit tests and `test_code_quality.py` quality gate
- `docs/` — [index.md](docs/index.md), [architecture.md](docs/architecture.md) (DAG, 3-tier flow, gotchas), and [security-and-guardrails.md](docs/security-and-guardrails.md)

## Rules & Enforced Invariants

- **No hardcoding:** Never hardcode tickers, feeds, schedules, or user prompts; per-user state lives in `data/agent.db` scoped by `user_id`.
- **No secret/path leaks:** Never log API keys or leak local paths (`data/agent.db`, `.env`, home dirs) to LLMs, emails, or docs. Keep `.env` and `data/` gitignored.
- **External side effects:** Ask before installing packages, editing `.env`, modifying `data/`, or sending live emails.
- **Code quality (`tests/test_code_quality.py`):** Zero `#` comments and zero module-level docstrings in `.py` files (keep concise `@tool` docstrings in `market_agent/tools/*.py`); no bare or broad `except Exception:` in production; acyclic package imports; production caps (`<=350L` file, `<=45L` function body, nesting `<=3`, CC `<=10`); preserve `ALL_AGENT_TOOLS` (`13`) and `market_agent.__all__` (`57`) exports.
- **Patch seams:** Facades (`db.py`, `config_store.py`, `email_renderer.py`, `jev_guard.py`, subpackage `__init__.py`) must resolve collaborators via `core.resolve_facade_attr` so `unittest.mock.patch` works.

## Verify

```bash
uv run python -m compileall -q market_agent run_market_agent.py tests
uv run python -m unittest discover -s tests -v
```
