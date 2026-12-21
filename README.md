<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/avvisi-wordmark-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="assets/avvisi-wordmark-light.svg">
    <img src="assets/avvisi-wordmark-light.svg" alt="avvisi" width="336">
  </picture>

  <p>Named after 16th-century Venetian financial dispatches. Multi-user, config-driven personal financial research agent delivering single-thread HTML briefings and on-demand research.</p>

  <p>
    <a href="https://github.com/rajshaurya2005/avvisi/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/rajshaurya2005/avvisi/ci.yml?branch=main&style=flat-square&label=CI&color=2563eb" alt="CI"></a>
    <a href="pyproject.toml"><img src="https://img.shields.io/badge/python-3.14%2B-0f172a?style=flat-square&logo=python&logoColor=f8fafc" alt="Python 3.14+"></a>
    <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-2563eb?style=flat-square" alt="MIT License"></a>
    <img src="https://img.shields.io/badge/harness-strands-0f172a?style=flat-square" alt="Strands Harness">
    <a href="docs/storage-and-scheduling.md"><img src="https://img.shields.io/badge/storage-SQLite%20WAL-d97706?style=flat-square&logo=sqlite&logoColor=f8fafc" alt="SQLite WAL"></a>
  </p>

  <p>
    <a href="#30-second-quickstart">Quickstart</a>
    ◆ <a href="#cli-reference">CLI &amp; UI</a>
    ◆ <a href="#offline-verification">Verification</a>
    ◆ <a href="docs/architecture.md">Architecture</a>
    ◆ <a href="docs/security-and-guardrails.md">Security</a>
  </p>
</div>

Built on **Strands Harness** (provider-agnostic across 12 LLM backends), **Resend**, **SQLite (WAL)**, **Tavily**, and **TypeSafe AI (Jev)** guardrails. Zero hardcoded tickers, feeds, schedules, or prompts — every user owns an isolated profile, watchlist, schedule set, and RFC 5322 email thread.

```mermaid
flowchart LR
    Inbound["Resend Webhook / Poll / Timer / Local UI"] --> Pool["MultiUserDispatcher"]
    Pool --> GuardIn["Jev Gate 1 + Auth"]
    GuardIn --> Tier0["Tier 0: Quick Cmds / Onboarding"]
    GuardIn --> Router["3-Tier Research Router"]
    Router --> Tier0b["Tier 0b: Alert-Only Watch"]
    Router --> Tier1["Tier 1: Single-Pass Agent"]
    Router --> Tier2["Tier 2: Parallel Map-Reduce"]
    Tier1 --> Out["Structured HTML + Jev Gate 5"]
    Tier2 --> Out
    Out --> Delivery["Resend Thread / Dry-Run Preview"]
    Pool <--> DB[("SQLite WAL")]
```

## 30-Second Quickstart

Requires Python `>=3.14` and [`uv`](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/rajshaurya2005/avvisi.git
cd avvisi
uv sync
cp .env.example .env
# Add at least your LLM key (e.g. GEMINI_API_KEY) and Resend/Tavily/Jev keys in .env
uv run python -u run_market_agent.py --add-user alice --email alice@example.com --timezone America/New_York
uv run python -u run_market_agent.py --tick --user alice --dry-run
# Or launch the loopback-only (127.0.0.1) local owner Web UI console:
uv run python -u run_market_agent.py --ui
```

Optional LLM provider extras: `uv sync --extra anthropic | openai | litellm | ollama | mistral | all-providers`.

## Provider-Agnostic Configuration

Switch or mix providers per tier in `.env` using `<provider>/<model_id>` (see [`.env.example`](.env.example) and [`docs/research-and-providers.md`](docs/research-and-providers.md)):

```env
MARKET_AGENT_MODEL=google/gemini-3.5-flash-lite
MARKET_AGENT_MODEL_FAST=google/gemini-3.5-flash-lite
MARKET_AGENT_MODEL_STANDARD=anthropic/claude-sonnet-4-6
MARKET_AGENT_MODEL_DEEP=openai/gpt-5
MARKET_AGENT_ALLOWED_MODELS=google/gemini-3.5-flash-lite,anthropic/claude-sonnet-4-6,openai/gpt-5
```

Supported prefixes: `google` (`gemini`), `anthropic`, `openai`, `openai-chat`, `bedrock`, `bedrock-mantle`, `litellm`, `ollama`, `mistral`, `llamacpp`, `llamaapi`, `writer`.

## 3-Tier Execution Architecture

| Tier | Trigger | Behavior |
| :--- | :--- | :--- |
| **Tier 0** | `PAUSE`, `RESUME`, `STATUS`, `SCHEDULES`, `HELP`, auto-replies, cooldowns, onboarding intro | Zero-LLM deterministic replies |
| **Tier 0b** | `alert_only` schedule with no unread emails | Prefetches data; checks numeric thresholds + Jev catalysts; escalates to Tier 1 only when triggered |
| **Tier 1** | Standard briefing, settings change, Q&A, or `untrusted_review` | Single-pass research agent with `ExecutionBudgetHook` (`10` model / `20` tool calls) |
| **Tier 2** | Large watchlists (`>8` tickers / `>5` topics+feeds / `>12` items) or high deep-research score | Bounded parallel tool-less workers (`<=4` buckets, `depth=1`) + URL-grounded synthesizer |

## Audited Tool Surface (13)

Strands built-in tools, memory, skills, and background tasks are disabled at harness creation; only these strict Pydantic-validated tools are exposed (see [`docs/tools-and-rendering.md`](docs/tools-and-rendering.md)):

| Category | Tools |
| :--- | :--- |
| **Profile & Schedules** | `read_profile`, `update_profile`, `remove_from_profile`, `upsert_schedule`, `remove_schedule` |
| **Market & News Data** | `get_market_snapshot`, `get_crypto_pulse`, `get_ticker_news`, `get_topic_news`, `web_search` |
| **Email & Threading** | `check_inbox`, `mark_emails_processed`, `send_email` |

## CLI Reference

| Command | Action |
| :--- | :--- |
| `uv run python -u run_market_agent.py --add-user ID --email ADDR [--reply-to ADDR] [--timezone TZ]` | Create or update an isolated user in SQLite |
| `uv run python -u run_market_agent.py --list-users` | List configured users, onboarding status, and schedule counts |
| `uv run python -u run_market_agent.py --ui [--ui-port 8765] [--auto-start-daemon] [--dry-run]` | Run the loopback-only (`127.0.0.1`) local owner Web UI console |
| `uv run python -u run_market_agent.py --serve [--host 0.0.0.0] [--port 8000] [--workers 8]` | Run Resend webhook server (`GET /health`, `POST /webhooks/resend`) + scheduler |
| `uv run python -u run_market_agent.py --daemon [--poll-seconds 2] [--workers 8]` | Run continuous inbox polling + deterministic timer loop |
| `uv run python -u run_market_agent.py --tick [--user ID] [--run-schedule ID] [--dry-run]` | Run one automated lifecycle check (or save local preview HTML with `--dry-run`) |
| `uv run python -u run_market_agent.py --prompt "..." [--user ID] [--dry-run]` | Run an explicit ad-hoc prompt in a user's isolated context |

## Security & Production Notice

Built with layered defenses across network, email, LLM, local UI, and storage boundaries: SSRF-safe HTTPS fetching (DNS + 1 MB cap), Svix HMAC-SHA256 webhook auth + SPF/DKIM/DMARC checks, loopback-only Web UI with strict Host/Origin/Referer CSRF + CSP + `X-Frame-Options: DENY`, 5 TypeSafe AI (Jev) gates, structured-only HTML sanitization, URL grounding, secret/path leak scrubbing, execution budgets, and per-user rate limits.

> [!IMPORTANT]
> In `--serve` mode, `RESEND_WEBHOOK_SECRET` and `TYPESAFE_API_KEY` are required (`JEV_GUARD_MODE=required`). Pin `MARKET_AGENT_ALLOWED_MODELS` in production and review [`SECURITY.md`](SECURITY.md) before exposing webhooks.
>
> `avvisi` is an automated research tool, not a registered investment adviser. Briefings and alerts are for informational purposes only and do not constitute financial advice.

## Offline Verification

All tests and AST code-quality invariants run offline with zero live API keys:

```bash
uv run python -m compileall -q market_agent run_market_agent.py tests
uv run python -m unittest discover -s tests -v
```

## Docs & Resources

- Architecture & reference: [`docs/index.md`](docs/index.md)
- Detailed guides: [`architecture.md`](docs/architecture.md) · [`research-and-providers.md`](docs/research-and-providers.md) · [`tools-and-rendering.md`](docs/tools-and-rendering.md) · [`storage-and-scheduling.md`](docs/storage-and-scheduling.md) · [`security-and-guardrails.md`](docs/security-and-guardrails.md) · [`cli-and-operations.md`](docs/cli-and-operations.md)
- Coding-agent rules: [`AGENTS.md`](AGENTS.md)
- Community & security: [`CONTRIBUTING.md`](CONTRIBUTING.md) · [`SECURITY.md`](SECURITY.md) · [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md) · [`CHANGELOG.md`](CHANGELOG.md) · [`LICENSE`](LICENSE)
