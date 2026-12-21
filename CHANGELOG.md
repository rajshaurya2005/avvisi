# Changelog

All notable changes to `avvisi` are documented here. Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and [Semantic Versioning](https://semver.org/).

## [0.1.0] - 2026-12-22

### Added
- Multi-user, config-driven financial research agent (`market_agent/`, `run_market_agent.py`) backed by SQLite WAL with per-user profiles, watchlists, strategies, schedules, and single-thread RFC 5322 HTML briefings.
- Provider-agnostic LLM routing across Strands providers (`google`/`gemini`, `anthropic`, `openai`, `openai-chat`, `bedrock`, `bedrock-mantle`, `litellm`, `ollama`, `mistral`, `llamacpp`, `llamaapi`, `writer`) with per-tier overrides (`FAST`/`STANDARD`/`DEEP`), `MARKET_AGENT_ALLOWED_MODELS` allowlist, and automatic step-down fallback.
- 3-tier execution scaling: Tier 0 zero-LLM quick commands (`PAUSE`, `RESUME`, `STATUS`, `SCHEDULES`, `HELP`) and onboarding intro; Tier 0b `alert_only` threshold & catalyst watch mode; Tier 1 single-pass research; Tier 2 bounded parallel tool-less map-reduce workers (`MAX_BUCKETS=4`, `MAX_DEPTH=1`) with URL-grounded synthesis.
- Layered security & guardrails: SSRF/DNS/redirect/1 MB fetch guard (`net_safety.py`), strict Pydantic v2 schemas, HTML/URI sanitizer, 5 TypeSafe AI (Jev) gates, evidence URL grounding, secret/path leak scanning, Svix HMAC-SHA256 webhook verification, SPF/DKIM/DMARC filtering, `ExecutionBudgetHook`, and per-user sliding-window rate limits.
- Execution modes (`--ui`, `--serve`, `--daemon`, `--tick`, `--prompt`, `--add-user`, `--list-users`, `--dry-run`), loopback-only local owner Web UI console (`market_agent/webui/`), SVG branding (`assets/`), and offline `unittest` + AST code-quality gate suite.
- Modular documentation (`docs/`), `SECURITY.md`, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, and GitHub CI/templates.
