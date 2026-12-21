# AGENTS.md

Multi-user, config-driven financial research agent delivering single-thread HTML briefings and on-demand research (Python `>=3.14` via `uv`, SQLite WAL).

## Layout

- `market_agent/` — core package (agent, tools, storage, rendering, guards, research, dispatcher)
- `run_market_agent.py` — CLI / server entrypoint
- `tests/` — unit tests & `test_code_quality.py` AST/style gate
- `knowledge_base/` — architecture, gotchas, and security boundaries (keep synced with code changes)
- `.agents/` — `rules/` (coding standards & orchestration), `agents/` (sub-agents), `skills/`

## Rules

- **No hardcoding:** Never hardcode tickers, feeds, schedules, or user prompts; per-user state lives in `data/agent.db` scoped by `user_id`.
- **No secret/path leaks:** Never log API keys or leak local paths (`data/agent.db`, `.env`, home dirs) to LLMs, emails, or docs. Keep `.env`, `.agent/`, `data/` gitignored.
- **Approval gates:** Ask before installing packages, editing `.env`, touching `data/` or `.agent/`, or sending live emails.
- **Code & orchestration rules:** Follow [.agents/rules/coding-standards.md](.agents/rules/coding-standards.md) and [.agents/rules/agent-orchestration.md](.agents/rules/agent-orchestration.md).

## Verify

```bash
uv run python -m compileall -q market_agent run_market_agent.py tests
uv run python -m unittest discover -s tests -v
```
