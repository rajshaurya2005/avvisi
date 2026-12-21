# Architecture & Operational Gotchas

## Package DAG & Patch Seams

- Strict acyclic DAG: `core -> schemas -> storage / rendering / guards -> tools -> research -> dispatcher`.
- Backward-compatible facades (`db.py`, `config_store.py`, `email_renderer.py`, `jev_guard.py`, subpackage `__init__.py`) MUST resolve collaborators via `core.resolve_facade_attr` so `unittest.mock.patch` against facades continues to work.

## Execution & 3-Tier Scaling

- **Harness lockdown (`dispatcher/agent_factory.py`):** `create_harness` disables built-in memory, plugins, skills, context manager, caching, built-in tools, and background tasks (`session` opt-in); only `ALL_AGENT_TOOLS` and `ExecutionBudgetHook` are exposed.
- **Provider-agnostic routing (`research/model_*`):** Routes `fast` / `standard` / `deep` tiers across lazy Strands providers with automatic step-down fallback on retryable errors.
- **3-tier tick flow (`dispatcher/tick_*`, `research/`):**
  - **Tier 0 (zero-LLM):** Auto-replies, quick commands (`PAUSE`/`RESUME`/`STATUS`/`SCHEDULES`/`HELP`), rate-limit cooldown, onboarding.
  - **Tier 0b (`alert_only`):** Prefetches data and evaluates thresholds/catalysts; escalates to Tier 1 only when triggered.
  - **Tier 1:** Single-pass research agent.
  - **Tier 2:** Fan-out to bounded parallel tool-less specialist workers (`MAX_DEPTH=1`) + synthesizer; failed workers degrade to raw slices.
- **Concurrency (`dispatcher/pool.py`):** `MultiUserDispatcher` coalesces webhook > inbox poll > schedule ticks per user.

## Persistence & Scheduling Notes

- **SQLite WAL (`storage/`):** `mutate_profile` runs atomic read-modify-write inside `BEGIN IMMEDIATE` under per-user `RLock`. Protected profile fields (`user.email`, `inbox`, `schedules`, `processed_email_ids`) cannot be mutated via LLM tools.
- **Decoupled inbox state:** `processed_emails` lives in its own table (`load_profile` returns `processed_email_ids: []`).
- **Schedules (`scheduler.py`):** `alert_only` and `alert_thresholds` live inside `schedules.config_json` (no extra migration). `mark_schedules_run` anchors to `max(ran_at, existing_next)` to prevent double-firing under lead-time windows, with exponential failure backoff.

## Verified Gotchas

- **Resend sandbox:** `onboarding@resend.dev` only delivers to the account owner; multi-user tests need distinct `reply_to` + verified `email`.
- **Tavily auth:** `~/.tavily/config.json` does not authenticate `TavilyClient`; set `TAVILY_API_KEY=tvly-...`.
- **Jev calibration:** Send flattened `evidence_lines` and keep search snippets bounded (`SEARCH_CONTENT_MAX_CHARS`).
- **`python-dotenv`:** Explicitly call `load_dotenv('.env')` in inline scripts/heredocs.
- **Dry-run & restarts:** `--dry-run` / `MARKET_AGENT_DRY_RUN` writes `data/previews/<uid>/last-email.html`; restart daemons after code edits; mark old Resend IDs processed via `mark_email_status` to avoid replay.
