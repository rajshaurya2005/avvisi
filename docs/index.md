# avvisi — Architecture & Reference

Multi-user, config-driven personal financial research agent delivering single-thread HTML briefings and on-demand research.

## Design Principles

- **Zero hardcoding:** No tickers, RSS feeds, schedules, or user prompts are baked into code. Every user owns an isolated profile, watchlist, strategy, schedule set, and email thread state in SQLite WAL.
- **Provider-agnostic LLM routing:** Built on Strands Harness across 12 provider backends with per-tier overrides (`FAST` / `STANDARD` / `DEEP`), allowlists, and automatic step-down fallback.
- **3-tier research scaling:** Zero-LLM fast paths for commands/onboarding, `alert_only` threshold & catalyst watch mode, single-pass research, and bounded parallel map-reduce workers (`MAX_BUCKETS=4`, `MAX_DEPTH=1`).
- **Defense-in-depth:** SSRF-safe fetching, strict Pydantic v2 schemas, structured-only HTML rendering, 5 TypeSafe AI (Jev) gates, URL evidence grounding, leak scrubbing, Svix HMAC webhook verification, and per-user rate limits.
- **Strict acyclic modularity:** Enforced offline by [`tests/test_code_quality.py`](../tests/test_code_quality.py) (`<=350L` files, `<=45L` functions, nesting `<=3`, CC `<=10`, acyclic DAG, zero `#` comments, zero broad `except Exception:`).

## Package DAG

```mermaid
flowchart LR
    Core["core"] --> Schemas["schemas"]
    Schemas --> Storage["storage"]
    Schemas --> Rendering["rendering"]
    Schemas --> Guards["guards"]
    Storage --> Tools["tools"]
    Rendering --> Tools
    Guards --> Tools
    Tools --> Research["research"]
    Research --> Dispatcher["dispatcher"]
    Dispatcher --> WebUI["webui"]
    Dispatcher --> CLI["run_market_agent.py / webhook_server.py"]
    WebUI --> CLI
```

## What avvisi Deliberately Excludes

- **Trade execution & brokerage custody:** Research and alerting only; never places orders or provides licensed investment advice.
- **Unsandboxed code/shell tools:** Strands built-in tools, memory, skills, and background tasks are disabled in [`dispatcher/agent_factory.py`](../market_agent/dispatcher/agent_factory.py); only the 13 audited tools in `ALL_AGENT_TOOLS` are exposed.
- **Raw LLM HTML or recipient control:** Models emit structured `OutboundEmailContent` only; recipients, threading headers, and dry-run delivery are controlled deterministically by code.

## Reference Index

| Document | Scope |
| :--- | :--- |
| [architecture.md](architecture.md) | Package DAG, patch seams, harness lockdown, 3-tier flow, concurrency, operational gotchas |
| [research-and-providers.md](research-and-providers.md) | 12 Strands providers, tier/effort routing, fallback step-down, Tier 0b alerts, Tier 2 map-reduce |
| [tools-and-rendering.md](tools-and-rendering.md) | 13 agent tools, strict schemas, context vars, structured HTML rendering & RFC 5322 threading |
| [storage-and-scheduling.md](storage-and-scheduling.md) | SQLite WAL tables, atomic profile mutations, protected fields, schedules, lead time & backoff |
| [security-and-guardrails.md](security-and-guardrails.md) | SSRF guard, 5 Jev gates, URL grounding, leak scrubbing, webhook/email auth, rate limits & budgets |
| [cli-and-operations.md](cli-and-operations.md) | CLI modes & flags, HTTP endpoints, quick commands, env reference, deployment & dry-run workflow |
