# CLI & Operations

Entrypoint: [`run_market_agent.py`](../run_market_agent.py). Webhook ASGI app: [`market_agent/webhook_server.py`](../market_agent/webhook_server.py). Local Web UI ASGI app: [`market_agent/webui/app.py`](../market_agent/webui/app.py).

## CLI Modes

| Command | Action |
| :--- | :--- |
| `uv run python -u run_market_agent.py --add-user ID --email ADDR [--reply-to ADDR] [--timezone TZ]` | Create or update an isolated user in SQLite |
| `uv run python -u run_market_agent.py --list-users` | List users, addresses, timezones, onboarding status, and active schedule counts |
| `uv run python -u run_market_agent.py --ui [--ui-port 8765] [--auto-start-daemon] [--workers 8] [--schedule-seconds 2] [--poll-seconds 10] [--dry-run]` | Run the loopback-only (`127.0.0.1`) local owner Web UI console (`--dry-run` locks live email sends off) |
| `uv run python -u run_market_agent.py --serve [--host 0.0.0.0] [--port 8000] [--workers 8] [--schedule-seconds 2] [--poll-seconds 0]` | Run Resend webhook server + concurrent multi-user scheduler (`JEV_GUARD_MODE=required`) |
| `uv run python -u run_market_agent.py --daemon [--poll-seconds 2] [--workers 8]` | Run continuous inbox polling + deterministic schedule loop with graceful `SIGINT`/`SIGTERM` shutdown |
| `uv run python -u run_market_agent.py --tick [--user ID] [--run-schedule SCHED_ID] [--dry-run]` | Execute one lifecycle tick for one user (or all users if `--user` omitted) |
| `uv run python -u run_market_agent.py --prompt "..." [--user ID] [--dry-run] [--session-id ID]` | Run an explicit ad-hoc prompt in a user's isolated context |

## HTTP Endpoints (`--serve`)

| Method & Path | Behavior |
| :--- | :--- |
| `GET /health` | Returns `{"status": "ok", "in_flight_count": N}` |
| `POST /webhooks/resend` | Verifies Svix HMAC-SHA256 signature (`<=256 KB`), deduplicates `svix-id`, filters auto-replies, resolves `(to, from)` user, and dispatches or queues the user tick |

Returns `503` if `RESEND_WEBHOOK_SECRET` is unset, `413` above `256 KB`, and `400` on invalid UTF-8, signature, or payload schema.

## Zero-LLM Email Quick Commands

Users can reply directly inside their briefing thread with single-word commands handled in Tier 0 (`0` LLM calls):

| Command (Aliases) | Action |
| :--- | :--- |
| `PAUSE` (`STOP`, `UNSUBSCRIBE`) | Disable all active schedules for the user |
| `RESUME` (`START`) | Re-enable paused schedules and recompute `next_run_at` |
| `STATUS` | Return profile summary, watchlist counts, timezone, and active schedule status |
| `SCHEDULES` | List configured schedules with next run times and alert-only settings |
| `HELP` | Return concise command and usage guide |

## Key Environment Variables

See [`.env.example`](../.env.example) for the complete template.

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `MARKET_AGENT_MODEL` | `google/gemini-3.5-flash-lite` | Default `<provider>/<model_id>` |
| `MARKET_AGENT_MODEL_{FAST,STANDARD,DEEP}` | *(inherits base)* | Optional per-tier model overrides (can mix providers) |
| `MARKET_AGENT_ALLOWED_MODELS` | *(unset)* | Comma-separated allowlist for primary & fallback models |
| `MARKET_AGENT_LLM_API_KEY`, `MARKET_AGENT_BASE_URL`, `MARKET_AGENT_TEMPERATURE` | *(unset)* | Universal LLM overrides across providers |
| `GEMINI_API_KEY` (or provider-native key) | *(required for provider)* | LLM provider credential |
| `RESEND_API_KEY`, `EMAIL_FROM`, `EMAIL_REPLY_TO` | — | Resend outbound/inbound email routing |
| `RESEND_WEBHOOK_SECRET` | — | Svix HMAC-SHA256 secret (required in `--serve`) |
| `TYPESAFE_API_KEY`, `JEV_GUARD_MODE`, `TYPESAFE_MODEL` | `auto`, `jev-1.14.0` | TypeSafe AI Jev guardrails (`required` in `--serve`) |
| `TAVILY_API_KEY` | — | Tavily web search credential |
| `AGENT_DB_PATH` | `data/agent.db` | SQLite WAL database path |
| `MARKET_AGENT_DRY_RUN` | `0` | `1` saves local previews under `data/previews/<uid>/last-email.html` |
| `MIN_SCHEDULE_INTERVAL_MINUTES`, `SCHEDULE_LEAD_TIME_SECONDS` | `30`, `60` | Scheduler cadence floor and pre-wake lead window |
| `COINGECKO_API_KEY` | *(unset)* | Optional CoinGecko Pro/Demo key |

## Local Verification & Dry-Run Workflow

```bash
# Offline compile + unit + code-quality verification (zero live API keys)
uv run python -m compileall -q market_agent run_market_agent.py tests
uv run python -m unittest discover -s tests -v

# Local preview without sending live email
uv run python -u run_market_agent.py --add-user demo --email demo@example.com --timezone America/New_York
uv run python -u run_market_agent.py --tick --user demo --dry-run
```
