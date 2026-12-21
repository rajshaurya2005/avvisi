<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/avvisi-wordmark-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="assets/avvisi-wordmark-light.svg">
    <img src="assets/avvisi-wordmark-light.svg" alt="avvisi" width="336">
  </picture>

  <p>Named after 16th-century Venetian financial dispatches. Multi-user, config-driven personal financial research agent delivering single-thread HTML briefings and on-demand research.</p>

  <p>
    <img src="https://img.shields.io/badge/python-3.14%2B-0f172a?style=flat-square&logo=python&logoColor=f8fafc" alt="Python 3.14+">
    <img src="https://img.shields.io/badge/license-MIT-2563eb?style=flat-square" alt="MIT License">
    <img src="https://img.shields.io/badge/harness-strands-0f172a?style=flat-square" alt="Strands Harness">
    <img src="https://img.shields.io/badge/storage-SQLite%20WAL-d97706?style=flat-square&logo=sqlite&logoColor=f8fafc" alt="SQLite WAL">
  </p>

  <p>
    <a href="#setup">Setup</a>
    ◆ <a href="#cli-quickstart">Quickstart</a>
    ◆ <a href="#verification">Verification</a>
    ◆ <a href="knowledge_base/architecture.md">Architecture</a>
    ◆ <a href="knowledge_base/security-and-guardrails.md">Security</a>
  </p>
</div>

Built with **Strands Harness** (provider-agnostic across Gemini, Anthropic, OpenAI/compatible gateways, Bedrock, LiteLLM, Ollama, Mistral, and more), **Resend**, **SQLite (WAL)**, **Tavily**, and **TypeSafe AI (Jev)** guardrails.

No tickers, RSS feeds, or schedules are hardcoded. Each user gets an isolated profile, watchlist, strategy, schedule set, and single-thread HTML briefing state in `data/agent.db`.

## Key Features

- **3-tier research scaling:** Zero-LLM fast paths (`PAUSE`, `RESUME`, `STATUS`, `SCHEDULES`, `HELP`, onboarding), `alert_only` threshold/catalyst watch mode, single-pass research, and bounded parallel map-reduce workers with dynamic model/effort routing and retry fallback.
- **Per-user isolation:** SQLite WAL storage with strict sender/recipient + SPF/DKIM/DMARC matching and single-thread RFC 5322 HTML briefings (plus local `--dry-run` HTML previews).
- **Layered security:** SSRF-safe HTTPS fetching, HTML/URI sanitization, TypeSafe Jev inbound/external/mutation/outbound screening, URL grounding, execution budgets, model allowlists, and per-user rate limits.
- **Flexible execution:** Webhook server (`--serve`), polling daemon (`--daemon`), one-shot ticks (`--tick`), and ad-hoc prompts (`--prompt`).

## Setup

Requires Python `>=3.14` and [`uv`](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/rajshaurya2005/avvisi.git
cd avvisi
uv sync
# Optional LLM provider extras:
# uv sync --extra anthropic | openai | litellm | ollama | mistral | all-providers
cp .env.example .env
```

Configure credentials in `.env` (gitignored); see [`.env.example`](.env.example) for all options. Key variables:

| Variable | Purpose |
| --- | --- |
| `GEMINI_API_KEY` | Default LLM provider key (or set key for your `MARKET_AGENT_MODEL`) |
| `MARKET_AGENT_MODEL` | `<provider>/<model_id>` override (plus optional `_FAST`, `_STANDARD`, `_DEEP`, `_ALLOWED_MODELS`) |
| `RESEND_API_KEY`, `EMAIL_FROM`, `EMAIL_REPLY_TO` | Outbound/inbound email via Resend |
| `RESEND_WEBHOOK_SECRET` | Svix HMAC-SHA256 secret (required for `--serve`) |
| `TYPESAFE_API_KEY` | TypeSafe AI Jev guardrails (required in `--serve`) |
| `TAVILY_API_KEY` | Web search tool (`tvly-...`) |
| `MARKET_AGENT_DRY_RUN` | Save local previews under `data/previews/` instead of emailing |

## CLI Quickstart

```bash
uv run python -u run_market_agent.py --add-user alice --email alice@example.com --timezone America/New_York
uv run python -u run_market_agent.py --list-users
uv run python -u run_market_agent.py --daemon --poll-seconds 2 --workers 8
uv run python -u run_market_agent.py --serve --host 0.0.0.0 --port 8000 --workers 8
uv run python -u run_market_agent.py --tick --user default --dry-run
```

## Verification

Runs offline with zero live API keys:

```bash
uv run python -m compileall -q market_agent run_market_agent.py tests
uv run python -m unittest discover -s tests -v
```

## Docs & License

- [AGENTS.md](AGENTS.md) — coding-agent entrypoint
- [knowledge_base/architecture.md](knowledge_base/architecture.md) & [knowledge_base/security-and-guardrails.md](knowledge_base/security-and-guardrails.md)
- MIT — see [LICENSE](LICENSE)
